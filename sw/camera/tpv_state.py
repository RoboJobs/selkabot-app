"""Pure state machine for the optional TPV (tripod) camera.

`transition(tpv, event)` returns the new `Tpv` and the actions the Tk app must
carry out, in order. It never touches Tk or a camera, so every case is
unit-testable. The FPV camera's flow is not driven by this machine: the app
only tells it about FPV start/stop so the TPV camera can follow.

Rules (see docs/design/feature/double-camera-recording.md, "TPV state machine"):
- One TPV command in flight at a time, plus at most one Stop queued behind a
  pending Start.
- "Recording" only after the camera confirmed the start.
- A deadline never cancels a command: the state becomes UNKNOWN, and the late
  result, when it comes, is applied normally. Deadlines run from when the
  command is posted, so a Stop queued behind a stuck Start also expires.
- Reconnect/Reset only outside a take (no pre-roll, no FPV recording).
- A take's TPV part is "settled" once nothing is recording or in flight for it;
  the app then records the outcome and may download. A pre-roll that was
  cancelled, or never joined by an FPV recording, is discarded instead.
"""

from __future__ import annotations

import dataclasses
import enum
from dataclasses import dataclass
from typing import Any


class TpvState(enum.Enum):
    DISABLED = "disabled"  # no TPV camera configured
    CONNECTING = "connecting"
    IDLE = "idle"
    STARTING = "starting"  # start sent, no answer yet
    RECORDING = "recording"  # start confirmed
    STOPPING = "stopping"  # stop sent, no answer yet
    DOWNLOADING = "downloading"
    UNKNOWN = "unknown"  # a deadline passed: the camera may or may not have acted
    FAILED = "failed"  # connection failed or lost


class Cmd(enum.Enum):
    """Commands the TPV worker runs, one at a time."""

    CONNECT = "connect"
    START = "start"
    STOP = "stop"
    DOWNLOAD = "download"
    PREVIEW = "preview"


class Ev(enum.Enum):
    RECONNECT_PRESSED = "reconnect_pressed"
    RESET_PRESSED = "reset_pressed"
    PREROLL_PRESSED = "preroll_pressed"
    CANCEL_PRESSED = "cancel_pressed"
    PREROLL_TIMEOUT = "preroll_timeout"
    PREVIEW_REQUESTED = "preview_requested"  # arg: enabled
    DOWNLOAD_REQUESTED = "download_requested"
    FPV_START_REQUESTED = "fpv_start_requested"
    FPV_STARTED = "fpv_started"
    FPV_START_FAILED = "fpv_start_failed"
    FPV_STOPPED = "fpv_stopped"  # the FPV stop answered (or failed for good)
    DONE = "done"  # arg: Cmd
    FAILED = "failed"  # arg: (Cmd, reason)
    DEADLINE = "deadline"  # arg: Cmd
    CONNECTION_LOST = "connection_lost"  # arg: reason


class Act(enum.Enum):
    CONNECT = "connect"
    ABANDON = "abandon"  # discard the worker (and its late results) before CONNECT
    START = "start"  # arg: preroll (bool)
    STOP = "stop"
    DOWNLOAD = "download"
    SET_PREVIEW = "set_preview"  # arg: enabled
    SCHEDULE_PREROLL_TIMEOUT = "schedule_preroll_timeout"
    CANCEL_PREROLL_TIMEOUT = "cancel_preroll_timeout"
    TAKE_SETTLED = "take_settled"  # TPV part of the open take is done
    TAKE_DISCARDED = "take_discarded"  # pre-roll cancelled or never joined: no take


@dataclass(frozen=True)
class Event:
    kind: Ev
    arg: Any = None


@dataclass(frozen=True)
class Action:
    kind: Act
    arg: Any = None


@dataclass(frozen=True)
class Tpv:
    """The TPV camera's state plus the facts the transitions need."""

    state: TpvState
    in_flight: Cmd | None = None
    timed_out: bool = False  # the in-flight command passed its deadline
    stop_queued: bool = False  # a Stop waits behind the in-flight Start
    in_take: bool = False  # the TPV camera is part of an open take
    preroll: bool = False  # that take began with "Pre-roll start"
    fpv_active: bool = False  # FPV start requested and not yet stopped
    fpv_joined: bool = False  # an FPV recording started within this take
    discard: bool = False  # the take is cancelled: discard it once settled
    error: str | None = None  # last failure, for the status text


S = TpvState
_replace = dataclasses.replace


def initial(configured: bool) -> tuple[Tpv, list[Action]]:
    """Start state: connect a configured camera, or stay disabled."""
    if not configured:
        return Tpv(S.DISABLED), []
    return Tpv(S.CONNECTING, in_flight=Cmd.CONNECT), [Action(Act.CONNECT)]


def can_reconnect(t: Tpv) -> bool:
    return (
        t.state is S.FAILED
        and t.in_flight is None
        and not t.in_take
        and not t.fpv_active
    )


def can_reset(t: Tpv) -> bool:
    return t.state in (S.UNKNOWN, S.FAILED) and not t.in_take and not t.fpv_active


