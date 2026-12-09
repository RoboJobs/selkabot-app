"""GoPro adapter: applies a VideoMode to a WiredGoPro through the Open GoPro SDK.

One backend drives every supported model: the model's table module
(sw/camera/models.py) supplies the catalog and the SDK enum maps.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable, Mapping
from types import ModuleType
from typing import Any

from open_gopro.models.constants import SettingId, StatusId

from sw.camera.models import CameraModel
from sw.camera.modes import ModeCatalog, VideoMode


def camera_values(mode: VideoMode, table: ModuleType) -> tuple[Any, Any, Any]:
    """SDK enums (resolution, fps, lens) for a mode. Zoom is a percentage."""
    return (
        table.RESOLUTION_ENUM[(mode.ratio, mode.resolution)],
        table.FPS_ENUM[mode.fps],
        table.LENS_ENUM[mode.lens],
    )


def state_mismatches(
    mode: VideoMode, state: Mapping[Any, Any], table: ModuleType
) -> tuple[str, ...]:
    """Describe how the camera's reported state differs from `mode`.

    Only resolution, fps and lens can be read back here.
    A missing setting counts as a mismatch.
    """
    resolution, fps, lens = camera_values(mode, table)
    checks = (
        (SettingId.VIDEO_RESOLUTION, resolution, "resolution"),
        (SettingId.FRAMES_PER_SECOND, fps, "fps"),
        (SettingId.VIDEO_LENS, lens, "lens"),
    )
    problems: list[str] = []
    for setting, wanted, name in checks:
        if setting not in state:
            problems.append(f"{name}: not reported")
        elif state[setting] != wanted:
            problems.append(
                f"{name}: wanted {wanted.name}, camera reports {state[setting]}"
            )
    return tuple(problems)


def zoom_mismatches(
    mode: VideoMode, state: Mapping[Any, Any], table: ModuleType
) -> tuple[str, ...]:
    """Describe how the camera's zoom status differs from `mode`.

    The camera reports whether digital zoom is available for the current lens, and
    the zoom level in percent. Switching to a lens without zoom resets the level to 0.
    """
    expected_available = table.zoom_supported(mode)
    problems: list[str] = []
    if StatusId.ZOOM_AVAILABLE not in state:
        problems.append("zoom available: not reported")
    elif state[StatusId.ZOOM_AVAILABLE] != expected_available:
        problems.append(
            f"zoom available: wanted {expected_available}, "
            f"camera reports {state[StatusId.ZOOM_AVAILABLE]}"
        )
    if StatusId.ZOOM_LEVEL not in state:
        problems.append("zoom level: not reported")
    elif state[StatusId.ZOOM_LEVEL] != mode.zoom:
        problems.append(
            f"zoom level: wanted {mode.zoom}, "
            f"camera reports {state[StatusId.ZOOM_LEVEL]}"
        )
    return tuple(problems)


# After a resolution/fps/lens change the camera takes a moment to make digital
# zoom available (about 0.7 s on a HERO13); until then it rejects zoom commands.
ZOOM_SETTLE_S = 3.0
ZOOM_RETRY_S = 0.1
STATE_RETRY_S = 0.2


async def _send(command: Awaitable[Any], what: str) -> None:
    response = await command
    if not response.ok:
        raise RuntimeError(f"camera rejected {what}: {response.status}")


async def _send_retrying(
    command: Callable[[], Awaitable[Any]], what: str, settle_s: float
) -> None:
    """Send `command` until the camera accepts it or `settle_s` has passed."""
    deadline = time.monotonic() + settle_s
    while True:
        response = await command()
        if response.ok:
            return
        if time.monotonic() >= deadline:
            raise RuntimeError(f"camera rejected {what}: {response.status}")
        await asyncio.sleep(ZOOM_RETRY_S)


class GoProBackend:
    """Applies a model's video modes to a connected WiredGoPro.

    Settings are sent in order: resolution, fps, lens, then zoom. Changing the
    resolution can change which fps and lens values are valid, so zoom goes
    last. Zoom is only sent where the lens supports it: the camera rejects zoom
    commands with SuperView and Narrow, even for 0, and it resets the zoom
    level itself when switching to those lenses. Right after a mode change the
    camera rejects zoom for a moment, so the zoom command is retried for up to
    ZOOM_SETTLE_S. After the last command the camera's state is read back and
    checked, again for up to ZOOM_SETTLE_S while the camera settles.

    Args:
        gopro: A connected WiredGoPro (or any object with the same attributes).
        model: The camera's model profile (table and catalog).
        catalog: Mode catalog. Defaults to the model's own.
    """

    def __init__(
        self, gopro: Any, model: CameraModel, catalog: ModeCatalog | None = None
    ) -> None:
        self._gopro = gopro
        self._model = model
        self._table = model.table
        self._catalog = catalog if catalog is not None else model.build_catalog()

    @property
    def catalog(self) -> ModeCatalog:
        return self._catalog

    async def apply_mode(self, mode: VideoMode) -> None:
        if not self._catalog.is_valid(mode):
            raise ValueError(
                f"{mode.label} is not a valid {self._model.display_name} mode"
            )
        resolution, fps, lens = camera_values(mode, self._table)
        http = self._gopro.http_setting
        await _send(http.video_resolution.set(resolution), "video resolution")
        await _send(http.frames_per_second.set(fps), "frames per second")
        await _send(http.video_lens.set(lens), "video lens")
        if self._table.zoom_supported(mode):
            await _send_retrying(
                lambda: self._gopro.http_command.set_digital_zoom(percent=mode.zoom),
                "digital zoom",
                ZOOM_SETTLE_S,
            )

        await self._check_state(mode)

    async def _check_state(self, mode: VideoMode) -> None:
        """Read the state back until it matches `mode`, for up to ZOOM_SETTLE_S.

        The camera updates its zoom status a moment after a mode change, and
        may drop a zoom level sent while it settled; a dropped level is sent
        again.
        """
        deadline = time.monotonic() + ZOOM_SETTLE_S
        while True:
            state = (await self._gopro.http_command.get_camera_state()).data
            problems = state_mismatches(mode, state, self._table) + zoom_mismatches(
                mode, state, self._table
            )
            if not problems:
                return
            if time.monotonic() >= deadline:
                raise RuntimeError(
                    f"camera did not keep {mode.label}: " + "; ".join(problems)
                )
            if (
                self._table.zoom_supported(mode)
                and state.get(StatusId.ZOOM_AVAILABLE) is True
                and state.get(StatusId.ZOOM_LEVEL) != mode.zoom
            ):
                await self._gopro.http_command.set_digital_zoom(percent=mode.zoom)
            await asyncio.sleep(STATE_RETRY_S)
