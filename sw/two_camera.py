"""The two-camera customer video: the FPV and TPV clips of one take, combined as the
planner decides (sw/render_plan.py) and rendered with melt (sw/shotcut_shots.py).

render_two_camera raises TwoCameraUnavailable, or any other error, when the take
cannot be combined; the caller then renders the FPV clip alone, as before. Nothing
here changes the FPV-only path.

Command line, to re-render a finished take (e.g. after editing a motion's
render.yaml):
    uv run python -m sw.two_camera <take.json> [--preroll-keep SECONDS] [--output PATH]
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
import time
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from sw.camera.take import SYNC_TIMECODE, Outcome, Take, read_take
from sw.render_plan import (
    FPV,
    TPV,
    ClipTiming,
    PlanSettings,
    load_render_overrides,
    plan_shots,
)
from sw.shotcut_pipeline import (
    MELT,
    EditSettings,
    _duration_seconds,
    _run_melt,
    _video_frames,
    normalize_source,
    output_dimensions,
    probe_video,
    smooth_segment,
)
from sw.shotcut_shots import CameraSource, ShotProject, build_shot_project_xml
from sw.shotcut_watermark import (
    load_config,
    motion_timeline,
    settings_for_recording,
    settings_from,
    watermarked_name,
    watermarks_for,
)

MOTIONS_DIR = Path(__file__).resolve().parent / "robot" / "motions"

logger = logging.getLogger(__name__)


class TwoCameraUnavailable(Exception):
    """The take cannot be made into a two-camera video; `reason` says why."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class TwoCameraSettings:
    """The `two_camera` block of livestream_config.json. Defaults as in the design."""

    enabled: bool = True
    intro_motion_s: float = 0.5
    cutaway_s: float = 1.0
    max_cutaways: int = 2
    max_tpv_share: float = 0.15
    min_shot_s: float = 0.4
    min_cut_spacing_s: float = 3.0
    tpv_exposure: float = 0.0
    tpv_wait_s: float = 300.0  # a 4K TPV clip took about 3 minutes to download


_RANGES: dict[str, tuple[float, float]] = {
    "intro_motion_s": (0.0, 1.0),
    "cutaway_s": (0.1, 5.0),
    "max_cutaways": (0, 10),
    "max_tpv_share": (0.0, 1.0),
    "min_shot_s": (0.0, 5.0),
    "min_cut_spacing_s": (0.0, 60.0),
    "tpv_exposure": (-3.0, 3.0),
    "tpv_wait_s": (0.0, 600.0),
}


def two_camera_settings(raw: Any) -> TwoCameraSettings:
    """Read the `two_camera` block. An invalid value is logged and its default kept."""
    if not isinstance(raw, dict):
        return TwoCameraSettings()
    values: dict[str, Any] = {}
    for key, value in raw.items():
        if key == "enabled":
            if isinstance(value, bool):
                values[key] = value
            else:
                logger.warning("two_camera.enabled must be true or false; ignored")
        elif key in _RANGES:
            low, high = _RANGES[key]
            if (
                isinstance(value, (int, float))
                and not isinstance(value, bool)
                and low <= value <= high
            ):
                values[key] = int(value) if key == "max_cutaways" else float(value)
            else:
                logger.warning("two_camera.%s is out of range; ignored", key)
        else:
            logger.warning("unknown two_camera setting %r; ignored", key)
    return replace(TwoCameraSettings(), **values)


def configured_settings() -> TwoCameraSettings:
    return two_camera_settings(load_config().get("two_camera"))


def wait_for_tpv(manifest: Path, timeout_s: float, poll_s: float = 0.5) -> Take:
    """Re-read the take until its TPV clip is downloaded.

    Raises:
        TwoCameraUnavailable: no TPV clip is coming (none recorded, the recording or
            its download failed), or it did not arrive within `timeout_s`.
    """
    deadline = time.monotonic() + timeout_s
    while True:
        try:
            take = read_take(manifest)
        except (OSError, ValueError):
            take = None  # not written yet, or being rewritten
        if take is not None:
            tpv = take.tpv
            if tpv is None:
                raise TwoCameraUnavailable("the take has no TPV camera")
            if tpv.outcome is not Outcome.RECORDED:
                raise TwoCameraUnavailable(f"the TPV camera {tpv.outcome.value}")
            if tpv.download_error:
                raise TwoCameraUnavailable(
                    f"the TPV download failed: {tpv.download_error}"
                )
            if tpv.complete:
                return take
        if time.monotonic() >= deadline:
            raise TwoCameraUnavailable(
                f"the TPV clip did not arrive within {timeout_s:.0f} s"
            )
        time.sleep(poll_s)


