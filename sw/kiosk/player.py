"""Plays the customer's rendered video full screen in VLC, a separate process.

The app never waits on VLC: it starts it, then looks every half second whether
it has exited (end of the video, or Stop in VLC's control bar). Only an exit
VLC made itself is reported through `on_exit`, with an error text if VLC
failed; `stop()` is the caller's own decision and reports nothing. Only one VLC
runs at a time.

VLC gets the app's environment without what opencv-python adds on import: its
bundled Qt's plugin path, fonts and libraries. With them, VLC's own Qt cannot
load its platform plugin and VLC aborts at once, showing nothing.
"""

from __future__ import annotations

import logging
import os
import subprocess
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

POLL_MS = 500
VLC = "vlc"
# Set by opencv-python's cv2 to its bundled Qt; wrong for any other Qt program.
_QT_VARS = ("QT_QPA_PLATFORM_PLUGIN_PATH", "QT_QPA_FONTDIR", "QT_PLUGIN_PATH")


def player_env(env: dict[str, str] | None = None) -> dict[str, str]:
    """`env` (default: this process's) without opencv-python's Qt settings."""
    env = dict(os.environ if env is None else env)
    for var in _QT_VARS:
        if "cv2" in env.get(var, ""):
            del env[var]
    paths = [p for p in env.get("LD_LIBRARY_PATH", "").split(":") if p]
    kept = [p for p in paths if "/cv2" not in p]
    if kept:
        env["LD_LIBRARY_PATH"] = ":".join(kept)
    else:
        env.pop("LD_LIBRARY_PATH", None)
    return env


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
        on_exit: Callable[[str | None], None],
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
            stderr=subprocess.DEVNULL, env=player_env(),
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
            code = proc.poll()
            if code == 0:
                self._on_exit(None)
            else:
                logger.error("VLC exited with code %s", code)
                self._on_exit(f"VLC exited with code {code}")

        self._schedule(POLL_MS, check)
