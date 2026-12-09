"""GoPro adapter: applies a VideoMode to a WiredGoPro through the Open GoPro SDK.

One backend drives every supported model: the model's table module
(sw/camera/models.py) supplies the catalog and the SDK enum maps.
"""

from __future__ import annotations

from collections.abc import Awaitable, Mapping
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


async def _send(command: Awaitable[Any], what: str) -> None:
    response = await command
    if not response.ok:
        raise RuntimeError(f"camera rejected {what}: {response.status}")


class GoProBackend:
    """Applies a model's video modes to a connected WiredGoPro.

    Settings are sent in order: resolution, fps, lens, then zoom. Changing the
    resolution can change which fps and lens values are valid, so zoom goes
    last. Zoom is only sent where the lens supports it: the camera rejects zoom
    commands with SuperView and Narrow, even for 0, and it resets the zoom
    level itself when switching to those lenses. After the last command the
    camera's state is read back and checked.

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
            await _send(
                self._gopro.http_command.set_digital_zoom(percent=mode.zoom),
                "digital zoom",
            )

        state = (await self._gopro.http_command.get_camera_state()).data
        problems = state_mismatches(mode, state, self._table) + zoom_mismatches(
            mode, state, self._table
        )
        if problems:
            raise RuntimeError(
                f"camera did not keep {mode.label}: " + "; ".join(problems)
            )
