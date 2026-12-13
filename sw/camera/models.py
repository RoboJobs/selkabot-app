"""Registry of the camera models the livestream rig supports.

A model profile bundles everything that depends on the camera model: its mode
table (SDK enum maps and catalog) and the default for pausing the preview while
recording. Any model can fill any role (FPV or TPV); the role's config block
names the model. This is the only place that knows which models exist: adding a
model means one table module plus one entry in MODELS.

A table module provides RESOLUTION_ENUM, FPS_ENUM, LENS_ENUM, zoom_supported()
and build_catalog(), like sw/camera/hero10_table.py.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from types import ModuleType

from sw.camera import hero10_table, hero13_table
from sw.camera.modes import ModeCatalog

BEEP_LEVELS = ("off", "low", "medium", "high")

# Anti-flicker: Open GoPro setting 134, the mains frequency of the lights the
# camera films under. It keeps the auto exposure in step with the lights'
# pulsing (twice the mains frequency), so lit ceilings do not flicker or band.
# The HERO10 and HERO13 use the same setting and values.
ANTI_FLICKER_SETTING = 134
ANTI_FLICKER_OPTIONS = {"60Hz": 2, "50Hz": 3}


@dataclass(frozen=True)
class BeepSetting:
    """How a model sets the volume of its beeps (shutter start/stop, etc.).

    Attributes:
        setting_id: Camera setting ID.
        options: (level, option value) pairs, quietest first; levels are from
            BEEP_LEVELS. A model without "off" cannot mute its beeps.
    """

    setting_id: int
    options: tuple[tuple[str, int], ...]

    def option_for(self, level: str) -> tuple[str, int]:
        """The (level, option) pair to send for `level`: the level itself if the
        model has it, otherwise its quietest level (asking for "off" on a model
        that cannot mute) or its loudest one."""
        levels = dict(self.options)
        if level in levels:
            return level, levels[level]
        if BEEP_LEVELS.index(level) < BEEP_LEVELS.index(self.options[0][0]):
            return self.options[0]
        return self.options[-1]


@dataclass(frozen=True)
class CameraModel:
    """One supported camera model.

    Attributes:
        name: Config value, e.g. "hero10".
        display_name: Shown in the UI and the logs, e.g. "HERO10 Black".
        table: Mode table module (enum maps, zoom rules, catalog).
        pause_preview_while_recording: Default for this model. True unless the
            model is known to keep its USB preview through a recording.
        info_names: Model names the camera may report through get_camera_info,
            used to check that the configured model is the connected one.
        fixed_preview_port: The UDP port the camera always streams its preview
            to, ignoring the port it is asked for; None if it honours it.
        beeps: How to set the beep volume; None if the model has no such setting.
    """

    name: str
    display_name: str
    table: ModuleType
    pause_preview_while_recording: bool = True
    info_names: tuple[str, ...] = ()
    fixed_preview_port: int | None = None
    beeps: BeepSetting | None = field(default=None)

    def build_catalog(self) -> ModeCatalog:
        return self.table.build_catalog()

    def matches_reported(self, reported: str) -> bool:
        """True if a model name reported by the camera is this model."""
        wanted = {n.casefold() for n in (self.display_name, *self.info_names)}
        return reported.strip().casefold() in wanted


MODELS: dict[str, CameraModel] = {
    "hero10": CameraModel(
        name="hero10",
        display_name="HERO10 Black",
        table=hero10_table,
        # Firmware H21.01.01.62.00 loses the USB preview if a recording starts
        # while it runs (see sw/livestream.py).
        pause_preview_while_recording=True,
        # It streams the preview to 8554 whatever port it is asked for
        # (hardware check, 2026-12-09).
        fixed_preview_port=8554,
        # Legacy "Beeps" setting 87; the camera accepts 0, 40, 70 and 100
        # (hardware check, 2026-12-10).
        beeps=BeepSetting(87, (("off", 0), ("low", 40), ("medium", 70), ("high", 100))),
    ),
    "hero13": CameraModel(
        name="hero13",
        display_name="HERO13 Black",
        table=hero13_table,
        # Its preview stops while it records (hardware check, 2026-12-09); it
        # comes back afterwards on its own, so pausing loses nothing.
        pause_preview_while_recording=True,
        # Open GoPro "Beep Volume" setting 216; the camera refuses 0, so it
        # cannot be muted over USB (hardware check, 2026-12-10).
        beeps=BeepSetting(216, (("low", 70), ("medium", 85), ("high", 100))),
    ),
}

DEFAULT_FPV_MODEL = "hero10"


def model_by_name(name: str) -> CameraModel:
    """The registered model called `name`.

    Raises:
        ValueError: unknown model; the message lists the known ones.
    """
    try:
        return MODELS[name]
    except KeyError:
        known = ", ".join(sorted(MODELS))
        raise ValueError(f"unknown camera model {name!r} (known: {known})") from None