def _timing(
    take: Take,
    settings: EditSettings,
    fpv_file: Path,
    tpv_file: Path,
    slow_motion_percent: float,
) -> ClipTiming:
    """The planner's view of the take, in FPV clip seconds."""
    offset = take.tpv_offset_s() if take.sync_method == SYNC_TIMECODE else None
    keyframes: tuple[float, ...] = ()
    if take.motion is not None and take.motion_offset_s is not None:
        times, scale = motion_timeline(take.motion, MOTIONS_DIR)
        keyframes = tuple(take.motion_offset_s + t * scale for t in times)
    return ClipTiming(
        fpv_duration_s=_duration_seconds(fpv_file),
        tpv_duration_s=_duration_seconds(tpv_file),
        tpv_offset_s=offset,
        motion_start_s=take.motion_offset_s,
        keyframes_s=keyframes,
        windows_s=tuple(settings.slowdowns),
        slow_motion_percent=slow_motion_percent,
    )


def render_two_camera(
    manifest: Path,
    output: Path,
    settings: EditSettings,
    two: TwoCameraSettings | None = None,
    watermarks: list[tuple[Path, tuple[str, ...]]] | None = None,
    motions_dir: Path = MOTIONS_DIR,
    preroll_keep_s: float | None = None,
    progress: Any = None,
    fpv_clip: Path | None = None,
) -> Path:
    """Render the two-camera video of the take in `manifest` to `output`.

    Raises:
        TwoCameraUnavailable: the take cannot be combined (see the reason).
        Any other exception: a failure of the render itself; callers fall back the
        same way.
    """
    two = two or configured_settings()
    if not two.enabled:
        raise TwoCameraUnavailable("two-camera videos are turned off")
    take = wait_for_tpv(manifest, two.tpv_wait_s)
    # The sync is derived from the manifest's source data (timecodes, clocks,
    # shutter times); recompute it so an older manifest gets the current rules.
    take.apply_timecode_sync()
    if take.sync_method != SYNC_TIMECODE:
        raise TwoCameraUnavailable("the clips could not be lined up by timecode")
    if len(take.fpv.files) != 1 or len(take.tpv.files) != 1:
        raise TwoCameraUnavailable("multi-part takes are not combined yet")
    fpv_file = take.fpv.files[0].local_file
    tpv_file = take.tpv.files[0].local_file
    if fpv_file is None or tpv_file is None:
        raise TwoCameraUnavailable("a clip is missing its local file")
    if fpv_clip is not None and fpv_clip.resolve() != fpv_file.resolve():
        raise TwoCameraUnavailable("this clip is not the take's FPV clip")

    percent = float(load_config().get("slow_motion_percent", 70))
    timing = _timing(take, settings, fpv_file, tpv_file, percent)
    overrides = None
    if take.motion is not None:
        overrides = load_render_overrides(motions_dir / take.motion / "render.yaml")
    plan_settings = PlanSettings(
        preroll_keep_s=take.preroll_keep_s
        if preroll_keep_s is None
        else preroll_keep_s,
        intro_motion_s=two.intro_motion_s,
        cutaway_s=two.cutaway_s,
        max_cutaways=two.max_cutaways,
        max_tpv_share=two.max_tpv_share,
        min_shot_s=two.min_shot_s,
        min_cut_spacing_s=two.min_cut_spacing_s,
        slow_speed=settings.speed,
        fps=settings.output_fps,
    )
    plan = plan_shots(timing, plan_settings, overrides)
    if not plan.two_camera:
        raise TwoCameraUnavailable(plan.reason or "no plan")
    logger.info(
        "Two-camera plan for %s: %d shots, %d cut-away(s), TPV share %.1f %%; %s",
        take.stamp,
        len(plan.shots),
        len(plan.cutaways_s),
        100 * plan.tpv_share,
        "; ".join(plan.notes) or "no notes",
    )

    fps = settings.output_fps
    fpv_probe = probe_video(fpv_file)
    out_w, out_h = output_dimensions(
        fpv_probe, settings.output_width, settings.output_height
    )
    portrait = out_h > out_w
    crop = None
    if portrait:
        crop = (
            overrides.tpv_crop_x
            if overrides and overrides.tpv_crop_x is not None
            else 0.5
        )
    fpv_out, fpv_out_probe = normalize_source(fpv_file, fpv_probe, fps, out_w, out_h)
    tpv_probe = probe_video(tpv_file)
    tpv_out, tpv_out_probe = normalize_source(
        tpv_file, tpv_probe, fps, out_w, out_h, crop_x=crop
    )

    # Slowdown shots are retimed from the original FPV file, as the FPV path does.
    smoothed: dict[int, Path] = {}
    source_fps = fpv_probe.fps_num / fpv_probe.fps_den
    if settings.smoothing in ("native", "high"):
        for index, shot in enumerate(plan.shots):
            if shot.camera == FPV and shot.speed < 1.0:
                smoothed[index] = smooth_segment(
                    fpv_file,
                    fpv_probe,
                    round(shot.in_frame / fps * source_fps),
                    round(shot.out_frame / fps * source_fps),
                    shot.speed,
                    chunks=settings.chunks,
                    mode=settings.smoothing,
                    output_fps=fps,
                    output_width=out_w,
                    output_height=out_h,
                )

    for index, path in smoothed.items():
        planned = round(
            (plan.shots[index].out_frame - plan.shots[index].in_frame)
            / plan.shots[index].speed
        )
        actual = _video_frames(path)
        if abs(actual - planned) > max(2, 0.05 * planned):
            # The shot is placed by its source frames, so the picture stays aligned;
            # only the total length differs from the plan.
            logger.warning(
                "Slowdown shot %d is %d frames, planned %d: the source frame rate "
                "may not allow %gx",
                index,
                actual,
                planned,
                plan.shots[index].speed,
            )

    music = None
    if settings.soundtrack is not None:
        track = settings.soundtrack.resolve()
        music = (
            track,
            round(settings.soundtrack_start * fps),
            round(_duration_seconds(track) * fps),
        )
    project = ShotProject(
        fps=fps,
        width=out_w,
        height=out_h,
        output_probe=fpv_out_probe,
        watermarks=[
            (img.resolve(), c) for img, c in (watermarks or watermarks_for(None))
        ],
        fadein_image=settings.fadein_image.resolve() if settings.fadein_image else None,
        fadeout_image=settings.fadeout_image.resolve()
        if settings.fadeout_image
        else None,
        music=music,
        flash_windows_s=tuple(settings.flash_windows) if settings.flash_enabled else (),
        flash_enabled=settings.flash_enabled,
        smoothed=smoothed,
    )
    sources = {
        FPV: CameraSource(fpv_out, fpv_out_probe.total_frames, settings.exposure),
        TPV: CameraSource(tpv_out, tpv_out_probe.total_frames, two.tpv_exposure),
    }
    xml, total = build_shot_project_xml(plan.shots, sources, project)

    output = output.resolve()
    project_path = output.with_suffix(".mlt")
    project_path.write_text(xml, encoding="utf-8")
    temp = output.with_name(output.stem + ".rendering.mp4")
    cmd = [
        MELT,
        str(project_path),
        "-consumer",
        f"avformat:{temp}",
        "vcodec=libx264",
        "crf=18",
        "preset=medium",
        "acodec=aac",
        "ab=192k",
        "pix_fmt=yuv420p",
        "movflags=+faststart",
    ]
    try:
        _run_melt(cmd, progress=progress)
        os.replace(temp, output)
    except BaseException:
        temp.unlink(missing_ok=True)
        raise
    logger.info("Two-camera video %s: %d frames", output.name, total)
    return output


def main(argv: list[str] | None = None) -> int:
    """Re-render a finished take as a two-camera video next to its FPV clip."""
    parser = argparse.ArgumentParser(
        description="Re-render a take as a two-camera video"
    )
    parser.add_argument("manifest", type=Path, help="<stamp>_take.json")
    parser.add_argument("--preroll-keep", type=float, default=None, metavar="SECONDS")
    parser.add_argument("--output", type=Path, default=None)
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO)
    take = read_take(args.manifest)
    fpv_file = take.fpv.files[0].local_file
    if fpv_file is None:
        print("the FPV clip has no local file", file=sys.stderr)
        return 1
    output = args.output or fpv_file.with_name(watermarked_name(fpv_file).name)
    base = settings_from(load_config())
    settings = settings_for_recording(
        base.fadein_image,
        base.fadeout_image,
        take.motion,
        take.motion_offset_s or 0.0,
        motions_dir=MOTIONS_DIR,
    )
    render_two_camera(
        args.manifest,
        output,
        settings,
        preroll_keep_s=args.preroll_keep,
        progress=lambda m: print(m, flush=True),
    )
    print(f"wrote {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
