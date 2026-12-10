"""Read the clock timecode a GoPro writes into each clip, and compare two clips.

Every GoPro clip carries the camera's clock time at its first frame as a
timecode such as "02:45:33:025" (HH:MM:SS, then the frame number). A timecode is
a frame count since midnight written in HH:MM:SS:FF form at the *nominal* rate
(120, 60, 30), but NTSC cameras record at the exact rate (120000/1001, ...), so:

- Non-drop-frame labels (":" before the frame) count real frames. The label
  runs 0.1 % slow: about 39 s behind the clock at 11:00. The true time is the
  frame count divided by the exact rate.
- Drop-frame labels (";") skip frame numbers to stay on the clock; the true time
  is the frame count, after removing the skipped numbers, divided by the exact
  rate.

Reading a non-drop label at the nominal rate made two cameras with different
label types (the HERO10 at 119.88 fps non-drop, the HERO13 at 29.97 fps drop-
frame) disagree by 30-40 s (hardware takes of 2026-12-10).

Only the start time is compared between cameras, so the frame count never drifts
over a clip.
"""

from __future__ import annotations

import json
import re
import subprocess
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from typing import Any

DAY_S = 86400.0
_TIMECODE = re.compile(r"^(\d{1,2}):(\d{2}):(\d{2})[:;](\d{1,3})$")


class ClipTimeError(Exception):
    """A clip has no usable timecode or frame rate."""


@dataclass(frozen=True)
class ClipTime:
    """When a clip started, by its camera's clock.

    Attributes:
        timecode: The label as written, e.g. "02:45:33:25".
        fps: The exact frame rate, e.g. Fraction(120000, 1001).
        start_s: Seconds since local midnight of the first frame.
    """

    timecode: str
    fps: Fraction
    start_s: float

    def to_dict(self) -> dict[str, object]:
        return {
            "value": self.timecode,
            "fps": f"{self.fps.numerator}/{self.fps.denominator}",
            "start_s": round(self.start_s, 6),
        }

    @classmethod
    def from_dict(cls, raw: Any) -> ClipTime | None:
        """None for a missing or malformed entry."""
        if not isinstance(raw, dict):
            return None
        try:
            label = str(raw["value"])
            fps = parse_fps(str(raw["fps"]))
            # start_s is derived: recomputed from the label, so manifests written
            # before the exact-rate fix read correctly.
            return cls(timecode=label, fps=fps, start_s=parse_timecode(label, fps))
        except (KeyError, TypeError, ValueError, ClipTimeError):
            return None


@dataclass(frozen=True)
class ClockSync:
    """How a camera's clock was set in this session.

    Attributes:
        set_at: Host time the accepted command was sent, ISO 8601 with ms.
        rtt_ms: How long the camera took to answer that command.
        lead_ms: How long after the whole second the command was sent. The clock
            is set to that second, so this much of its error is in the setting
            itself. None when not recorded.
        attempts: Commands sent (1 unless an answer was slow).
        ok: The answer came within CLOCK_MAX_RTT_S, so the clock is trusted.
    """

    set_at: str
    rtt_ms: float
    attempts: int
    ok: bool
    lead_ms: float | None = None

    @classmethod
    def from_dict(cls, raw: Any) -> ClockSync | None:
        """None for a missing or malformed entry (a manifest never fails to load on
        an optional field)."""
        if not isinstance(raw, dict):
            return None
        try:
            return cls(
                set_at=str(raw["set_at"]),
                rtt_ms=float(raw["rtt_ms"]),
                attempts=int(raw["attempts"]),
                ok=bool(raw["ok"]),
                lead_ms=None if raw.get("lead_ms") is None else float(raw["lead_ms"]),
            )
        except (KeyError, TypeError, ValueError):
            return None

    def to_dict(self) -> dict[str, Any]:
        return {
            "set_at": self.set_at,
            "rtt_ms": self.rtt_ms,
            "lead_ms": self.lead_ms,
            "attempts": self.attempts,
            "ok": self.ok,
        }


def parse_fps(text: str) -> Fraction:
    """Parse an ffprobe rate such as "120000/1001" or "30"."""
    try:
        fps = Fraction(text)
    except (ValueError, ZeroDivisionError) as e:
        raise ClipTimeError(f"bad frame rate {text!r}") from e
    if fps <= 0:
        raise ClipTimeError(f"bad frame rate {text!r}")
    return fps


def parse_timecode(label: str, fps: Fraction) -> float:
    """Seconds since midnight of a timecode label, at the clip's exact rate.

    Raises:
        ClipTimeError: the label is malformed, or its frame number is not below
            the nominal frame rate.
    """
    match = _TIMECODE.match(label.strip())
    if match is None:
        raise ClipTimeError(f"bad timecode {label!r}")
    hours, minutes, seconds, frames = (int(g) for g in match.groups())
    drop_frame = ";" in label
    nominal = round(fps)
    if hours > 23 or minutes > 59 or seconds > 59 or frames >= nominal:
        raise ClipTimeError(f"timecode {label!r} is out of range")
    count = ((hours * 60 + minutes) * 60 + seconds) * nominal + frames
    if drop_frame:
        # Two frame numbers per 30 nominal frames per second are skipped each
        # minute, except every tenth minute (SMPTE drop-frame).
        total_minutes = hours * 60 + minutes
        count -= round(nominal / 30) * 2 * (total_minutes - total_minutes // 10)
    return float(count / fps)


def read_clip_time(path: Path) -> ClipTime:
    """The start time of a clip, from its video stream's timecode tag.

    Raises:
        ClipTimeError: ffprobe fails, or the clip has no timecode or frame rate.
    """
    try:
        out = subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-select_streams",
                "v:0",
                "-show_entries",
                "stream=r_frame_rate:stream_tags=timecode",
                "-of",
                "json",
                str(path),
            ],
            capture_output=True,
            text=True,
            check=True,
            timeout=30,
        ).stdout
    except (OSError, subprocess.SubprocessError) as e:
        raise ClipTimeError(f"ffprobe failed on {path.name}: {e}") from e
    return clip_time_from_probe(json.loads(out), path.name)


def clip_time_from_probe(probe: dict, name: str = "clip") -> ClipTime:
    """Build a ClipTime from ffprobe's JSON output for the video stream."""
    streams = probe.get("streams") or []
    if not streams:
        raise ClipTimeError(f"{name} has no video stream")
    stream = streams[0]
    tags = stream.get("tags") or {}
    label = tags.get("timecode")
    if not label:
        raise ClipTimeError(f"{name} has no timecode")
    fps = parse_fps(stream.get("r_frame_rate", ""))
    return ClipTime(label, fps, parse_timecode(label, fps))


def timecode_offset_s(tpv: ClipTime, fpv: ClipTime) -> float:
    """Seconds the TPV clip starts before the FPV clip (positive: TPV first).

    The difference is wrapped to half a day, so a clock that passes midnight
    between the two cameras' starts is still read correctly.
    """
    diff = (fpv.start_s - tpv.start_s) % DAY_S
    if diff > DAY_S / 2:
        diff -= DAY_S
    return diff
