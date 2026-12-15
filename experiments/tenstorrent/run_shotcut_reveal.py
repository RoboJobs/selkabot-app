"""Reproducible single/dual Shotcut experiment using existing P100a anchor jobs.

Run from the repository: python -m experiments.tenstorrent.run_shotcut_reveal ROOT
ROOT must contain guardian/fantasy outputs from render_sample_batch.py and jobs.json.
The dual-camera example uses an explicitly labelled synthetic tripod placeholder.
"""

import argparse
import json
import subprocess
from dataclasses import asdict
from pathlib import Path

from experiments.tenstorrent.reveal_motion import make_insert
from experiments.tenstorrent.shotcut_reveal import add_reveals, plan_reveals
from sw.render_plan import FPV, TPV, ClipTiming, PlanSettings, plan_shots
from sw.shotcut_pipeline import MELT, _run_melt, build_project_xml, probe_video
from sw.shotcut_shots import CameraSource, ShotProject, build_shot_project_xml
from sw.shotcut_watermark import motion_slowdowns, motion_timeline


def render(xml: str, output: Path, total: int) -> None:
    print(f"Rendering {output.name}: {total} frames", flush=True)
    project = output.with_suffix(".mlt")
    project.write_text(xml)
    temp = output.with_name(output.stem + ".rendering.mp4")
    _run_melt(
        [
            MELT,
            str(project),
            "-consumer",
            f"avformat:{temp}",
            "vcodec=libx264",
            "crf=18",
            "preset=fast",
            "threads=2",
            "acodec=aac",
            "ab=192k",
            "pix_fmt=yuv420p",
            "movflags=+faststart",
        ],
        progress=lambda msg: print(f"{output.stem}: {msg}", flush=True),
    )
    # probe_video estimates frames from container duration, which includes AAC
    # padding. Check the video stream itself, not the audio-padded container.
    count = int(
        subprocess.check_output(
            [
                "ffprobe",
                "-v",
                "error",
                "-select_streams",
                "v:0",
                "-show_entries",
                "stream=nb_frames",
                "-of",
                "csv=p=0",
                str(temp),
            ]
        ).strip()
    )
    if count != total:
        raise ValueError(f"render length {count}, expected {total}")
    temp.replace(output)
    output.with_suffix(".edit.json").write_text(
        json.dumps(dict(expected_seconds=total / 30))
    )


