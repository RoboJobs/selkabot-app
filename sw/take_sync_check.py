"""Compare the TPV offset of finished takes three ways: from the shutter times,
from the cameras' clock timecodes, and from the clips' sound.

The sound comparison needs no clap: any sound both cameras hear (robot motors,
voices, room noise) lines the clips up. It is only a check; the video never
depends on it.

Usage:
    uv run python -m sw.take_sync_check <folder or *_take.json> [...]

Offsets follow the manifest's convention: seconds the TPV clip starts before the
FPV clip (positive: TPV started first).
"""

from __future__ import annotations

import argparse
import logging
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from sw.camera.take import SYNC_TIMECODE, Take, read_take

logger = logging.getLogger(__name__)

AUDIO_RATE = 8000  # Hz, mono, for the sound comparison
ENVELOPE_HZ = 100  # envelope resolution: 10 ms
SEARCH_MARGIN_S = 1.0  # how far beyond the shutter window the sound is searched


def envelope(samples: np.ndarray, rate: int = AUDIO_RATE) -> np.ndarray:
    """The loudness over time at ENVELOPE_HZ, with its mean removed."""
    block = rate // ENVELOPE_HZ
    usable = len(samples) // block * block
    if usable == 0:
        return np.zeros(0)
    level = np.abs(samples[:usable].astype(np.float64)).reshape(-1, block).mean(axis=1)
    return level - level.mean()


@dataclass(frozen=True)
class SoundOffset:
    offset_s: float
    correlation: float  # 0..1; how alike the two envelopes are at that offset


def best_offset(
    fpv: np.ndarray, tpv: np.ndarray, low_s: float, high_s: float
) -> SoundOffset | None:
    """The TPV offset in [low_s, high_s] at which the two envelopes match best.

    Returns None when either clip is silent or too short for the search range.
    """
    lo = int(round(low_s * ENVELOPE_HZ))
    hi = int(round(high_s * ENVELOPE_HZ))
    best: SoundOffset | None = None
    for lag in range(lo, hi + 1):
        # FPV sample i lines up with TPV sample i + lag.
        start = max(0, -lag)
        stop = min(len(fpv), len(tpv) - lag)
        if stop - start < ENVELOPE_HZ:  # need at least one second of overlap
            continue
        a = fpv[start:stop]
        b = tpv[start + lag : stop + lag]
        norm = np.linalg.norm(a) * np.linalg.norm(b)
        if norm == 0:
            return None
        corr = float(np.dot(a, b) / norm)
        if best is None or corr > best.correlation:
            best = SoundOffset(lag / ENVELOPE_HZ, corr)
    return best


def read_audio(path: Path) -> np.ndarray:
    """Mono samples at AUDIO_RATE, or an empty array when the clip has no audio."""
    proc = subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-i",
            str(path),
            "-vn",
            "-ac",
            "1",
            "-ar",
            str(AUDIO_RATE),
            "-f",
            "s16le",
            "-",
        ],
        capture_output=True,
        check=False,
    )
    if proc.returncode != 0:
        logger.warning("Could not read the audio of %s", path.name)
        return np.zeros(0, dtype=np.int16)
    return np.frombuffer(proc.stdout, dtype=np.int16)


def first_clip(take: Take, role: str) -> Path | None:
    cam = take.cameras.get(role)
    if cam is None or not cam.files or cam.files[0].local_file is None:
        return None
    path = cam.files[0].local_file
    return path if path.exists() else None


def sound_offset(take: Take) -> SoundOffset | None:
    window = take.tpv_offset_window_s()
    fpv_path, tpv_path = first_clip(take, "fpv"), first_clip(take, "tpv")
    if window is None or fpv_path is None or tpv_path is None:
        return None
    fpv_env = envelope(read_audio(fpv_path))
    tpv_env = envelope(read_audio(tpv_path))
    low, high = window
    return best_offset(fpv_env, tpv_env, low - SEARCH_MARGIN_S, high + SEARCH_MARGIN_S)


def manifests(paths: list[str]) -> list[Path]:
    found: list[Path] = []
    for raw in paths:
        path = Path(raw)
        if path.is_dir():
            found.extend(sorted(path.glob("*_take.json")))
        else:
            found.append(path)
    return found


def _fmt(value: float | None) -> str:
    return "   -  " if value is None else f"{value:+7.3f}"


def report(take: Take) -> str:
    shutter = take.tpv_offset_window_s()
    shutter_mid = None if shutter is None else sum(shutter) / 2
    timecode = take.timecode_offset_s()
    sound = sound_offset(take)
    usable = take.timecode_usable()
    lines = [
        f"{take.stamp}  motion={take.motion or '-'}",
        f"  shutter  {_fmt(shutter_mid)} s   (window {_fmt_window(shutter)})",
        f"  timecode {_fmt(timecode)} s   usable for cuts: {usable}",
    ]
    if sound is None:
        lines.append("  sound    -        (no audio in one of the clips)")
    else:
        lines.append(
            f"  sound    {_fmt(sound.offset_s)} s   match {sound.correlation:.2f}"
        )
    if timecode is not None and sound is not None:
        lines.append(f"  timecode - sound: {timecode - sound.offset_s:+.3f} s")
    if take.sync_method == SYNC_TIMECODE:
        lines.append("  the render uses the timecode offset")
    return "\n".join(lines)


def _fmt_window(window: tuple[float, float] | None) -> str:
    if window is None:
        return "-"
    return f"{window[0]:+.3f} … {window[1]:+.3f} s"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("paths", nargs="+", help="take folders or *_take.json files")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.WARNING)
    status = 0
    for path in manifests(args.paths):
        try:
            take = read_take(path)
        except (OSError, ValueError) as e:
            print(f"{path}: {e}", file=sys.stderr)
            status = 1
            continue
        if take.tpv is None:
            print(f"{take.stamp}  no TPV camera in this take")
            continue
        print(report(take))
    return status


if __name__ == "__main__":
    raise SystemExit(main())
