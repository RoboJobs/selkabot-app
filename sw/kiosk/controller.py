"""Runs the customer screen: feeds events to the state machine and carries out
its actions (journal lines, consent files, upload releases, timers, redraws).

With `preview` on, it also plays the rendered video in VLC (`player.py`).

Call from the Tk thread only. Timers go through the injected `schedule` /
`cancel` functions (Tk's `after` / `after_cancel` in the app), so tests can run
without a display. A failure here is logged and shown to the operator; it
never raises into the camera or robot code.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sw.kiosk import consent as consent_file
from sw.kiosk import state as st
from sw.kiosk.journal import DEFAULT_DATA_DIR, Journal
from sw.kiosk.player import VideoPlayer

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class KioskConfig:
    enabled: bool = False
    data_dir: Path = DEFAULT_DATA_DIR
    qr_timeout_s: float = 90.0
    idle_timeout_s: float = 60.0
    # Show the rendered video full screen in VLC before the terms.
    preview: bool = False
    vlc_screen: int | None = None  # monitor number for full screen; None: VLC's
    vlc_args: tuple[str, ...] = ()  # extra VLC flags


def kiosk_config(raw: Any) -> KioskConfig:
    """The `kiosk` block of livestream_config.json; bad values fall back to defaults."""
    if not isinstance(raw, dict):
        return KioskConfig()
    default = KioskConfig()

    def number(key: str, fallback: float) -> float:
        value = raw.get(key, fallback)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return fallback
        return float(value) if value > 0 else fallback

    data_dir = raw.get("data_dir")
    screen = raw.get("vlc_screen")
    args = raw.get("vlc_args")
    return KioskConfig(
        enabled=raw.get("enabled") is True,
        data_dir=(
            Path(data_dir).expanduser()
            if isinstance(data_dir, str) and data_dir
            else default.data_dir
        ),
        qr_timeout_s=number("qr_timeout_s", default.qr_timeout_s),
        idle_timeout_s=number("idle_timeout_s", default.idle_timeout_s),
        preview=raw.get("preview") is True,
        vlc_screen=(
            screen
            if isinstance(screen, int) and not isinstance(screen, bool) and screen >= 0
            else None
        ),
        vlc_args=(
            tuple(args)
            if isinstance(args, list) and all(isinstance(a, str) for a in args)
            else ()
        ),
    )


class KioskController:
    def __init__(
        self,
        journal: Journal,
        config: KioskConfig,
        schedule: Callable[[int, Callable[[], None]], Any],
        cancel: Callable[[Any], None],
        on_release_upload: Callable[[str], None],
        on_change: Callable[[], None] = lambda: None,
        player: VideoPlayer | None = None,
    ) -> None:
        self.journal = journal
        self.config = config
        self._schedule = schedule
        self._cancel = cancel
        self._on_release_upload = on_release_upload
        self._on_change = on_change
        self.render: Callable[[st.Kiosk], None] | None = None
        self.player = player or VideoPlayer(
            schedule,
            lambda: self.event(st.Ev.PLAYER_EXITED),
            screen=config.vlc_screen,
            extra_args=config.vlc_args,
        )
        self.player_error: str | None = None
        self.state = st.initial(preview=config.preview)
        self._timer: Any = None
        self.consent_error: str | None = None
        self.journal.append(None, "app_started")

    # Inputs ------------------------------------------------------------------

    def event(self, kind: st.Ev, arg: Any = None) -> None:
        before = self.state
        try:
            self.state, actions = st.transition(self.state, st.Event(kind, arg))
            for action in actions:
                self._do(action)
        except Exception:  # pylint: disable=broad-except
            logger.exception("Customer screen failed on %s", kind)
        self._restart_timer()
        if self.render is not None and self.state != before:
            try:
                self.render(self.state)
            except Exception:  # pylint: disable=broad-except
                logger.exception("Customer screen could not be drawn")
        self._on_change()

    def touched(self) -> None:
        """Any touch on the customer screen restarts its idle timer."""
        self._restart_timer()

    # Operator-facing status ----------------------------------------------------

    @property
    def errors(self) -> list[str]:
        problems = []
        if not self.journal.ok:
            problems.append(f"SURVEY DATA NOT SAVED: {self.journal.last_error}")
        if self.consent_error:
            problems.append(f"Consent file: {self.consent_error}")
        if self.player_error:
            problems.append(f"Video player: {self.player_error}")
        return problems

    def status_text(self) -> str:
        k = self.state
        text = f"Customer screen: {k.screen.value}"
        if k.screen is st.Screen.SURVEY:
            text += f" {k.question + 1}"
        if k.session is not None:
            text += f" ({k.session.id})"
        if k.playing:
            text += ", video playing"
        return text

    # Actions -----------------------------------------------------------------

    def _do(self, action: st.Action) -> None:
        if action.kind is st.Act.LOG:
            session, ev, fields = action.arg
            self.journal.append(session, ev, **fields)
        elif action.kind is st.Act.WRITE_CONSENT:
            clip_dir, stamp, status, fields = action.arg
            self.write_consent(Path(clip_dir), stamp, status, **fields)
        elif action.kind is st.Act.RELEASE_UPLOAD:
            self._on_release_upload(action.arg)
        elif action.kind is st.Act.PLAY:
            self._play(action.arg)
        elif action.kind is st.Act.STOP_PLAYER:
            self.player.stop()

    def _play(self, path: str) -> None:
        try:
            self.player.play(path)
        except OSError as e:
            error = self.player_error = str(e)
            logger.error("Video %s could not be played: %s", path, error)
            # Not from inside this event: the state learns it right after.
            self._schedule(0, lambda: self.event(st.Ev.PLAYER_EXITED, error))
            return
        self.player_error = None

    def write_consent(self, clip_dir: Path, stamp: str, status: str, **fields) -> bool:
        try:
            consent_file.write_consent(clip_dir, stamp, status, **fields)
        except OSError as e:
            self.consent_error = f"{stamp}: {e}"
            logger.error("Consent file for %s not written: %s", stamp, e)
            self.journal.append(None, "consent_write_failed", stamp=stamp, error=str(e))
            return False
        self.consent_error = None
        return True

    def _restart_timer(self) -> None:
        if self._timer is not None:
            self._cancel(self._timer)
            self._timer = None
        seconds = st.timeout_s(
            self.state.screen,
            self.config.idle_timeout_s,
            self.config.qr_timeout_s,
            playing=self.state.playing,
        )
        if seconds is not None:
            self._timer = self._schedule(int(seconds * 1000), self._timed_out)

    def _timed_out(self) -> None:
        self._timer = None
        self.event(st.Ev.TIMEOUT)
