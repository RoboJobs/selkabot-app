"""Plays the customer's rendered video full screen in VLC, a separate process.

The app never waits on VLC: it starts it, then looks every half second whether
it has exited (end of the video, or Stop in VLC's control bar). Only a natural
exit is reported through `on_exit`; `stop()` is the caller's own decision and
reports nothing. Only one VLC runs at a time.
"""

from __future__ import annotations

import logging
import subprocess
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

POLL_MS = 500
VLC = "vlc"


def vlc_command(
    path: str | Path, screen: int | None = None, extra: Sequence[str] = ()
) -> list[str]:
    cmd = [
        VLC,
        "--fullscreen",
        "--play-and-exit",  # close at the end or on Stop: back to the kiosk
        "--no-one-instance",  # this process plays it, not an open VLC
        "--no-video-title-show",
        "--qt-continue=0",  # always from the beginning, never "continue at…"
        "--no-qt-privacy-ask",
    ]
    if screen is not None:
        cmd.append(f"--qt-fullscreen-screennumber={screen}")
    return [*cmd, *extra, str(path)]


class VideoPlayer:
    def __init__(
        self,
        schedule: Callable[[int, Callable[[], None]], Any],
        on_exit: Callable[[], None],
        screen: int | None = None,
        extra_args: Sequence[str] = (),
        popen: Callable[..., Any] = subprocess.Popen,
    ) -> None:
        self._schedule = schedule
        self._on_exit = on_exit
        self._screen = screen
        self._extra = tuple(extra_args)
        self._popen = popen
        self._proc: Any = None

    @property
    def playing(self) -> bool:
        return self._proc is not None

    def play(self, path: str | Path) -> None:
        """Start VLC on `path`, stopping any video still playing. Raises OSError
        if VLC cannot be started."""
        self.stop()
        if not Path(path).is_file():
            raise FileNotFoundError(f"no video at {path}")
        cmd = vlc_command(path, self._screen, self._extra)
        logger.info("Playing %s", path)
        self._proc = self._popen(
            cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )  # fmt: skip
        self._watch(self._proc)

    def stop(self) -> None:
        proc, self._proc = self._proc, None
        if proc is None or proc.poll() is not None:
            return
        proc.terminate()
        try:
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()

    def _watch(self, proc: Any) -> None:
        def check() -> None:
            if proc is not self._proc:
                return  # stopped, or replaced by a newer one
            if proc.poll() is None:
                self._schedule(POLL_MS, check)
                return
            self._proc = None
            self._on_exit()

        self._schedule(POLL_MS, check)