def render_motion_preset(root: Path, job: dict, style: str) -> dict:
    """Use the current updownup_port timing at 70%, with a nine-frame reveal.

    This re-enacts the preset's edit timing on a reviewed source excerpt. It does
    not claim the input was recorded with this motion or recover missing telemetry.
    """
    motions = Path(__file__).resolve().parents[2] / "sw/robot/motions"
    times, scale = motion_timeline("updownup_port", motions)
    windows = [
        (round(a * 30), round(b * 30))
        for a, b in motion_slowdowns("updownup_port", 70, motions)
    ]
    total_source = round(times[-1] * scale * 30)
    anchor = (windows[0][1] + windows[1][0]) // 2
    start = job["start"] - anchor / 30
    source = root / "preset-source.mp4"
    if not source.exists():
        subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-v",
                "error",
                "-ss",
                str(start),
                "-i",
                job["source"],
                "-vf",
                "fps=30",
                "-frames:v",
                str(total_source),
                "-map",
                "0:v:0",
                "-map",
                "0:a?",
                "-c:v",
                "libx264",
                "-threads",
                "2",
                "-crf",
                "14",
                "-c:a",
                "aac",
                "-pix_fmt",
                "yuv420p",
                str(source),
            ],
            check=True,
        )
    probe = probe_video(source)
    xml, total = build_project_xml(
        source,
        probe,
        [],
        None,
        None,
        (0, total_source),
        [(a, b, None) for a, b in windows],
        0.3,
        flash_enabled=False,
        output_fps=30,
    )
    reveals = plan_reveals(xml, {"main"}, windows, total_source)
    assert len(reveals) == 1 and reveals[0].anchor == anchor
    reveal = reveals[0]
    out = root / f"preset-{style}"
    metrics = make_insert(
        source,
        reveal.source_start,
        reveal.frames,
        reveal.anchor,
        30,
        job["crop"],
        root / style / "raw-01.png",
        root / "sources" / f"{job['case']}-crop-01-mask.png",
        out,
    )
    if not (root / "preset-original.mp4").exists():
        render(xml, root / "preset-original.mp4", total)
    render(
        add_reveals(xml, [(reveal, out / "insert.mp4")]),
        root / f"preset-{style}.mp4",
        total,
    )
    result = dict(
        motion="updownup_port",
        slow_motion_percent=70,
        windows=windows,
        source_start_s=start,
        source_frames=total_source,
        total_frames=total,
        reveal=asdict(reveal),
        propagation=metrics,
    )
    (root / f"preset-{style}.json").write_text(json.dumps(result, indent=2))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    args = parser.parse_args()
    root = args.root.resolve()
    jobs = json.loads((root / "jobs.json").read_text())
    job = jobs[0]
    fps = 30
    # A controlled 3-second excerpt. Chosen slowdown boundaries put the already
    # reviewed source keyframe at the gap midpoint; these are NOT recorded motion
    # metadata. The input is an existing delivered, watermarked event video.
    start = job["start"] - 1.5
    source = root / "source.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            "-ss",
            str(start),
            "-i",
            job["source"],
            "-t",
            "3",
            "-vf",
            "fps=30",
            "-map",
            "0:v:0",
            "-map",
            "0:a?",
            "-c:v",
            "libx264",
            "-threads",
            "2",
            "-crf",
            "14",
            "-c:a",
            "aac",
            "-pix_fmt",
            "yuv420p",
            str(source),
        ],
        check=True,
    )
    probe = probe_video(source)
    windows = [(6, 21), (69, 81)]
    single, single_total = build_project_xml(
        source,
        probe,
        [],
        None,
        None,
        (0, 90),
        [(a, b, None) for a, b in windows],
        0.3,
        flash_enabled=False,
        output_fps=fps,
    )
    # The real planner and real dual-camera MLT writer; synthetic TPV picture,
    # explicitly labelled. Never pretend this is a synchronized hardware take.
    tpv = root / "tpv-placeholder.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            f"color=c=0x183044:s={probe.width}x{probe.height}:r=30:d=5",
            "-vf",
            "drawtext=text='TPV PLACEHOLDER':fontcolor=white:fontsize=46:"
            "x=(w-tw)/2:y=h/2,drawtext=text='Camera cut timing test':"
            "fontcolor=white:fontsize=30:x=(w-tw)/2:y=h/2+65",
            "-c:v",
            "libx264",
            "-threads",
            "2",
            "-pix_fmt",
            "yuv420p",
            str(tpv),
        ],
        check=True,
    )
    plan = plan_shots(
        ClipTiming(
            3, 5, 1, 0, (0, 2, 3), tuple((a / fps, b / fps) for a, b in windows), 70
        ),
        PlanSettings(
            preroll_keep_s=0.5,
            intro_motion_s=0.3,
            cutaway_s=0.4,
            max_cutaways=1,
            min_shot_s=0.2,
            min_cut_spacing_s=1,
        ),
    )
    assert plan.two_camera and len(plan.cutaways_s) == 1
    dual, dual_total = build_shot_project_xml(
        plan.shots,
        {FPV: CameraSource(source, 90), TPV: CameraSource(tpv, 150)},
        ShotProject(fps, probe.width, probe.height, probe, flash_enabled=False),
    )
    normal_ids = {
        f"shot_{i}"
        for i, shot in enumerate(plan.shots)
        if shot.camera == FPV and shot.speed == 1
    }
    single_reveals = plan_reveals(single, {"main"}, windows, 90)
    dual_reveals = plan_reveals(dual, normal_ids, windows, 90)
    assert len(single_reveals) == len(dual_reveals) == 1
    assert single_reveals[0].anchor == dual_reveals[0].anchor == 45
    metadata = dict(
        input=str(job["source"]),
        source_start_s=start,
        caveat="Controlled slowdowns; already edited source; synthetic TPV placeholder",
        windows=windows,
        fps=fps,
        single_total=single_total,
        dual_total=dual_total,
        single_reveals=[asdict(r) for r in single_reveals],
        dual_reveals=[asdict(r) for r in dual_reveals],
        shots=[asdict(s) for s in plan.shots],
        variants={},
    )
    render(single, root / "single-original.mp4", single_total)
    render(dual, root / "dual-original.mp4", dual_total)
    for style in ("guardian", "fantasy"):
        for mode in ("dissolve", "sweep"):
            reveal = single_reveals[0]
            out = root / f"{style}-{mode}"
            metrics = make_insert(
                source,
                reveal.source_start,
                reveal.frames,
                reveal.anchor,
                fps,
                job["crop"],
                root / style / "raw-01.png",
                root / "sources" / f"{job['case']}-crop-01-mask.png",
                out,
                mode,
            )
            insert = out / "insert.mp4"
            ip = probe_video(insert)
            assert (ip.width, ip.height, ip.fps_num, ip.fps_den, ip.total_frames) == (
                probe.width,
                probe.height,
                30,
                1,
                reveal.frames,
            )
            render(
                add_reveals(single, [(reveal, insert)]),
                root / f"single-{style}-{mode}.mp4",
                single_total,
            )
            if style == "guardian" and mode == "dissolve":
                render(
                    add_reveals(dual, [(dual_reveals[0], insert)]),
                    root / "dual-guardian-dissolve.mp4",
                    dual_total,
                )
            metadata["variants"][f"{style}-{mode}"] = metrics
            (root / "experiment.json").write_text(json.dumps(metadata, indent=2))
    for style in ("guardian", "fantasy"):
        render_motion_preset(root, job, style)
    print(f"Wrote experiment to {root}", flush=True)


if __name__ == "__main__":
    main()
