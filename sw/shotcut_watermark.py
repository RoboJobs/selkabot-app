"""Watermark and edit recordings with Shotcut's engine.

This module is used as a script or from the livestream app.

Public API (used by sw/livestream.py and the command line):
    add_watermark(video, output, watermarks=None, settings=None) -> Path
    settings_for_recording(fadein_image, fadeout_image) -> EditSettings
    watermarks_for(image) -> list of (image, corners)

Settings (EditSettings in sw/shotcut_pipeline.py) are read from
sw/livestream_config.json and can be overridden per run.

Keys in livestream_config.json (all optional):
    "slow_motion_percent": 70       percentage of each motion interval to slow down
    "flash_windows": "3-5, 9-10"    camera-flash burst windows; empty disables flashes
    "flash_min_gap": 0.045          minimum gap between flashes, seconds
    "flash_max_gap": 0.18           maximum gap between flashes, seconds
    "speed":        0.3             speed inside a slowdown
    "clip_start":   0               where the clip starts in the recording, seconds
    "clip_length":  ""              clip length in seconds; "" = the rest
    "smoothing":    "native"        "native", "high" (ffmpeg minterpolate), or "shotcut"
    "output_fps":   30               output frame rate
    "output_width": 1920             output width
    "output_height":1080             output height
    "flash_enabled": true            enable camera flash effect
    "fades_enabled": true            enable image fade effects
    "fadein_image", "fadeout_image", "image": file names in the current directory
    "exposure":     0               brightness, stops: -3..3 (negative = darker)
    "soundtrack":   ""              replacement audio; "" = keep the recording audio
    "soundtrack_start": 0           soundtrack offset in seconds

Usage:
    uv run python -m sw.shotcut_watermark VIDEO [OUTPUT] ...
    uv run python -m sw.shotcut_watermark --folder videos/likegym20261108
    uv run python -m sw.shotcut_watermark --gui
"""

from __future__ import annotations

import argparse
import json
import logging
import queue
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from typing import Any

import yaml

from sw.camera.take import TPV, is_role_file
from sw.shotcut_pipeline import (
    DEFAULT_CHUNKS,
    DEFAULT_OUTPUT_FPS,
    DEFAULT_OUTPUT_HEIGHT,
    DEFAULT_OUTPUT_WIDTH,
    SMOOTHING_MODES,
    EditSettings,
    ProgressFn,
    edit_clip,
    watermarks_for,
)

logger = logging.getLogger(__name__)

CONFIG_FILE = Path(__file__).resolve().parent / "livestream_config.json"
DEFAULT_JOBS = 4  # Videos edited at the same time in a batch
ORIGINAL_SUFFIX = "_original.mp4"
WATERMARKED_SUFFIX = "_watermarked.mp4"


def _parse_windows(text: str, label: str) -> tuple[tuple[float, float], ...]:
    windows = []
    for part in text.replace(";", ",").split(","):
        part = part.strip()
        if not part:
            continue
        start_text, sep, end_text = part.partition("-")
        if not sep:
            raise ValueError(
                f"{label} {part!r} must look like START-END, for example 8-12"
            )
        try:
            window = (float(start_text), float(end_text))
        except ValueError:
            raise ValueError(
                f"{label} {part!r} must look like START-END, for example 8-12"
            ) from None
        if not 0 <= window[0] < window[1]:
            raise ValueError(f"{label} {part!r} must have 0 <= START < END")
        windows.append(window)
    return tuple(windows)


def parse_flash_windows(text: str) -> tuple[tuple[float, float], ...]:
    """Parse camera-flash burst windows using ``start-end`` syntax."""
    return _parse_windows(text, "flash window")


def format_flash_windows(windows: tuple[tuple[float, float], ...]) -> str:
    return ", ".join(f"{start:g}-{end:g}" for start, end in windows)


def _optional_float(text: str | float | None, name: str) -> float | None:
    if text is None or (isinstance(text, str) and not text.strip()):
        return None
    try:
        return float(text)
    except (TypeError, ValueError):
        raise ValueError(f"{name} must be a number of seconds, not {text!r}") from None


def _bool_value(value: Any, default: bool = True) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in {"", "default"}:
            return default
        if normalized in {"1", "true", "yes", "on"}:
            return True
        if normalized in {"0", "false", "no", "off"}:
            return False
    raise ValueError(f"expected a boolean, not {value!r}")


