"""Pure state machine for the customer screen.

`transition(kiosk, event)` returns the new state and the actions the app must
carry out, in order. It never touches Tk, files or cameras, so every path is
unit-testable. Events that don't apply to the current screen change nothing.

One customer at a time: a session opens when the operator starts a recording
(or presses "New customer" for a survey-only session) and closes on the
THANKS screen, or when it is replaced, reset or the app closes.

Flow: WELCOME → RECORDING → TERMS → (DECLINED →) SURVEY → CONTACT →
(WAIT →) QR or NO_VIDEO → THANKS → WELCOME.

WELCOME and RECORDING are not drawn: the window opens when the recording
stops (TERMS), like the QR window used to, and hides again on WELCOME.
"""

from __future__ import annotations

import dataclasses
import enum
from dataclasses import dataclass, field
from typing import Any

from sw.kiosk import questions as q
from sw.kiosk.strings import KO, LANGUAGES, TERMS_VERSION, required_accepted

ACCEPTED = "accepted"
DECLINED = "declined"


class Screen(enum.Enum):
    WELCOME = "welcome"
    RECORDING = "recording"
    PROCESSING = "processing"  # the video is rendering (preview on)
    PREVIEW = "preview"  # the rendered video plays in VLC (preview on)
    TERMS = "terms"
    DECLINED = "declined"
    SURVEY = "survey"
    WAIT = "wait"
    QR = "qr"
    NO_VIDEO = "no_video"
    THANKS = "thanks"


class Ev(enum.Enum):
    # From the app
    RECORDING_STARTED = "recording_started"  # arg: dict id, stamp, motion, clip_dir
    RECORDING_FAILED = "recording_failed"  # arg: reason
    RECORDING_STOPPED = "recording_stopped"
    VIDEO_RENDERED = "video_rendered"  # arg: dict stamp, path (the local file)
    VIDEO_READY = "video_ready"  # arg: dict stamp, url, qr, key
    NO_VIDEO = "no_video"  # arg: dict stamp, reason
    PLAYER_EXITED = "player_exited"  # VLC closed; arg: error text or None
    TIMEOUT = "timeout"  # the screen's timer ran out
    CLOSE = "close"  # the app is closing
    # From the operator
    NEW_CUSTOMER = "new_customer"  # arg: session id
    RESET = "reset"
    SHOW_QR = "show_qr"
    PLAY = "play"  # play the rendered video (again), on PREVIEW
    STOP_PLAYER = "stop_player"
    WINDOW_CLOSED = "window_closed"  # the window's close button
    # From the customer
    LANGUAGE = "language"  # arg: "ko" or "en"
    TERMS_ACCEPT = "terms_accept"  # arg: {consent key: bool}
    TERMS_DECLINE = "terms_decline"  # arg: {consent key: bool}
    DECLINED_BACK = "declined_back"
    DECLINED_SURVEY = "declined_survey"
    ANSWER = "answer"  # arg: (value, extra dict)
    SKIP = "skip"
    BACK = "back"
    QR_DONE = "qr_done"
    PREVIEW_DONE = "preview_done"  # Continue, after watching the video


class Act(enum.Enum):
    LOG = "log"  # arg: (session id or None, event name, fields)
    WRITE_CONSENT = "write_consent"  # arg: (clip_dir, stamp, status, fields)
    RELEASE_UPLOAD = "release_upload"  # arg: stamp
    PLAY = "play"  # arg: path of the video file to play full screen
    STOP_PLAYER = "stop_player"


@dataclass(frozen=True)
class Event:
    kind: Ev
    arg: Any = None


@dataclass(frozen=True)
class Action:
    kind: Act
    arg: Any = None


@dataclass(frozen=True)
class Video:
    url: str
    qr: str  # path of the QR PNG
    key: str


@dataclass(frozen=True)
class Session:
    id: str
    stamp: str | None = None
    motion: str | None = None
    clip_dir: str | None = None
    survey_only: bool = False
    consent: dict[str, bool] | None = None
    terms_accepted: bool | None = None  # None: not answered yet
    answers: dict[str, Any] = field(default_factory=dict)
    video: Video | None = None
    rendered: str | None = None  # the local rendered video, once it exists
    no_video: str | None = None  # why there is no video, if known
    abandoned: str | None = None  # why the customer stopped early, if they did
    qr_shown: bool = False

    def record(self) -> dict[str, Any]:
        rec = dataclasses.asdict(self)
        rec["session"] = rec.pop("id")
        rec["terms_version"] = TERMS_VERSION
        if self.video is not None:
            rec["clip_keys"] = [self.video.key]
            rec["url"] = self.video.url
        rec.pop("video")
        return rec


