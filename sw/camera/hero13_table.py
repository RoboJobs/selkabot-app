"""GoPro HERO13 Black video modes for the livestream rig.

Source: GoPro's HERO13 Black video settings, limited to the modes that suit a
camera filming the robot from a tripod (the TPV role) or standing in for the
HERO10 on the robot. The HERO13 uses the same Open GoPro setting IDs and 16:9
resolution values as the HERO10.

Verified on a HERO13 Black (firmware H24.01.02.10.00) with
`uv run python -m sw.camera_probe --model hero13`. The camera rejects:
- 5.3K at 120 fps (16:9 5.3K is 30 and 60 fps only);
- 2.7K below 240 fps (on the HERO13, 16:9 2.7K is the 240 fps mode only);
- the Linear + Horizon Leveling lens, with HyperSmooth off (GoPro's horizon
  leveling needs HyperSmooth). A tripod camera does not need it.
Digital zoom works in every row, but the camera reports it available only a
moment after each mode change (see gopro_backend.ZOOM_SETTLE_S).
The default is 1080p 30 fps Wide (since 2026-12-13; it was SuperView before).
1080p 30 fps SuperView was added on 2026-12-10 without zoom, as on the HERO10;
it can still be picked, but it has not been probed yet.
Re-run the probe after a firmware update and remove any row it rejects.

Like sw/camera/hero10_table.py this module is data only.
"""

from __future__ import annotations

from open_gopro.models.constants.settings import (
    FramesPerSecond,
    VideoLens,
    VideoResolution,
)

from sw.camera.hero10_table import (
    LENS_LINEAR,
    LENS_SUPERVIEW,
    LENS_WIDE,
    RATIO_16_9,
    ZOOM_MAX_PERCENT,
    TableRow,
)
from sw.camera.modes import NO_ZOOM, ModeCatalog, VideoMode

_LENSES = (LENS_WIDE, LENS_LINEAR)

ROWS: tuple[TableRow, ...] = (
    TableRow(RATIO_16_9, "5.3K", (30, 60), _LENSES, _LENSES),
    TableRow(RATIO_16_9, "4K", (30, 60, 120), _LENSES, _LENSES),
    TableRow(RATIO_16_9, "2.7K", (240,), _LENSES, _LENSES),
    TableRow(RATIO_16_9, "1080", (30, 60, 120, 240), _LENSES, _LENSES),
    # SuperView: no digital zoom.
    TableRow(RATIO_16_9, "1080", (30,), (LENS_SUPERVIEW,), ()),
)

RESOLUTION_ENUM: dict[tuple[str, str], VideoResolution] = {
    (RATIO_16_9, "5.3K"): VideoResolution.NUM_5_3K,
    (RATIO_16_9, "4K"): VideoResolution.NUM_4K,
    (RATIO_16_9, "2.7K"): VideoResolution.NUM_2_7K,
    (RATIO_16_9, "1080"): VideoResolution.NUM_1080,
}

FPS_ENUM: dict[int, FramesPerSecond] = {
    240: FramesPerSecond.NUM_240_0,
    120: FramesPerSecond.NUM_120_0,
    60: FramesPerSecond.NUM_60_0,
    30: FramesPerSecond.NUM_30_0,
}

LENS_ENUM: dict[str, VideoLens] = {
    LENS_WIDE: VideoLens.WIDE,
    LENS_LINEAR: VideoLens.LINEAR,
    LENS_SUPERVIEW: VideoLens.SUPERVIEW,
}

DEFAULT_MODE = VideoMode(RATIO_16_9, "1080", 30, LENS_WIDE, NO_ZOOM)


def zoom_supported(mode: VideoMode) -> bool:
    """True if the table allows digital zoom for this lens, fps and resolution."""
    return any(
        row.ratio == mode.ratio
        and row.resolution == mode.resolution
        and mode.fps in row.fps
        and mode.lens in row.zoom_lenses
        for row in ROWS
    )


def zoom_max(mode: VideoMode) -> int:
    """Largest digital zoom percentage for a mode (0 where the lens has no zoom)."""
    return ZOOM_MAX_PERCENT if zoom_supported(mode) else NO_ZOOM


def build_catalog() -> ModeCatalog:
    """Expand ROWS into every valid HERO13 video mode (zoom 0)."""
    modes = [
        VideoMode(row.ratio, row.resolution, fps, lens, NO_ZOOM)
        for row in ROWS
        for fps in row.fps
        for lens in row.lenses
    ]
    return ModeCatalog(modes, DEFAULT_MODE, zoom_max=zoom_max)
