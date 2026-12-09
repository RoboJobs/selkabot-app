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

from dataclasses import dataclass
from types import ModuleType

from sw.camera import hero10_table, hero13_table
from sw.camera.modes import ModeCatalog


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
    """

    name: str
    display_name: str
    table: ModuleType
    pause_preview_while_recording: bool = True
    info_names: tuple[str, ...] = ()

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
    ),
    "hero13": CameraModel(
        name="hero13",
        display_name="HERO13 Black",
        table=hero13_table,
        # Not tested yet: pause until a hardware check shows the preview
        # survives a recording.
        pause_preview_while_recording=True,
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