@dataclass(frozen=True)
class Kiosk:
    screen: Screen = Screen.WELCOME
    lang: str = KO
    session: Session | None = None
    question: int = 0  # index into questions.CHOICE_QUESTIONS on SURVEY
    last_video: Video | None = None  # for the operator's "Show QR again"
    # Show the rendered video (PROCESSING, PREVIEW) before the terms.
    preview: bool = False
    playing: bool = False  # the video player is open


def initial(preview: bool = False) -> Kiosk:
    return Kiosk(preview=preview)


def _log(session: Session | None, ev: str, **fields: Any) -> Action:
    return Action(Act.LOG, (session.id if session else None, ev, fields))


def _go(k: Kiosk, screen: Screen, acts: list[Action], **changes: Any) -> Kiosk:
    new = dataclasses.replace(k, screen=screen, **changes)
    if screen is not k.screen:
        acts.append(_log(new.session, "screen", screen=screen.value))
    return new


def _close(k: Kiosk, acts: list[Action], outcome: str) -> Kiosk:
    """Close the open session (if any) with `outcome`. Undecided consent becomes
    a decline, so an abandoned take is never uploaded."""
    s = k.session
    if s is None:
        return k
    if s.stamp and s.clip_dir and s.terms_accepted is None and not s.survey_only:
        acts.append(
            Action(
                Act.WRITE_CONSENT,
                (s.clip_dir, s.stamp, DECLINED, {"abandoned": True}),
            )
        )
    record = {**s.record(), "language": k.lang}
    acts.append(_log(s, "session_closed", outcome=outcome, record=record))
    return dataclasses.replace(k, session=None, question=0)


def _abandon(k: Kiosk, acts: list[Action], reason: str) -> Kiosk:
    if k.session is None:
        return k
    return _close(k, acts, f"abandoned:{reason}")


def _with_session(k: Kiosk, **changes: Any) -> Kiosk:
    assert k.session is not None
    return dataclasses.replace(k, session=dataclasses.replace(k.session, **changes))


def _end_of_survey(k: Kiosk, acts: list[Action]) -> Kiosk:
    """Where the customer goes after the last question (or a survey timeout)."""
    s = k.session
    assert s is not None
    if not s.terms_accepted or s.survey_only:
        return _thanks(k, acts)
    if s.video is not None:
        return _show_qr(k, acts)
    if s.no_video is not None:
        return _go(k, Screen.NO_VIDEO, acts)
    return _go(k, Screen.WAIT, acts)


def _show_qr(k: Kiosk, acts: list[Action]) -> Kiosk:
    k = _go(k, Screen.QR, acts)
    if k.session is not None:
        acts.append(_log(k.session, "qr_shown"))
        k = _with_session(k, qr_shown=True)
    return k


def _thanks(k: Kiosk, acts: list[Action]) -> Kiosk:
    s = k.session
    outcome = "completed"
    if s is not None:
        if s.abandoned:
            outcome = f"abandoned:{s.abandoned}"
        elif s.survey_only:
            outcome = "survey_only"
        elif s.terms_accepted is False:
            outcome = "declined"
    k = _go(k, Screen.THANKS, acts)
    return _close(k, acts, outcome)


def _open(k: Kiosk, acts: list[Action], session: Session, screen: Screen) -> Kiosk:
    k = dataclasses.replace(k, session=session, lang=KO, question=0)
    fields: dict[str, Any] = {"survey_only": session.survey_only}
    if session.stamp:
        fields["stamp"] = session.stamp
    if session.motion:
        fields["motion"] = session.motion
    acts.append(_log(session, "session_opened", **fields))
    acts.append(_log(session, "screen", screen=screen.value))
    return dataclasses.replace(k, screen=screen)


def transition(k: Kiosk, event: Event) -> tuple[Kiosk, list[Action]]:
    new, acts = _transition(k, event)
    if new.playing and new.screen is not Screen.PREVIEW:
        # However the customer left the preview, the video stops with it.
        acts.append(Action(Act.STOP_PLAYER))
        new = dataclasses.replace(new, playing=False)
    return new, acts


def _play(k: Kiosk, acts: list[Action]) -> Kiosk:
    s = k.session
    assert s is not None and s.rendered is not None
    acts.append(_log(s, "preview_played"))
    acts.append(Action(Act.PLAY, s.rendered))
    return dataclasses.replace(k, playing=True)


