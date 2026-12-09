"""Hardware probe for a camera model's video mode table.

Run with the camera connected over USB:

    uv run python -m sw.camera_probe [--model hero10|hero13] [--serial SERIAL]

For every (ratio, resolution, fps, lens) combination in the model's table it
sets the camera, reads the state back and reports whether the camera accepted
it. Rejected combinations must be removed from the table module
(sw/camera/hero10_table.py, sw/camera/hero13_table.py).

The pure helpers (case expansion, state comparison, report formatting) do not
touch hardware and are unit tested.
"""

from __future__ import annotations

import argparse
import asyncio
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from types import ModuleType
from typing import Any

from sw.camera import hero10_table
from sw.camera.gopro_backend import state_mismatches
from sw.camera.models import MODELS, model_by_name
from sw.camera.modes import VideoMode


@dataclass(frozen=True)
class ProbeCase:
    """One combination to send to the camera."""

    ratio: str
    resolution: str
    fps: int
    lens: str

    @property
    def label(self) -> str:
        return f"{self.ratio} {self.resolution} {self.fps}fps {self.lens}"


@dataclass(frozen=True)
class ProbeResult:
    """Outcome of applying one case."""

    case: ProbeCase
    accepted: bool
    mismatches: tuple[str, ...] = ()
    error: str = ""


def probe_cases(
    rows: Iterable[hero10_table.TableRow] = hero10_table.ROWS,
) -> list[ProbeCase]:
    """Expand table rows into every (ratio, resolution, fps, lens) combination."""
    seen: set[ProbeCase] = set()
    cases: list[ProbeCase] = []
    for row in rows:
        for fps in row.fps:
            for lens in row.lenses:
                case = ProbeCase(row.ratio, row.resolution, fps, lens)
                if case not in seen:
                    seen.add(case)
                    cases.append(case)
    return cases


def compare_state(
    expected: ProbeCase,
    state: Mapping[Any, Any],
    model_table: ModuleType = hero10_table,
) -> tuple[str, ...]:
    """Return human readable mismatches between the requested case and camera state."""
    return state_mismatches(
        VideoMode(expected.ratio, expected.resolution, expected.fps, expected.lens),
        state,
        model_table,
    )


def format_report(results: Iterable[ProbeResult]) -> str:
    """Render probe results as a plain text table, one case per line."""
    lines: list[str] = []
    accepted = rejected = 0
    for result in results:
        if result.accepted:
            accepted += 1
            lines.append(f"OK    {result.case.label}")
        else:
            rejected += 1
            detail = result.error or "; ".join(result.mismatches)
            lines.append(f"FAIL  {result.case.label}  ({detail})")
    lines.append(f"{accepted} accepted, {rejected} rejected")
    return "\n".join(lines)


async def _apply_case(
    gopro: Any, case: ProbeCase, model_table: ModuleType = hero10_table
) -> ProbeResult:
    """Send one case to the camera and read the state back."""
    try:
        for response in (
            await gopro.http_setting.video_resolution.set(
                model_table.RESOLUTION_ENUM[(case.ratio, case.resolution)]
            ),
            await gopro.http_setting.frames_per_second.set(
                model_table.FPS_ENUM[case.fps]
            ),
            await gopro.http_setting.video_lens.set(model_table.LENS_ENUM[case.lens]),
        ):
            if not response.ok:
                return ProbeResult(
                    case, False, error=f"camera returned {response.status}"
                )
        state = (await gopro.http_command.get_camera_state()).data
    except Exception as exc:  # the probe must keep going through the whole table
        return ProbeResult(case, False, error=str(exc))
    mismatches = compare_state(case, state, model_table)
    return ProbeResult(case, not mismatches, mismatches)


async def _run(serial: str | None, model_name: str = "hero10") -> int:
    from open_gopro import WiredGoPro

    model_table = model_by_name(model_name).table
    gopro = WiredGoPro(serial)
    await gopro.open()
    try:
        results = [
            await _apply_case(gopro, case, model_table)
            for case in probe_cases(model_table.ROWS)
        ]
    finally:
        await gopro.close()
    print(format_report(results))
    return 0 if all(r.accepted for r in results) else 1


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument(
        "--serial",
        default=None,
        help="Camera serial number (auto-discovered if omitted)",
    )
    parser.add_argument(
        "--model",
        choices=sorted(MODELS),
        default="hero10",
        help="Camera model whose table is probed (default hero10)",
    )
    args = parser.parse_args()
    raise SystemExit(asyncio.run(_run(args.serial, args.model)))


if __name__ == "__main__":
    main()