def settings_from(values: dict[str, Any]) -> EditSettings:
    """Build EditSettings from textbox or JSON values.

    Raises ValueError with a message naming the bad field.
    """
    speed = _optional_float(values.get("speed", 0.3), "speed")
    clip_start = _optional_float(values.get("clip_start", 0), "clip_start")
    smoothing = str(values.get("smoothing", "native")).strip() or "native"
    if smoothing not in SMOOTHING_MODES:
        raise ValueError(
            f"smoothing must be one of {', '.join(SMOOTHING_MODES)}, not {smoothing!r}"
        )
    chunks_text = _optional_float(values.get("chunks", DEFAULT_CHUNKS), "chunks")
    if chunks_text is None or chunks_text < 1 or chunks_text != int(chunks_text):
        raise ValueError(
            f"chunks must be a whole number of at least 1, not {values.get('chunks')!r}"
        )
    exposure = _optional_float(values.get("exposure", 0), "exposure") or 0.0
    soundtrack = str(values.get("soundtrack") or "").strip()
    soundtrack_start = (
        _optional_float(values.get("soundtrack_start", 0), "soundtrack_start") or 0.0
    )
    output_fps = _optional_float(
        values.get("output_fps", DEFAULT_OUTPUT_FPS), "output_fps"
    )
    output_width = _optional_float(
        values.get("output_width", DEFAULT_OUTPUT_WIDTH), "output_width"
    )
    output_height = _optional_float(
        values.get("output_height", DEFAULT_OUTPUT_HEIGHT), "output_height"
    )
    flash_min_gap = _optional_float(values.get("flash_min_gap", 0.045), "flash_min_gap")
    flash_max_gap = _optional_float(values.get("flash_max_gap", 0.18), "flash_max_gap")
    fadein = str(values.get("fadein_image") or "").strip()
    fadeout = str(values.get("fadeout_image") or "").strip()
    try:
        return EditSettings(
            flash_windows=parse_flash_windows(str(values.get("flash_windows") or "")),
            flash_min_gap=flash_min_gap if flash_min_gap is not None else 0.045,
            flash_max_gap=flash_max_gap if flash_max_gap is not None else 0.18,
            speed=speed if speed is not None else 0.3,
            clip_start=clip_start or 0.0,
            clip_length=_optional_float(values.get("clip_length"), "clip_length"),
            smoothing=smoothing,
            chunks=int(chunks_text),
            fadein_image=Path(fadein) if fadein else None,
            fadeout_image=Path(fadeout) if fadeout else None,
            exposure=exposure,
            soundtrack=Path(soundtrack) if soundtrack else None,
            soundtrack_start=soundtrack_start,
            output_fps=int(output_fps or DEFAULT_OUTPUT_FPS),
            output_width=int(output_width or DEFAULT_OUTPUT_WIDTH),
            output_height=int(output_height or DEFAULT_OUTPUT_HEIGHT),
            flash_enabled=_bool_value(values.get("flash_enabled"), True),
            fades_enabled=_bool_value(values.get("fades_enabled"), True),
        )
    except ValueError as e:
        raise ValueError(str(e)) from None