def _transition(k: Kiosk, event: Event) -> tuple[Kiosk, list[Action]]:
    acts: list[Action] = []
    kind, arg = event.kind, event.arg
    s = k.session
    screen = k.screen

    # Session lifecycle, from any screen ------------------------------------
    if kind is Ev.RECORDING_STARTED:
        k = _abandon(k, acts, "next_recording")
        session = Session(
            id=arg["id"],
            stamp=arg.get("stamp"),
            motion=arg.get("motion"),
            clip_dir=str(arg["clip_dir"]) if arg.get("clip_dir") else None,
        )
        return _open(k, acts, session, Screen.RECORDING), acts
    if kind is Ev.NEW_CUSTOMER:
        k = _abandon(k, acts, "new_customer")
        session = Session(id=arg, survey_only=True, no_video="survey_only")
        return _open(k, acts, session, Screen.SURVEY), acts
    if kind is Ev.WINDOW_CLOSED:
        if screen in (Screen.WAIT, Screen.QR, Screen.NO_VIDEO, Screen.THANKS):
            # The customer is through the survey: closing just ends the session.
            if s is not None:
                k = _thanks(k, acts)
            return _go(k, Screen.WELCOME, acts), acts
        k = _abandon(k, acts, "window_closed")
        return _go(k, Screen.WELCOME, acts), acts
    if kind in (Ev.RESET, Ev.CLOSE):
        k = _abandon(k, acts, "operator_reset" if kind is Ev.RESET else "app_closed")
        return _go(k, Screen.WELCOME, acts), acts
    if kind is Ev.SHOW_QR:
        if k.last_video is None:
            return k, acts
        if s is not None and s.video is not None and s.terms_accepted:
            return _show_qr(k, acts), acts
        if s is not None:
            return k, acts  # never interrupt the customer on the screen
        return _go(k, Screen.QR, acts), acts
    if kind is Ev.STOP_PLAYER:
        if k.playing:
            acts.append(Action(Act.STOP_PLAYER))
        return dataclasses.replace(k, playing=False), acts
    if kind is Ev.PLAYER_EXITED:
        if arg:
            acts.append(_log(s, "player_failed", error=str(arg)))
        return dataclasses.replace(k, playing=False), acts
    if kind is Ev.LANGUAGE:
        if arg not in LANGUAGES or arg == k.lang:
            return k, acts
        acts.append(_log(s, "language", language=arg))
        return dataclasses.replace(k, lang=arg), acts

    # Facts about the current take ------------------------------------------
    if kind is Ev.RECORDING_FAILED:
        if s is None or screen is not Screen.RECORDING:
            return k, acts
        acts.append(_log(s, "no_video", reason=f"recording_failed: {arg}"))
        k = _close(k, acts, "no_recording")
        return _go(k, Screen.WELCOME, acts), acts
    if kind is Ev.RECORDING_STOPPED:
        if s is None or screen is not Screen.RECORDING:
            return k, acts
        return _go(k, Screen.PROCESSING if k.preview else Screen.TERMS, acts), acts
    if kind is Ev.VIDEO_RENDERED:
        if s is None or s.stamp is None or arg.get("stamp") != s.stamp:
            return k, acts
        acts.append(_log(s, "video_rendered", path=str(arg["path"])))
        k = _with_session(k, rendered=str(arg["path"]))
        if screen is Screen.PROCESSING:
            return _play(_go(k, Screen.PREVIEW, acts), acts), acts
        return k, acts
    if kind is Ev.VIDEO_READY:
        if s is None or s.stamp is None or arg.get("stamp") != s.stamp:
            return k, acts
        video = Video(url=arg["url"], qr=str(arg["qr"]), key=arg["key"])
        acts.append(_log(s, "video", key=video.key, url=video.url))
        k = _with_session(k, video=video)
        if s.terms_accepted:
            k = dataclasses.replace(k, last_video=video)
        if screen is Screen.WAIT:
            k = _show_qr(k, acts)
        return k, acts
    if kind is Ev.NO_VIDEO:
        if s is None or s.stamp is None or arg.get("stamp") != s.stamp:
            return k, acts
        reason = str(arg.get("reason", "unknown"))
        acts.append(_log(s, "no_video", reason=reason))
        k = _with_session(k, no_video=reason)
        if screen is Screen.WAIT:
            k = _go(k, Screen.NO_VIDEO, acts)
        elif screen is Screen.PROCESSING:
            k = _go(k, Screen.TERMS, acts)  # nothing to show: on to the terms
        return k, acts

    # Timers ------------------------------------------------------------------
    if kind is Ev.TIMEOUT:
        if screen is Screen.PROCESSING:
            acts.append(_log(s, "timeout", screen=screen.value))
            return _go(k, Screen.TERMS, acts), acts
        if screen is Screen.PREVIEW and k.playing:
            return k, acts  # never cut the video off
        if screen is Screen.PREVIEW:
            acts.append(_log(s, "timeout", screen=screen.value))
            k = _close(k, acts, f"abandoned:{screen.value}")
            return _go(k, Screen.WELCOME, acts), acts
        if screen is Screen.SURVEY and s is not None:
            acts.append(_log(s, "timeout", screen=screen.value))
            k = _with_session(k, abandoned=screen.value)
            return _end_of_survey(k, acts), acts
        if screen is Screen.WAIT and s is not None:
            acts.append(_log(s, "timeout", screen=screen.value))
            return _thanks(k, acts), acts
        if screen in (Screen.QR, Screen.NO_VIDEO):
            return _thanks(k, acts), acts
        if screen is Screen.THANKS:
            return _go(k, Screen.WELCOME, acts), acts
        return k, acts

    # Customer taps -----------------------------------------------------------
    if s is None:
        if kind is Ev.QR_DONE and screen is Screen.QR:  # an operator replay
            return _go(k, Screen.WELCOME, acts), acts
        return k, acts

    if screen is Screen.PREVIEW:
        if kind is Ev.PLAY and s.rendered is not None:
            if k.playing:
                acts.append(Action(Act.STOP_PLAYER))  # restart from the beginning
            return _play(k, acts), acts
        if kind is Ev.PREVIEW_DONE:
            return _go(k, Screen.TERMS, acts), acts
        return k, acts

    if screen is Screen.TERMS and kind in (Ev.TERMS_ACCEPT, Ev.TERMS_DECLINE):
        consent = {key: bool(v) for key, v in dict(arg or {}).items()}
        accepted = kind is Ev.TERMS_ACCEPT
        if accepted and not required_accepted(consent):
            return k, acts
        status = ACCEPTED if accepted else DECLINED
        acts.append(
            _log(
                s,
                "terms_answered",
                accepted=accepted,
                consent=consent,
                terms_version=TERMS_VERSION,
                language=k.lang,
            )
        )
        if s.stamp and s.clip_dir:
            acts.append(
                Action(
                    Act.WRITE_CONSENT,
                    (
                        s.clip_dir,
                        s.stamp,
                        status,
                        {"consent": consent, "terms_version": TERMS_VERSION},
                    ),
                )
            )
            if accepted:
                acts.append(Action(Act.RELEASE_UPLOAD, s.stamp))
        k = _with_session(k, consent=consent, terms_accepted=accepted)
        if accepted:
            if s.video is not None:
                k = dataclasses.replace(k, last_video=s.video)
            return _go(k, Screen.SURVEY, acts, question=0), acts
        return _go(k, Screen.DECLINED, acts), acts

    if screen is Screen.DECLINED:
        if kind is Ev.DECLINED_BACK:
            return _go(k, Screen.TERMS, acts), acts
        if kind is Ev.DECLINED_SURVEY:
            return _go(k, Screen.SURVEY, acts, question=0), acts
        return k, acts

    if screen is Screen.SURVEY:
        question = q.CHOICE_QUESTIONS[k.question]
        if kind in (Ev.ANSWER, Ev.SKIP):
            value, extra = arg if kind is Ev.ANSWER else (None, {})
            extra = dict(extra or {})
            answers = {**s.answers, question.id: value, **extra}
            acts.append(
                _log(
                    s,
                    "answer",
                    q=question.id,
                    value=value,
                    extra=extra,
                    skipped=kind is Ev.SKIP,
                )  # fmt: skip
            )
            k = _with_session(k, answers=answers)
            if k.question + 1 < len(q.CHOICE_QUESTIONS):
                return dataclasses.replace(k, question=k.question + 1), acts
            return _end_of_survey(k, acts), acts
        if kind is Ev.BACK and k.question > 0:
            return dataclasses.replace(k, question=k.question - 1), acts
        return k, acts

    if screen is Screen.QR and kind is Ev.QR_DONE:
        return _thanks(k, acts), acts

    return k, acts


# Timers, chosen by the app per screen -----------------------------------------


def timeout_s(
    screen: Screen, idle_s: float, qr_s: float, playing: bool = False
) -> float | None:
    """How long `screen` may stay without a touch; None for no timer."""
    if playing:
        return None  # the video plays to its end, however long it is
    # TERMS and DECLINED have no timer: the consent screen stays until the
    # customer answers or the operator resets it.
    return {
        # Render (up to 300 s waiting for the TPV clip).
        Screen.PROCESSING: 600.0,
        Screen.PREVIEW: idle_s,
        Screen.SURVEY: idle_s,
        # Render (up to 300 s waiting for the TPV clip) plus upload.
        Screen.WAIT: 600.0,
        Screen.QR: qr_s,
        Screen.NO_VIDEO: 10.0,
        Screen.THANKS: 3.0,
    }.get(screen)