def can_preroll(t: Tpv) -> bool:
    return (
        t.state is S.IDLE and t.in_flight is None and not t.in_take and not t.fpv_active
    )


def can_cancel_preroll(t: Tpv) -> bool:
    return (
        t.in_take
        and t.preroll
        and not t.fpv_active
        and not t.discard
        and t.state in (S.STARTING, S.RECORDING, S.UNKNOWN)
    )


def can_set_preview(t: Tpv) -> bool:
    return can_preroll(t)


def transition(t: Tpv, event: Event) -> tuple[Tpv, list[Action]]:
    kind, arg = event.kind, event.arg
    if t.state is S.DISABLED:
        return t, []

    # Buttons ------------------------------------------------------------------
    if kind is Ev.RECONNECT_PRESSED:
        if not can_reconnect(t):
            return t, []
        return _connecting(t), [Action(Act.CONNECT)]
    if kind is Ev.RESET_PRESSED:
        if not can_reset(t):
            return t, []
        return _connecting(t), [Action(Act.ABANDON), Action(Act.CONNECT)]
    if kind is Ev.PREROLL_PRESSED:
        if not can_preroll(t):
            return t, []
        return (
            _replace(
                t,
                state=S.STARTING,
                in_flight=Cmd.START,
                in_take=True,
                preroll=True,
                fpv_joined=False,
                discard=False,
                error=None,
            ),
            [Action(Act.START, True), Action(Act.SCHEDULE_PREROLL_TIMEOUT)],
        )
    if kind in (Ev.CANCEL_PRESSED, Ev.PREROLL_TIMEOUT):
        if not can_cancel_preroll(t):
            return t, []
        new, actions = _request_stop(_replace(t, discard=True))
        cancel = (
            [Action(Act.CANCEL_PREROLL_TIMEOUT)] if kind is Ev.CANCEL_PRESSED else []
        )
        return new, cancel + actions
    if kind is Ev.PREVIEW_REQUESTED:
        if not can_set_preview(t):
            return t, []
        return _replace(t, in_flight=Cmd.PREVIEW), [Action(Act.SET_PREVIEW, arg)]
    if kind is Ev.DOWNLOAD_REQUESTED:
        if t.state is not S.IDLE or t.in_flight is not None or t.in_take:
            return t, []
        return (
            _replace(t, state=S.DOWNLOADING, in_flight=Cmd.DOWNLOAD),
            [Action(Act.DOWNLOAD)],
        )

    # FPV lifecycle ------------------------------------------------------------
    if kind is Ev.FPV_START_REQUESTED:
        t = _replace(t, fpv_active=True)
        if t.in_take:  # pre-roll already running: the FPV recording joins it
            return _replace(t, fpv_joined=True), []
        if t.state is S.IDLE and t.in_flight is None:
            return (
                _replace(
                    t,
                    state=S.STARTING,
                    in_flight=Cmd.START,
                    in_take=True,
                    preroll=False,
                    fpv_joined=True,
                    discard=False,
                    error=None,
                ),
                [Action(Act.START, False)],
            )
        return t, []  # TPV not usable: this take is FPV-only
    if kind is Ev.FPV_STARTED:
        if t.in_take and t.preroll:
            return t, [Action(Act.CANCEL_PREROLL_TIMEOUT)]
        return t, []
    if kind is Ev.FPV_START_FAILED:
        t = _replace(t, fpv_active=False)
        if not t.in_take:
            return t, []
        if t.preroll:  # keep pre-rolling; the operator may press Start again
            return _replace(t, fpv_joined=False), []
        return _request_stop(_replace(t, discard=True))
    if kind is Ev.FPV_STOPPED:
        t = _replace(t, fpv_active=False)
        if not t.in_take:
            return t, []
        return _request_stop(t)

    # Worker results -------------------------------------------------------------
    if kind is Ev.DONE:
        return _done(t, arg)
    if kind is Ev.FAILED:
        cmd, reason = arg
        return _failed(t, cmd, str(reason))
    if kind is Ev.DEADLINE:
        if arg is Cmd.STOP and t.stop_queued:
            # The Stop is stuck behind a Start that never answered. Deadlines run
            # from when a command is posted, so this fires; settle the take.
            return _settle(_replace(t, state=S.UNKNOWN, timed_out=True), force=True)
        if arg is not t.in_flight or t.timed_out:
            return t, []
        t = _replace(t, state=S.UNKNOWN, timed_out=True)
        if arg is Cmd.STOP:
            # Don't hold the take open for an answer that may never come; a late
            # result is still recorded by the app.
            return _settle(t, force=True)
        return t, []
    if kind is Ev.CONNECTION_LOST:
        t = _replace(
            t,
            state=S.FAILED,
            in_flight=None,
            timed_out=False,
            stop_queued=False,
            error=str(arg),
        )
        return _settle(t, force=True)

    return t, []


def _connecting(t: Tpv) -> Tpv:
    return _replace(
        t,
        state=S.CONNECTING,
        in_flight=Cmd.CONNECT,
        timed_out=False,
        stop_queued=False,
        error=None,
    )