def load_config(config_file: Path = CONFIG_FILE) -> dict[str, Any]:
    """Return the stored values, or {} if the file is missing or unreadable."""
    try:
        data = json.loads(config_file.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        logger.warning("Ignoring unreadable config file %s", config_file, exc_info=True)
        return {}
    return data if isinstance(data, dict) else {}


def save_config(values: dict[str, Any], config_file: Path = CONFIG_FILE) -> None:
    """Merge values into config, preserving keys owned by other modules."""
    data = load_config(config_file)
    data.update(values)
    try:
        config_file.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    except OSError:
        logger.exception("Could not save the config file %s", config_file)


def motion_timeline(motion: str, motions_dir: Path) -> tuple[tuple[float, ...], float]:
    """The keyframe times of a motion (design seconds) and the factor that turns them
    into seconds of the compiled motion.

    Raises:
        ValueError: the motion has fewer than two keyframes or an invalid duration.
    """
    motion_dir = motions_dir / motion
    design = yaml.safe_load((motion_dir / "design.yaml").read_text(encoding="utf-8"))
    keyframes = design.get("keyframes") if isinstance(design, dict) else None
    if not isinstance(keyframes, list) or len(keyframes) < 2:
        raise ValueError(f"motion {motion!r} must have at least two keyframes")
    times = tuple(float(keyframe["t"]) for keyframe in keyframes)
    design_duration = times[-1]
    compiled_duration = design_duration
    try:
        metadata = json.loads((motion_dir / "motion.json").read_text(encoding="utf-8"))
        compiled_duration = float(metadata.get("duration_s", design_duration))
        design_duration = float(metadata.get("design_duration_s", design_duration))
    except (FileNotFoundError, OSError, ValueError, TypeError, json.JSONDecodeError):
        pass
    if design_duration <= 0 or compiled_duration <= 0:
        raise ValueError(f"motion {motion!r} has an invalid duration")
    return times, compiled_duration / design_duration


def motion_slowdowns(
    motion: str,
    percent: float,
    motions_dir: Path,
    offset_s: float = 0.0,
) -> tuple[tuple[float, float], ...]:
    """Return centered slowdown windows for each compiled motion interval."""
    if not 0 <= percent <= 100:
        raise ValueError("slow_motion_percent must be between 0 and 100")
    times, scale = motion_timeline(motion, motions_dir)
    fraction = percent / 100.0
    margin = (1.0 - fraction) / 2.0
    return tuple(
        (
            offset_s + start * scale + (end - start) * scale * margin,
            offset_s + end * scale - (end - start) * scale * margin,
        )
        for start, end in zip(times, times[1:])
        if end > start and fraction > 0
    )


def settings_for_recording(
    fadein_image: Path | None,
    fadeout_image: Path | None,
    motion: str | None = None,
    motion_offset_s: float = 0.0,
    motions_dir: Path | None = None,
    slow_motion_percent: float | None = None,
    exposure: float | None = None,
) -> EditSettings:
    """Return stored edit settings plus the livestream fade stills.

    slow_motion_percent and exposure, when given, replace the stored values
    (the livestream app passes the values its sliders had when the recording
    started)."""
    try:
        settings = settings_from(load_config())
    except ValueError:
        logger.exception(
            "Ignoring the edit settings in %s; using the defaults", CONFIG_FILE
        )
        settings = EditSettings(slowdowns=())
    if exposure is not None:
        settings = replace(settings, exposure=exposure)
    if motion:
        percent = slow_motion_percent
        if percent is None:
            percent = _optional_float(
                load_config().get("slow_motion_percent", 70), "slow_motion_percent"
            )
        try:
            slowdowns = motion_slowdowns(
                motion,
                percent if percent is not None else 70,
                motions_dir or Path(__file__).resolve().parent / "robot" / "motions",
                motion_offset_s,
            )
        except (OSError, TypeError, ValueError, yaml.YAMLError):
            logger.exception("Ignoring trajectory slowdowns for motion %r", motion)
        else:
            settings = replace(settings, slowdowns=slowdowns)
    return replace(settings, fadein_image=fadein_image, fadeout_image=fadeout_image)


def add_watermark(
    video: Path,
    output: Path,
    watermarks: list[tuple[Path, tuple[str, ...]]] | None = None,
    settings: EditSettings | None = None,
    progress: ProgressFn | None = None,
) -> Path:
    """Write an edited, watermarked copy of `video` to `output`.

    Args:
        video: Input video file.
        output: Output video file. Must differ from `video`.
        watermarks: Pairs of (image, corners). Defaults to the always-used watermark.
        settings: Clip, slowdown, smoothing and fade settings.
            Defaults to EditSettings().
        progress: Called with each progress message (also logged).

    Returns:
        The output path.
    """
    if watermarks is None:
        # Add the optional configured image to the always-used watermark.
        watermarks = watermarks_for(
            str(load_config().get("image") or "").strip() or None
        )
    return edit_clip(video, output, watermarks, settings=settings, progress=progress)


def watermarked_name(original: Path) -> Path:
    """Return the livestream naming convention for an edited video."""
    if not original.name.endswith(ORIGINAL_SUFFIX):
        return original.with_name(original.stem + WATERMARKED_SUFFIX)
    return original.with_name(
        original.name[: -len(ORIGINAL_SUFFIX)] + WATERMARKED_SUFFIX
    )


def batch(
    folder: Path,
    settings: EditSettings,
    watermarks: list | None = None,
    redo: bool = False,
    jobs: int = DEFAULT_JOBS,
    progress: ProgressFn | None = None,
) -> list[Path]:
    """Edit each original recording without an existing output, unless redoing.

    TPV (tripod camera) originals are skipped: they are raw footage for the
    double-camera edit, not customer videos. Jobs are rendered concurrently;
    this is useful for the legacy single-threaded interpolation path.
    """
    todo = []
    for original in sorted(folder.glob(f"*{ORIGINAL_SUFFIX}")):
        if is_role_file(original.name, TPV):
            continue
        output = watermarked_name(original)
        if output.exists() and not redo:
            _emit(progress, f"skipping {original.name}: {output.name} exists")
            continue
        todo.append((original, output))
    if not todo:
        _emit(progress, f"nothing to edit in {folder}")
        return []
    _emit(progress, f"{len(todo)} video(s) to edit, {max(1, jobs)} at a time")

    def edit(pair: tuple[Path, Path]) -> Path:
        original, output = pair
        return add_watermark(original, output, watermarks, settings, progress)

    with ThreadPoolExecutor(max_workers=max(1, jobs)) as pool:
        done = list(pool.map(edit, todo))
    _emit(progress, f"batch finished: {len(done)} video(s) written")
    return done


def _emit(progress: ProgressFn | None, message: str) -> None:
    logger.info(message)
    if progress is not None:
        progress(message)


def _settings_values(
    args: argparse.Namespace, stored: dict[str, Any]
) -> dict[str, Any]:
    """Stored config values, overridden by any flag given on the command line."""
    values = dict(stored)
    for name in (
        "exposure",
        "speed",
        "clip_start",
        "clip_length",
        "smoothing",
        "chunks",
        "fadein_image",
        "fadeout_image",
        "soundtrack",
        "soundtrack_start",
        "flash_windows",
        "flash_enabled",
        "fades_enabled",
        "output_fps",
        "output_width",
        "output_height",
    ):
        value = getattr(args, name, None)
        if value is not None:
            values[name] = value
    return values


def run_gui(stored: dict[str, Any]) -> None:
    """Show a small settings window and run the selected edit."""
    import tkinter as tk
    from tkinter import ttk

    root = tk.Tk()
    root.title("Shotcut watermark")
    frame = ttk.Frame(root, padding=10)
    frame.grid()

    fields = [
        (
            "Camera flashes (start-end, …)",
            "flash_windows",
            format_flash_windows(settings_from(stored).flash_windows),
        ),
        ("Slow-motion speed", "speed", str(stored.get("speed", 0.3))),
        ("Clip start (s)", "clip_start", str(stored.get("clip_start", 0))),
        (
            "Clip length (s, empty = rest)",
            "clip_length",
            ""
            if stored.get("clip_length") in (None, "")
            else str(stored["clip_length"]),
        ),
        ("Fade-in image", "fadein_image", str(stored.get("fadein_image") or "")),
        ("Fade-out image", "fadeout_image", str(stored.get("fadeout_image") or "")),
        ("Soundtrack file", "soundtrack", str(stored.get("soundtrack") or "")),
        (
            "Watermark image (top-left, bottom-right)",
            "image",
            str(stored.get("image") or ""),
        ),
        (
            "Soundtrack start (s)",
            "soundtrack_start",
            str(stored.get("soundtrack_start", 0)),
        ),
        ("Video (single run)", "video", ""),
        ("Folder (batch run)", "folder", str(stored.get("folder") or "")),
        ("Output fps", "output_fps", str(stored.get("output_fps", DEFAULT_OUTPUT_FPS))),
        (
            "Output width",
            "output_width",
            str(stored.get("output_width", DEFAULT_OUTPUT_WIDTH)),
        ),
        (
            "Output height",
            "output_height",
            str(stored.get("output_height", DEFAULT_OUTPUT_HEIGHT)),
        ),
    ]
    entries: dict[str, tk.StringVar] = {}
    for row, (label, key, initial) in enumerate(fields):
        ttk.Label(frame, text=label).grid(row=row, column=0, sticky="w", pady=2)
        var = tk.StringVar(value=initial)
        ttk.Entry(frame, textvariable=var, width=40).grid(
            row=row, column=1, sticky="ew", pady=2
        )
        entries[key] = var
    smoothing = tk.StringVar(value=str(stored.get("smoothing", "native")))
    ttk.Label(frame, text="Smoothing").grid(
        row=len(fields), column=0, sticky="w", pady=2
    )
    ttk.Combobox(
        frame, textvariable=smoothing, values=list(SMOOTHING_MODES), state="readonly"
    ).grid(row=len(fields), column=1, sticky="w", pady=2)
    flash_enabled = tk.BooleanVar(value=_bool_value(stored.get("flash_enabled"), True))
    fades_enabled = tk.BooleanVar(value=_bool_value(stored.get("fades_enabled"), True))
    ttk.Checkbutton(
        frame, text="Enable camera flash effect", variable=flash_enabled
    ).grid(row=len(fields) + 1, column=0, columnspan=2, sticky="w", pady=2)
    ttk.Checkbutton(
        frame, text="Enable image fade effects", variable=fades_enabled
    ).grid(row=len(fields) + 2, column=0, columnspan=2, sticky="w", pady=2)
    chunks = tk.StringVar(value=str(stored.get("chunks", DEFAULT_CHUNKS)))
    ttk.Label(frame, text="Parallel chunks per slowdown").grid(
        row=len(fields) + 3, column=0, sticky="w", pady=2
    )
    ttk.Entry(frame, textvariable=chunks, width=6).grid(
        row=len(fields) + 3, column=1, sticky="w", pady=2
    )
    exposure = tk.DoubleVar(value=float(stored.get("exposure", 0) or 0))
    ttk.Label(frame, text="Exposure (- darker, + brighter)").grid(
        row=len(fields) + 4, column=0, sticky="w", pady=2
    )
    tk.Scale(
        frame,
        variable=exposure,
        from_=-2,
        to=2,
        resolution=0.1,
        orient="horizontal",
        length=240,
        showvalue=True,
    ).grid(row=len(fields) + 4, column=1, sticky="w", pady=2)
    status = tk.StringVar(value="Ready")
    ttk.Label(frame, textvariable=status, wraplength=420).grid(
        row=len(fields) + 6, column=0, columnspan=2, sticky="w"
    )

    def values() -> dict[str, Any]:
        result: dict[str, Any] = {key: var.get() for key, var in entries.items()}
        result["smoothing"] = smoothing.get()
        result["chunks"] = chunks.get()
        result["exposure"] = round(exposure.get(), 2)
        result["flash_enabled"] = flash_enabled.get()
        result["fades_enabled"] = fades_enabled.get()
        return result

    updates: queue.Queue[str] = queue.Queue()
    running = threading.Event()

    def show_updates() -> None:
        latest = None
        while True:
            try:
                latest = updates.get_nowait()
            except queue.Empty:
                break
        if latest is not None:
            status.set(latest)

    def poll() -> None:
        show_updates()
        if running.is_set():
            root.after(200, poll)
        else:
            show_updates()  # The final message is queued before `running` is cleared
            button.state(["!disabled"])

    def run() -> None:
        try:
            vals = values()
            settings = settings_from(vals)
        except ValueError as e:
            status.set(str(e))
            return
        video = Path(vals["video"].strip()) if vals["video"].strip() else None
        watermarks = watermarks_for(vals["image"].strip() or None)
        folder = Path(vals["folder"].strip()) if vals["folder"].strip() else None
        if video is None and folder is None:
            status.set("Give a video or a folder")
            return
        save_config(
            {k: v for k, v in vals.items() if k not in ("video", "folder")}
            | ({"folder": vals["folder"].strip()} if folder else {})
        )
        button.state(["disabled"])
        running.set()
        status.set("Starting…")
        logger.info("Window: starting %s with %s", video or folder, settings)

        def work() -> None:
            try:
                if video:
                    output = watermarked_name(video)
                    add_watermark(
                        video, output, watermarks, settings, progress=updates.put
                    )
                    message = f"Done: wrote {output}"
                else:
                    done = batch(folder, settings, watermarks, progress=updates.put)
                    message = f"Done: wrote {len(done)} video(s) to {folder}"
            except Exception as e:  # pylint: disable=broad-except
                logger.exception("Render failed")
                message = f"Failed: {e}"
            updates.put(message)
            running.clear()

        threading.Thread(target=work, daemon=True).start()
        poll()

    button = ttk.Button(frame, text="Run", command=run)
    button.grid(row=len(fields) + 5, column=0, columnspan=2, sticky="ew", pady=(8, 0))
    root.mainloop()


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Watermark and edit recordings with Shotcut's engine."
    )
    parser.add_argument(
        "video", nargs="?", type=Path, help="A recording to edit (…_original.mp4)"
    )
    parser.add_argument(
        "output", nargs="?", type=Path, help="Output file (default: …_watermarked.mp4)"
    )
    parser.add_argument(
        "--folder", type=Path, help="Edit every …_original.mp4 in this folder"
    )
    parser.add_argument(
        "--redo",
        action="store_true",
        help="With --folder, also redo videos already edited",
    )
    parser.add_argument(
        "--jobs",
        type=int,
        default=DEFAULT_JOBS,
        help=f"With --folder, videos rendered at once (default {DEFAULT_JOBS})",
    )
    parser.add_argument(
        "--gui",
        action="store_true",
        help="Open the window with textboxes for the settings",
    )
    parser.add_argument(
        "--flash-windows",
        dest="flash_windows",
        help='Camera-flash burst windows, e.g. "3-5, 9-10" (empty disables)',
    )
    parser.add_argument(
        "--speed", type=float, help="Speed inside slowdowns (default 0.3)"
    )
    parser.add_argument(
        "--clip-start",
        dest="clip_start",
        type=float,
        help="Clip start in the recording (s)",
    )
    parser.add_argument(
        "--clip-length",
        dest="clip_length",
        type=float,
        help="Clip length (s); default: the rest",
    )
    parser.add_argument(
        "--smoothing",
        choices=SMOOTHING_MODES,
        help="native (fast), high (ffmpeg), or shotcut (MLT)",
    )
    parser.add_argument(
        "--output-fps",
        dest="output_fps",
        type=int,
        help="Output frame rate (default 30)",
    )
    parser.add_argument(
        "--output-width",
        dest="output_width",
        type=int,
        help="Output width (default 1920)",
    )
    parser.add_argument(
        "--output-height",
        dest="output_height",
        type=int,
        help="Output height (default 1080)",
    )
    parser.add_argument(
        "--no-flash",
        dest="flash_enabled",
        action="store_false",
        default=None,
        help="Disable camera flash effect",
    )
    parser.add_argument(
        "--no-fades",
        dest="fades_enabled",
        action="store_false",
        default=None,
        help="Disable image fade effects",
    )
    parser.add_argument(
        "--exposure",
        type=float,
        help="Brightness of the recording in stops, -3 to 3 (negative = darker)",
    )
    parser.add_argument(
        "--chunks",
        type=int,
        help=(
            f"Parallel chunks per slowdown in high smoothing (default {DEFAULT_CHUNKS})"
        ),
    )
    parser.add_argument(
        "--fadein-image",
        dest="fadein_image",
        help="Still for the opening fade (file name)",
    )
    parser.add_argument(
        "--fadeout-image",
        dest="fadeout_image",
        help="Still for the closing fade (file name)",
    )
    parser.add_argument(
        "--soundtrack", help="Audio file that replaces the recording's sound"
    )
    parser.add_argument(
        "--soundtrack-start",
        dest="soundtrack_start",
        type=float,
        help="Where the video starts in the soundtrack (s)",
    )
    parser.add_argument(
        "--image", help="Extra watermark image (file name), in addition to selkabot.png"
    )
    parser.add_argument(
        "--save", action="store_true", help="Store these settings in the config file"
    )
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%H:%M:%S"
    )
    stored = load_config()
    values = _settings_values(args, stored)
    if args.gui:
        run_gui(values)
        return
    try:
        settings = settings_from(values)
    except ValueError as e:
        parser.error(str(e))
    image = args.image if args.image is not None else stored.get("image")
    watermarks = watermarks_for(str(image or "").strip() or None)
    if args.save:
        save_config(values)

    if args.folder:
        done = batch(args.folder, settings, watermarks, args.redo, args.jobs)
        print(f"wrote {len(done)} video(s)")
    elif args.video:
        output = args.output or watermarked_name(args.video)
        add_watermark(args.video, output, watermarks, settings)
        print(f"wrote {output} and {output.with_suffix('.mlt')}")
    else:
        parser.error("give a VIDEO, --folder, or --gui")


if __name__ == "__main__":
    main()
