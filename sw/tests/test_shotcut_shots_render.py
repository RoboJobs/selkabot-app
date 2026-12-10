"""Render a two-camera project with melt and check the frames and the cameras.

Needs melt and ffmpeg. The melt used is SHOTCUT_MELT_PATH, or `melt` on the PATH; a
Flatpak Shotcut can be used through a small wrapper script, e.g.
    #!/bin/sh
    exec flatpak run --command=melt org.shotcut.Shotcut "$@"
The clips are written under videos/shotcut/test-melt, which a sandboxed melt can
read, not under /tmp. Skipped when either tool is missing.
"""

import os
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest

from sw.render_plan import FPV, TPV, Shot
from sw.shotcut_pipeline import ROOT, Probe
from sw.shotcut_shots import CameraSource, ShotProject, build_shot_project_xml

FPS = 30
WORK = ROOT / "videos" / "shotcut" / "test-melt"
MELT = shutil.which(os.environ.get("SHOTCUT_MELT_PATH", "melt"))
FFMPEG = shutil.which("ffmpeg")

pytestmark = pytest.mark.skipif(
    not (MELT and FFMPEG), reason="needs melt (SHOTCUT_MELT_PATH) and ffmpeg"
)


def _clip(path: Path, source: str, tone: int) -> None:
    subprocess.run(
        [
            FFMPEG,
            "-v",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"{source}=size=640x360:rate={FPS}",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency={tone}:sample_rate=48000",
            "-t",
            "10",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            str(path),
        ],
        check=True,
        capture_output=True,
    )


def _tone_at(samples: np.ndarray, rate: int, t0: float, t1: float) -> int:
    seg = samples[int(t0 * rate) : int(t1 * rate)]
    freqs = np.fft.rfftfreq(len(seg), 1 / rate)
    spectrum = np.abs(np.fft.rfft(seg * np.hanning(len(seg))))
    return round(float(freqs[np.argmax(spectrum)]))


@pytest.fixture(scope="module")
def rendered():
    WORK.mkdir(parents=True, exist_ok=True)
    fpv, tpv = WORK / "fpv.mp4", WORK / "tpv.mp4"
    still = WORK / "still.png"
    _clip(fpv, "testsrc", 440)
    _clip(tpv, "testsrc2", 880)
    subprocess.run(
        [
            FFMPEG,
            "-v",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "color=red:s=640x360",
            "-frames:v",
            "1",
            str(still),
        ],
        check=True,
    )
    sources = {
        FPV: CameraSource(fpv, 300),
        TPV: CameraSource(tpv, 300, exposure=-0.5),
    }
    shots = [
        Shot(TPV, 0, 90, 1.0, FPS),  # opening: preparation and the first motion
        Shot(FPV, 0, 27, 1.0, FPS),
        Shot(FPV, 27, 52, 0.3, FPS),  # slowdown, no smoothed file: timewarp
        Shot(FPV, 52, 66, 1.0, FPS),
        Shot(TPV, 30, 60, 1.0, FPS),  # cut-away
        Shot(FPV, 66, 166, 1.0, FPS),
    ]
    project = ShotProject(
        fps=FPS,
        width=640,
        height=360,
        output_probe=Probe(640, 360, FPS, 1, 1),
        fadein_image=still,
        fadeout_image=still,
        flash_windows_s=((0.5, 1.5),),
        watermarks=[(still, ("top-right",))],
    )
    xml, total = build_shot_project_xml(shots, sources, project)
    mlt = WORK / "shots.mlt"
    out = WORK / "shots.mp4"
    mlt.write_text(xml, encoding="utf-8")
    out.unlink(missing_ok=True)
    result = subprocess.run(
        [
            MELT,
            str(mlt),
            "-consumer",
            f"avformat:{out}",
            "vcodec=libx264",
            "preset=ultrafast",
            "acodec=aac",
            "pix_fmt=yuv420p",
        ],
        capture_output=True,
        text=True,
        timeout=900,
    )
    assert result.returncode == 0, result.stderr[-800:]
    return total, out


def test_melt_renders_every_frame_of_the_shot_list(rendered):
    total, out = rendered
    frames = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-count_frames",
            "-select_streams",
            "v:0",
            "-show_entries",
            "stream=nb_read_frames",
            "-of",
            "csv=p=0",
            str(out),
        ],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    assert int(frames) == total


def test_each_stretch_of_the_render_plays_its_camera(rendered):
    _, out = rendered
    raw = subprocess.run(
        [
            FFMPEG,
            "-v",
            "error",
            "-i",
            str(out),
            "-vn",
            "-ac",
            "1",
            "-ar",
            "8000",
            "-f",
            "s16le",
            "-",
        ],
        capture_output=True,
        check=True,
    ).stdout
    samples = np.frombuffer(raw, dtype=np.int16).astype(float)
    # Output timeline (see the shot list): opening TPV 2-4 s, FPV 4-8 s, cut-away
    # TPV 8.1-9.1 s, FPV from 9.1 s.
    expected = [
        (2.3, 3.7, 880),
        (4.2, 4.8, 440),
        (5.2, 7.4, 440),
        (8.3, 9.0, 880),
        (9.5, 11.0, 440),
    ]
    for t0, t1, hz in expected:
        assert _tone_at(samples, 8000, t0, t1) == pytest.approx(hz, abs=20), (t0, t1)
