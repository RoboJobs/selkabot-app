"""Plan the shots of a two-camera customer video (no video is rendered here).

Input: the timing of one take (both clips, the robot motion's start, its keyframes
and slow-motion windows) and the render settings. Output: an ordered list of
shots, each one a range of frames of one camera's clip, plus the cut-aways that
were chosen and the reason when the take must be rendered from the FPV camera
alone.

All cut points are snapped to the output frame grid before any length or spacing
rule is checked, so rounding can never make a shot shorter than its minimum.
Times are in FPV clip seconds unless a name says otherwise; `tpv_offset_s` is how
many seconds the TPV clip starts before the FPV clip.

The rules are described in docs/design/feature/double-camera-render.md (Part 3).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

FPV = "fpv"
TPV = "tpv"
OVERRIDE_KEYS = ("intro_motion_s", "cutaways", "tpv_crop_x")


@dataclass(frozen=True)
class PlanSettings:
    """Settings from livestream_config.json (defaults as in the design)."""

    preroll_keep_s: float = 2.5
    intro_motion_s: float = 0.5
    cutaway_s: float = 1.0
    max_cutaways: int = 2
    max_tpv_share: float = 0.15
    min_shot_s: float = 0.4
    min_cut_spacing_s: float = 3.0
    slow_speed: float = 0.3
    fps: int = 30


@dataclass(frozen=True)
class ClipTiming:
    """What the planner knows about one take, in FPV clip seconds.

    Attributes:
        fpv_duration_s: Length of the FPV clip.
        tpv_duration_s: Length of the TPV clip; None without a TPV clip.
        tpv_offset_s: Seconds the TPV clip starts before the FPV clip; None
            unless the offset passed its checks.
        motion_start_s: When the robot starts moving, in FPV time; None without
            a motion.
        keyframes_s: FPV time of every keyframe of the motion, first to last.
        windows_s: The slow-motion windows, in FPV time.
        slow_motion_percent: The percentage the windows were computed with.
    """

    fpv_duration_s: float
    tpv_duration_s: float | None
    tpv_offset_s: float | None
    motion_start_s: float | None
    keyframes_s: tuple[float, ...]
    windows_s: tuple[tuple[float, float], ...]
    slow_motion_percent: float


@dataclass(frozen=True)
class RenderOverrides:
    """Per-motion overrides from render.yaml. None means "not set".

    `cutaways` holds times in seconds from the robot's motion start; an empty
    tuple means no cut-aways.
    """

    intro_motion_s: float | None = None
    cutaways: tuple[float, ...] | None = None
    tpv_crop_x: float | None = None


@dataclass(frozen=True)
class Shot:
    """A range of one camera's clip, in frames of the output frame rate.

    `in_frame` and `out_frame` count from that clip's own first frame.
    `speed` is the playback speed (1.0 normal, 0.3 in a slowdown).
    """

    camera: str
    in_frame: int
    out_frame: int
    speed: float
    fps: int

    @property
    def output_s(self) -> float:
        return (self.out_frame - self.in_frame) / self.fps / self.speed


@dataclass(frozen=True)
class Plan:
    """The shot list of a take. `reason` is None for a two-camera plan; otherwise
    the take is rendered from the FPV camera alone, for that reason."""

    shots: tuple[Shot, ...] = ()
    cutaways_s: tuple[float, ...] = ()  # FPV-time centres of the chosen cut-aways
    tpv_share: float = 0.0
    reason: str | None = None
    notes: tuple[str, ...] = field(default=())

    @property
    def two_camera(self) -> bool:
        return self.reason is None


def load_render_overrides(path: Path) -> RenderOverrides | None:
    """Read a motion's render.yaml. None if the file does not exist.

    Raises:
        ValueError: unknown keys, or a value out of range. The file is only read
            here; a bad file is reported, never silently ignored.
    """
    if not path.exists():
        return None
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if not isinstance(raw, dict):
        raise ValueError(f"{path.name}: must be a mapping")
    unknown = sorted(set(raw) - set(OVERRIDE_KEYS))
    if unknown:
        raise ValueError(f"{path.name}: unknown keys {', '.join(unknown)}")
    intro = _range(raw, "intro_motion_s", 0.0, 1.0, path)
    crop = _range(raw, "tpv_crop_x", 0.0, 1.0, path)
    cutaways: tuple[float, ...] | None = None
    if "cutaways" in raw:
        value = raw["cutaways"]
        if value is False:
            cutaways = ()
        elif isinstance(value, list) and all(
            isinstance(t, (int, float)) and not isinstance(t, bool) and t >= 0
            for t in value
        ):
            cutaways = tuple(float(t) for t in value)
        else:
            raise ValueError(
                f"{path.name}: cutaways must be a list of times from the motion "
                "start, or false"
            )
    return RenderOverrides(intro, cutaways, crop)


def _range(raw: dict[str, Any], key: str, low: float, high: float, path: Path):
    if key not in raw:
        return None
    value = raw[key]
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{path.name}: {key} must be a number")
    if not low <= value <= high:
        raise ValueError(f"{path.name}: {key} must be between {low} and {high}")
    return float(value)


def _frame(seconds: float, fps: int) -> int:
    return round(seconds * fps)


@dataclass(frozen=True)
class _Candidate:
    key_s: float  # FPV time of the cut-away's centre (a keyframe)
    low_s: float  # the normal-speed stretch around it, FPV time
    high_s: float


def _stretch(
    key_s: float, windows: Sequence[tuple[float, float]], start_s: float, end_s: float
) -> _Candidate | None:
    """The normal-speed stretch containing `key_s`; None if it is inside a slowdown."""
    if any(a < key_s < b for a, b in windows):
        return None
    before = [b for _, b in windows if b <= key_s]
    after = [a for a, _ in windows if a >= key_s]
    low = max(before) if before else start_s
    high = min(after) if after else end_s
    return _Candidate(key_s, low, high)


def _fpv_pieces(
    start: int,
    end: int,
    windows: Sequence[tuple[int, int]],
    settings: PlanSettings,
) -> list[Shot]:
    """FPV shots covering frames [start, end), split at the slowdown windows."""
    shots: list[Shot] = []
    pos = start
    for wa, wb in windows:
        if wb <= pos or wa >= end:
            continue
        if wa > pos:
            shots.append(Shot(FPV, pos, wa, 1.0, settings.fps))
        seg_start, seg_end = max(pos, wa), min(end, wb)
        shots.append(Shot(FPV, seg_start, seg_end, settings.slow_speed, settings.fps))
        pos = seg_end
    if pos < end:
        shots.append(Shot(FPV, pos, end, 1.0, settings.fps))
    return [s for s in shots if s.out_frame > s.in_frame]


def plan_shots(
    timing: ClipTiming,
    settings: PlanSettings = PlanSettings(),
    overrides: RenderOverrides | None = None,
) -> Plan:
    """The shot list for one take, or the reason it must be FPV-only."""
    fps = settings.fps
    notes: list[str] = []

    def fpv_only(reason: str) -> Plan:
        return Plan(reason=reason, notes=tuple(notes))

    if timing.tpv_duration_s is None or timing.tpv_offset_s is None:
        return fpv_only("no TPV clip that can be lined up by timecode")
    if timing.motion_start_s is None:
        return fpv_only("no robot motion, so no opening to plan")

    offset = timing.tpv_offset_s
    motion = timing.motion_start_s
    intro = settings.intro_motion_s
    if overrides is not None and overrides.intro_motion_s is not None:
        intro = overrides.intro_motion_s

    # Opening: the TPV clip from preroll_keep_s before the motion to intro_motion_s
    # after it. Less pre-roll than asked for is allowed; not covering the motion is
    # not.
    tpv_total = _frame(timing.tpv_duration_s, fps)
    open_in = max(0, _frame(motion - settings.preroll_keep_s + offset, fps))
    open_out = min(tpv_total, _frame(motion + intro + offset, fps))
    if open_out <= open_in or open_out < _frame(motion + offset, fps):
        return fpv_only("the TPV clip does not cover the start of the motion")
    if open_in > _frame(motion - settings.preroll_keep_s + offset, fps):
        notes.append("less pre-roll was recorded than preroll_keep_s")
    opening = Shot(TPV, open_in, open_out, 1.0, fps)

    fpv_total = _frame(timing.fpv_duration_s, fps)
    windows_s = tuple(sorted(timing.windows_s))
    windows = tuple((_frame(a, fps), _frame(b, fps)) for a, b in windows_s)
    min_frames = round(settings.min_shot_s * fps)
    spacing_frames = round(settings.min_cut_spacing_s * fps)
    cut_frames = _frame(settings.cutaway_s, fps)

    cuts = _choose_cutaways(
        timing,
        settings,
        overrides,
        windows_s,
        tpv_total,
        fpv_total,
        windows,
        min_frames,
        spacing_frames,
        cut_frames,
        offset,
        motion,
        notes,
    )

    shots: list[Shot] = [opening]
    cursor = 0
    for key_frame, tpv_in, tpv_out in cuts:
        shots.extend(_fpv_pieces(cursor, key_frame, windows, settings))
        shots.append(Shot(TPV, tpv_in, tpv_out, 1.0, fps))
        cursor = key_frame
    shots.extend(_fpv_pieces(cursor, fpv_total, windows, settings))

    tpv_frames = len(cuts) * cut_frames
    fpv_out = sum(s.output_s for s in shots if s.camera == FPV) * fps
    share = tpv_frames / (fpv_out + tpv_frames) if tpv_frames else 0.0
    return Plan(
        shots=tuple(shots),
        cutaways_s=tuple(k / fps for k, _, _ in cuts),
        tpv_share=round(share, 4),
        notes=tuple(notes),
    )


def _choose_cutaways(
    timing: ClipTiming,
    settings: PlanSettings,
    overrides: RenderOverrides | None,
    windows_s: tuple[tuple[float, float], ...],
    tpv_total: int,
    fpv_total: int,
    windows: tuple[tuple[int, int], ...],
    min_frames: int,
    spacing_frames: int,
    cut_frames: int,
    offset: float,
    motion: float,
    notes: list[str],
) -> list[tuple[int, int, int]]:
    """The accepted cut-aways as (centre frame, TPV in frame, TPV out frame)."""
    if overrides is not None and overrides.cutaways == ():
        return []
    if timing.slow_motion_percent >= 100:
        notes.append("100 % slow motion leaves no normal-speed stretch for cut-aways")
        return []
    start_s = motion
    end_s = timing.fpv_duration_s
    if overrides is not None and overrides.cutaways is not None:
        # Manual times are in seconds from the motion start, so they follow the
        # motion, not the clip's timing. Their order is kept.
        keys = [motion + t for t in overrides.cutaways]
        manual = True
    else:
        keys = list(timing.keyframes_s[1:-1])  # interior keyframes only
        manual = False

    candidates: list[_Candidate] = []
    for key in keys:
        cand = _stretch(key, windows_s, start_s, end_s)
        if cand is None:
            notes.append(f"cut-away at {key:.2f} s is inside a slowdown: skipped")
            continue
        candidates.append(cand)
    if not manual:
        # Longest normal-speed stretch first; the earlier keyframe on a tie.
        candidates.sort(key=lambda c: (-(c.high_s - c.low_s), c.key_s))

    fpv_windows_frames = sum(b - a for a, b in windows)
    fpv_out_frames = (
        fpv_total - fpv_windows_frames + fpv_windows_frames / settings.slow_speed
    )

    chosen: list[tuple[int, int, int, float]] = []
    for cand in candidates:
        if len(chosen) >= settings.max_cutaways:
            break
        key_frame = _frame(cand.key_s, fps=settings.fps)
        low_frame = _frame(cand.low_s, settings.fps)
        high_frame = _frame(cand.high_s, settings.fps)
        if key_frame - low_frame < min_frames or high_frame - key_frame < min_frames:
            notes.append(
                f"cut-away at {cand.key_s:.2f} s: a FPV piece would be under "
                f"{settings.min_shot_s} s: skipped"
            )
            continue
        if any(abs(key_frame - c[0]) < spacing_frames for c in chosen):
            notes.append(f"cut-away at {cand.key_s:.2f} s is too close to another")
            continue
        tpv_in = _frame(cand.key_s - settings.cutaway_s / 2 + offset, settings.fps)
        tpv_out = tpv_in + cut_frames
        if tpv_in < 0 or tpv_out > tpv_total:
            notes.append(
                f"cut-away at {cand.key_s:.2f} s: the TPV clip does not cover it"
            )
            continue
        share = (len(chosen) + 1) * cut_frames
        if share / (fpv_out_frames + share) > settings.max_tpv_share:
            # Adding more only raises the share, so the search can stop here.
            notes.append("the TPV share limit is reached")
            break
        chosen.append((key_frame, tpv_in, tpv_out))
    chosen.sort()
    return chosen