def _request_stop(t: Tpv) -> tuple[Tpv, list[Action]]:
    """Stop the TPV recording of the open take, or settle it if nothing records."""
    if t.stop_queued or t.in_flight is Cmd.STOP:
        return t, []  # already stopping
    if t.in_flight is Cmd.START:  # pending (possibly timed out): queue behind it
        return _replace(t, stop_queued=True), [Action(Act.STOP)]
    if t.in_flight is None and t.state in (S.RECORDING, S.UNKNOWN):
        # UNKNOWN: stopping an idle camera is harmless and settles the state.
        return _replace(t, state=S.STOPPING, in_flight=Cmd.STOP), [Action(Act.STOP)]
    return _settle(t)


def _settle(t: Tpv, force: bool = False) -> tuple[Tpv, list[Action]]:
    """Close the TPV part of the take once nothing records or is in flight for it
    and the FPV camera has stopped (or `force`)."""
    if not t.in_take:
        return t, []
    busy = (
        t.in_flight in (Cmd.START, Cmd.STOP) or t.stop_queued or t.state is S.RECORDING
    )
    if not force and (busy or t.fpv_active):
        return t, []
    discard = t.discard or not t.fpv_joined
    t = _replace(t, in_take=False, preroll=False, discard=False, fpv_joined=False)
    return t, [Action(Act.TAKE_DISCARDED if discard else Act.TAKE_SETTLED)]


def _done(t: Tpv, cmd: Cmd) -> tuple[Tpv, list[Action]]:
    if cmd is not t.in_flight:
        return t, []  # stale: from an abandoned worker or a lost connection
    if cmd is Cmd.CONNECT:
        return _replace(
            t, state=S.IDLE, in_flight=None, timed_out=False, error=None
        ), []
    if cmd is Cmd.START:
        if t.stop_queued:  # the queued Stop runs now
            return (
                _replace(
                    t,
                    state=S.STOPPING,
                    in_flight=Cmd.STOP,
                    stop_queued=False,
                    timed_out=False,
                ),
                [],
            )
        return _replace(t, state=S.RECORDING, in_flight=None, timed_out=False), []
    if cmd is Cmd.STOP:
        return _settle(_replace(t, state=S.IDLE, in_flight=None, timed_out=False))
    # DOWNLOAD, PREVIEW
    return _replace(t, state=S.IDLE, in_flight=None, timed_out=False), []


def _failed(t: Tpv, cmd: Cmd, reason: str) -> tuple[Tpv, list[Action]]:
    if cmd is not t.in_flight:
        return t, []
    if cmd is Cmd.CONNECT:
        return _replace(
            t, state=S.FAILED, in_flight=None, timed_out=False, error=reason
        ), []
    if cmd is Cmd.START:
        if t.stop_queued:  # the queued Stop still runs and settles the state
            return (
                _replace(
                    t,
                    state=S.STOPPING,
                    in_flight=Cmd.STOP,
                    stop_queued=False,
                    timed_out=False,
                    error=reason,
                ),
                [],
            )
        t = _replace(t, state=S.IDLE, in_flight=None, timed_out=False, error=reason)
        if t.preroll and not t.fpv_active:
            t = _replace(t, discard=True)  # a pre-roll that never started
        return _settle(t, force=True)
    if cmd is Cmd.STOP:
        # The camera may still be recording.
        t = _replace(t, state=S.UNKNOWN, in_flight=None, timed_out=False, error=reason)
        return _settle(t, force=True)
    # DOWNLOAD, PREVIEW: the camera is still connected.
    return _replace(t, state=S.IDLE, in_flight=None, timed_out=False, error=reason), []


# Presentation -----------------------------------------------------------------


def status_text(t: Tpv, name: str = "TPV") -> str:
    """One line for the TPV row. `name` identifies the camera, e.g. "TPV HERO13"."""
    s = t.state
    if s is S.DISABLED:
        return ""
    if s is S.CONNECTING:
        return f"{name} connecting…"
    if s is S.IDLE:
        if t.in_flight is Cmd.PREVIEW:
            return f"{name} switching preview…"
        if t.error:
            return f"{name} ready (last command failed: {t.error})"
        return f"{name} ready"
    if s is S.STARTING:
        return f"{name} stopping…" if t.stop_queued else f"{name} starting…"
    if s is S.RECORDING:
        if t.preroll and not t.fpv_active:
            return f"● {name} pre-roll"
        return f"● {name} recording"
    if s is S.STOPPING:
        return f"{name} stopping…"
    if s is S.DOWNLOADING:
        return f"{name} downloading…"
    if s is S.UNKNOWN:
        return f"{name} state unknown (no answer)"
    return f"{name} not available: {t.error}"


def fpv_suffix(t: Tpv) -> str:
    """Appended to the FPV recording status line."""
    if t.state is S.DISABLED:
        return ""
    if t.state is S.RECORDING:
        return " · TPV recording"
    if t.state is S.STARTING and not t.stop_queued:
        return " · TPV starting…"
    if t.state is S.UNKNOWN:
        return " · TPV state unknown"
    return " · TPV NOT recording"
