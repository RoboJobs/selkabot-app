"""Runs the customer screen: feeds events to the state machine and carries out
its actions (journal lines, consent files, upload releases, timers, redraws).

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

logger = logging.getLogger(__name__)

DEFAULT_GEOMETRY = "1280x800+1920+0"


@dataclass(frozen=True)
class KioskConfig:
    enabled: bool = False
    geometry: str = DEFAULT_GEOMETRY
    fullscreen: bool = True
    data_dir: Path = DEFAULT_DATA_DIR
    qr_timeout_s: float = 90.0
    idle_timeout_s: float = 60.0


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
    geometry = raw.get("geometry")
    return KioskConfig(
        enabled=raw.get("enabled") is True,
        geometry=geometry
        if isinstance(geometry, str) and geometry
        else default.geometry,
        fullscreen=raw.get("fullscreen", True) is not False,
        data_dir=(
            Path(data_dir).expanduser()
            if isinstance(data_dir, str) and data_dir
            else default.data_dir
        ),
        qr_timeout_s=number("qr_timeout_s", default.qr_timeout_s),
        idle_timeout_s=number("idle_timeout_s", default.idle_timeout_s),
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
    ) -> None:
        self.journal = journal
        self.config = config
        self._schedule = schedule
        self._cancel = cancel
        self._on_release_upload = on_release_upload
        self._on_change = on_change
        self.render: Callable[[st.Kiosk], None] | None = None
        self.state = st.initial()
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
        return problems

    def status_text(self) -> str:
        k = self.state
        text = f"Customer screen: {k.screen.value}"
        if k.screen is st.Screen.SURVEY:
            text += f" {k.question + 1}"
        if k.session is not None:
            text += f" ({k.session.id})"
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
            self.state.screen, self.config.idle_timeout_s, self.config.qr_timeout_s
        )
        if seconds is not None:
            self._timer = self._schedule(int(seconds * 1000), self._timed_out)

    def _timed_out(self) -> None:
        self._timer = None
        self.event(st.Ev.TIMEOUT)
