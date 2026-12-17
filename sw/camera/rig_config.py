"""The `fpv_camera` / `tpv_camera` blocks of livestream_config.json.

Pure: takes the parsed config and the command-line overrides, returns what the
app needs. A missing, disabled or invalid `tpv_camera` block never raises: it
is logged and the app runs FPV-only (docs/design/feature/
double-camera-recording.md, "Hard requirement").
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from sw.camera.gopro_camera import CameraSpec, same_camera
from sw.camera.mode_persistence import mode_from_dict
from sw.camera.models import (
    ANTI_FLICKER_OPTIONS,
    BEEP_LEVELS,
    DEFAULT_FPV_MODEL,
    CameraModel,
    model_by_name,
)
from sw.camera.modes import VideoMode
from sw.camera.take import DEFAULT_PREROLL_KEEP_S, PREROLL_KEEP_RANGE_S, TPV
from sw.camera.tpv_worker import Deadlines

logger = logging.getLogger(__name__)

DEFAULT_FPV_PORT = 8554
DEFAULT_TPV_PORT = 8556
DEFAULT_TPV_MODEL = "hero13"
DEFAULT_PREROLL_MAX_S = 120.0
PREROLL_MAX_RANGE_S = (5.0, 1800.0)
DEADLINE_RANGE_S = (0.5, 600.0)
# The FPV camera's beeps warn the people near the robot that a shot starts and
# ends; the TPV camera on its tripod stays silent.
DEFAULT_FPV_BEEPS = "high"
DEFAULT_TPV_BEEPS = "off"
# Both cameras film under the venue's lights; Korea's mains run at 60 Hz.
DEFAULT_ANTI_FLICKER = "60Hz"


@dataclass(frozen=True)
class TpvConfig:
    spec: CameraSpec
    video_mode: VideoMode
    preroll_max_s: float = DEFAULT_PREROLL_MAX_S
    deadlines: Deadlines = Deadlines()


@dataclass(frozen=True)
class RigConfig:
    fpv_model: CameraModel
    fpv_serial: str | None
    fpv_port: int
    tpv: TpvConfig | None
    # Pre-roll kept in the rendered video; stored in every take's manifest.
    preroll_keep_s: float = DEFAULT_PREROLL_KEEP_S
    fpv_beeps: str | None = DEFAULT_FPV_BEEPS
    fpv_anti_flicker: str | None = DEFAULT_ANTI_FLICKER


@dataclass(frozen=True)
class Overrides:
    """Command-line values; None means "use the config file"."""

    fpv_serial: str | None = None
    fpv_model: str | None = None
    fpv_port: int | None = None
    tpv_serial: str | None = None
    tpv_model: str | None = None
    no_tpv: bool = False
    preroll_keep_s: float | None = None


def _block(data: dict, key: str) -> dict:
    value = data.get(key)
    if value is None:
        return {}
    if not isinstance(value, dict):
        logger.warning("Ignoring invalid %r in the config file", key)
        return {}
    return value


def _number(block: dict, key: str, default: float, lo: float, hi: float, where: str):
    value = block.get(key, default)
    if isinstance(value, bool):
        value = None
    try:
        number = float(value)
    except (TypeError, ValueError):
        logger.warning("Ignoring invalid %s.%s; using %r", where, key, default)
        return default
    if not lo <= number <= hi:
        logger.warning(
            "%s.%s %r is outside %g..%g; clamping", where, key, number, lo, hi
        )
    return min(max(number, lo), hi)


def _port(block: dict, default: int, where: str) -> int:
    value = block.get("port", default)
    if isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= 65535:
        return value
    logger.warning("Ignoring invalid %s.port; using %d", where, default)
    return default


def _serial(value: Any, where: str) -> str | None:
    if value is None:
        return None
    if isinstance(value, int) and not isinstance(value, bool):
        value = str(value)
    if isinstance(value, str) and len(value.strip()) >= 3:
        return value.strip()
    logger.warning("Ignoring invalid %s.serial (needs at least 3 digits)", where)
    return None


def _model(name: Any, default: str, where: str) -> CameraModel | None:
    if name is None:
        return model_by_name(default)
    try:
        return model_by_name(str(name))
    except ValueError as e:
        logger.warning("Invalid %s.model: %s", where, e)
        return None


def _bool(block: dict, key: str, default: bool | None, where: str) -> bool | None:
    value = block.get(key, default)
    if value is None or isinstance(value, bool):
        return value
    logger.warning("Ignoring invalid %s.%s; using %r", where, key, default)
    return default


def _anti_flicker(block: dict, where: str) -> str | None:
    """The block's anti-flicker frequency; null keeps the camera's own setting."""
    value = block.get("anti_flicker", DEFAULT_ANTI_FLICKER)
    if value is None or value in ANTI_FLICKER_OPTIONS:
        return value
    logger.warning(
        "Ignoring invalid %s.anti_flicker %r (one of %s or null); using %s",
        where,
        value,
        ", ".join(ANTI_FLICKER_OPTIONS),
        DEFAULT_ANTI_FLICKER,
    )
    return DEFAULT_ANTI_FLICKER


def _beeps(block: dict, default: str, where: str) -> str | None:
    """The block's beep level; null keeps the camera's own setting."""
    value = block.get("beeps", default)
    if value is None or value in BEEP_LEVELS:
        return value
    logger.warning(
        "Ignoring invalid %s.beeps %r (one of %s or null); using %s",
        where,
        value,
        ", ".join(BEEP_LEVELS),
        default,
    )
    return default


def load_rig_config(data: dict, overrides: Overrides = Overrides()) -> RigConfig:
    """Resolve both roles from the config file and the command line."""
    fpv_block = _block(data, "fpv_camera")
    tpv_block = _block(data, "tpv_camera")

    fpv_model = _model(
        overrides.fpv_model or fpv_block.get("model"), DEFAULT_FPV_MODEL, "fpv_camera"
    ) or model_by_name(DEFAULT_FPV_MODEL)
    fpv_serial = _serial(overrides.fpv_serial or fpv_block.get("serial"), "fpv_camera")
    fpv_port = overrides.fpv_port or _port(fpv_block, DEFAULT_FPV_PORT, "fpv_camera")
    fixed = fpv_model.fixed_preview_port
    if fixed is not None and fpv_port != fixed:
        logger.warning(
            "The %s always streams its preview to port %d; using it for the FPV "
            "camera instead of %d",
            fpv_model.display_name,
            fixed,
            fpv_port,
        )
        fpv_port = fixed

    preroll_keep_s = _number(
        tpv_block, "preroll_keep_s", DEFAULT_PREROLL_KEEP_S, *PREROLL_KEEP_RANGE_S,
        where="tpv_camera",
    )  # fmt: skip
    if overrides.preroll_keep_s is not None:
        lo, hi = PREROLL_KEEP_RANGE_S
        preroll_keep_s = min(max(overrides.preroll_keep_s, lo), hi)

    tpv = None
    if not overrides.no_tpv:
        tpv = _load_tpv(tpv_block, overrides, fpv_serial, fpv_port)
        if tpv is not None and tpv.spec.port == fpv_port:
            # The TPV model insists on the FPV port (e.g. a HERO10 as TPV): move
            # the FPV preview to the TPV camera's configured port instead.
            if fpv_model.fixed_preview_port is not None:
                logger.warning(
                    "TPV camera disabled: both cameras stream their preview to "
                    "port %d and cannot share it",
                    fpv_port,
                )
                tpv = None
            else:
                fpv_port = _port(tpv_block, DEFAULT_TPV_PORT, "tpv_camera")
                if fpv_port == tpv.spec.port:
                    fpv_port = DEFAULT_TPV_PORT
                logger.info(
                    "The %s (TPV) always streams to port %d; the FPV preview "
                    "uses port %d",
                    tpv.spec.model.display_name,
                    tpv.spec.port,
                    fpv_port,
                )
    elif tpv_block:
        logger.info("TPV camera disabled on the command line (--no-tpv)")
    fpv_beeps = _beeps(fpv_block, DEFAULT_FPV_BEEPS, "fpv_camera")
    return RigConfig(
        fpv_model,
        fpv_serial,
        fpv_port,
        tpv,
        preroll_keep_s,
        fpv_beeps,
        _anti_flicker(fpv_block, "fpv_camera"),
    )


def _load_tpv(
    block: dict, overrides: Overrides, fpv_serial: str | None, fpv_port: int
) -> TpvConfig | None:
    where = "tpv_camera"
    if not block and overrides.tpv_serial is None:
        return None
    if not overrides.tpv_serial and block.get("enabled", True) is not True:
        logger.info("TPV camera disabled (%s.enabled is not true)", where)
        return None
    model = _model(overrides.tpv_model or block.get("model"), DEFAULT_TPV_MODEL, where)
    if model is None:
        logger.warning("TPV camera disabled: invalid model")
        return None
    serial = _serial(overrides.tpv_serial or block.get("serial"), where)
    if serial is None:
        logger.warning(
            "TPV camera disabled: set %s.serial (at least its last 3 digits) or "
            "--tpv-serial",
            where,
        )
        return None
    if fpv_serial is not None and same_camera(serial, fpv_serial):
        logger.warning(
            "TPV camera disabled: its serial %s addresses the FPV camera", serial
        )
        return None
    port = _port(block, DEFAULT_TPV_PORT, where)
    if model.fixed_preview_port is not None:
        port = model.fixed_preview_port  # the caller resolves a clash with FPV
    elif port == fpv_port:
        logger.warning(
            "TPV camera disabled: %s.port %d is the FPV preview port", where, port
        )
        return None

    catalog = model.build_catalog()
    video_mode = catalog.default
    if "video_mode" in block:
        mode = mode_from_dict(block["video_mode"], catalog)
        if mode is None:
            logger.warning(
                "Ignoring %s.video_mode %r (not a %s mode); using %s",
                where,
                block["video_mode"],
                model.display_name,
                catalog.default.label,
            )
        else:
            video_mode = mode

    label = block.get("label", "TPV camera")
    if not isinstance(label, str) or not label.strip():
        label = "TPV camera"
    preview = _bool(block, "preview", True, where)
    pause = _bool(block, "pause_preview_while_recording", None, where)
    deadlines_block = _block(block, "deadlines_s")
    default = Deadlines()
    deadlines = Deadlines(
        **{
            name: _number(
                deadlines_block,
                name,
                getattr(default, name),
                *DEADLINE_RANGE_S,
                where=f"{where}.deadlines_s",
            )  # fmt: skip
            for name in ("connect", "start", "stop", "preview")
        }
    )
    spec = CameraSpec(
        role=TPV,
        model=model,
        label=label.strip(),
        serial=serial,
        port=port,
        preview=bool(preview),
        pause_preview_while_recording=pause,
        beeps=_beeps(block, DEFAULT_TPV_BEEPS, where),
        anti_flicker=_anti_flicker(block, where),
    )
    return TpvConfig(
        spec=spec,
        video_mode=video_mode,
        preroll_max_s=_number(
            block,
            "preroll_max_s",
            DEFAULT_PREROLL_MAX_S,
            *PREROLL_MAX_RANGE_S,
            where=where,
        ),  # fmt: skip
        deadlines=deadlines,
    )
