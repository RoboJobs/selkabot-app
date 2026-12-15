"""Capture a real two-GoPro take using the livestream camera components, no robot.

The app's GoProController, TpvWorker and TakeRecorder own shutter commands,
downloads, clocks and manifests. A timed wait stands in for trajectory playback.
After preview capture, create ROOT/record-now to start the take.
"""

import argparse
import json
import logging
import queue
import subprocess
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from sw.camera.clip_time import read_clip_time
from sw.camera.gopro_camera import GoProCamera
from sw.camera.mode_persistence import load_mode
from sw.camera.rig_config import load_rig_config
from sw.camera.take import (
    FPV,
    TPV,
    CameraTake,
    Outcome,
    ShutterTimes,
    TakeFile,
    TakeRecorder,
    clip_base,
)
from sw.camera.tpv_state import Cmd
from sw.camera.tpv_worker import Kind, TpvWorker
from sw.livestream import GoProController
from sw.shotcut_watermark import CONFIG_FILE, load_config, motion_timeline


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--motion", default="updownup_land")
    parser.add_argument(
        "--render-ai",
        action="store_true",
        help="Submit the downloaded take to the AI-enabled PostProcessor",
    )
    parser.add_argument(
        "--crop",
        type=int,
        nargs=4,
        default=None,
        help="x y w h; default: fits the frame shape",
    )
    args = parser.parse_args()
    root = args.root.resolve()
    root.mkdir(parents=True, exist_ok=True)
    if (root / "capture.json").exists():
        raise FileExistsError(
            "Use a fresh take directory; this one already has a capture"
        )
    logging.basicConfig(level=logging.INFO)
    config = load_config()
    rig = load_rig_config(config)
    if rig.tpv is None:
        raise RuntimeError("two configured cameras are required")
    controller = GoProController(
        root,
        rig.fpv_port,
        rig.fpv_serial,
        model=rig.fpv_model,
        exclude_serial=rig.tpv.spec.serial,
        beeps=rig.fpv_beeps,
    )
    reports = queue.Queue()
    tpv = TpvWorker(GoProCamera(rig.tpv.spec), reports.put, rig.tpv.deadlines)
    recorder = TakeRecorder()
    current = None

    def receive(cmd, timeout=90):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            report = reports.get(timeout=max(0.1, deadline - time.monotonic()))
            print(
                f"TPV {report.cmd}: {report.kind.value} {report.error or ''}",
                flush=True,
            )
            if report.cmd == cmd and report.kind is Kind.DONE:
                return report
            if report.kind in (Kind.FAILED, Kind.LOST):
                raise RuntimeError(report.error)
        raise TimeoutError(cmd)

    try:
        mode = load_mode(CONFIG_FILE, controller.catalog)
        print(
            f"Connecting FPV {mode.label}; TPV {rig.tpv.video_mode.label}", flush=True
        )
        fpv_connected = controller.submit(controller.connect(mode))
        assert tpv.post(Cmd.CONNECT, rig.tpv.video_mode)
        serial = fpv_connected.result(timeout=100)
        other = receive(Cmd.CONNECT)
        print(f"Connected {serial} and {other.value}", flush=True)
        for role, port in ((FPV, rig.fpv_port), (TPV, rig.tpv.spec.port)):
            try:
                subprocess.run(
                    [
                        "ffmpeg",
                        "-y",
                        "-v",
                        "error",
                        "-threads",
                        "1",
                        "-i",
                        f"udp://127.0.0.1:{port}?fifo_size=1000000&overrun_nonfatal=1",
                        "-frames:v",
                        "1",
                        "-threads",
                        "1",
                        str(root / f"{role}-preview.png"),
                    ],
                    timeout=12,
                    check=True,
                )
            except (subprocess.TimeoutExpired, subprocess.CalledProcessError) as exc:
                print(f"Preview {role}: {exc}", flush=True)
        (root / "ready.json").write_text(
            json.dumps(
                dict(
                    fpv=serial,
                    tpv=other.value,
                    fpv_mode=mode.label,
                    tpv_mode=rig.tpv.video_mode.label,
                )
            )
        )
        print("READY: waiting for record-now marker (up to 10 minutes)", flush=True)
        deadline = time.monotonic() + 600
        while not (root / "record-now").exists():
            if time.monotonic() > deadline:
                raise TimeoutError("record-now marker")
            time.sleep(0.2)
        print("Recording begins in 5 seconds", flush=True)
        time.sleep(5)
        current = recorder.begin(
            root,
            rig.preroll_keep_s,
            {
                FPV: CameraTake(
                    FPV,
                    rig.fpv_model.name,
                    "FPV camera",
                    serial,
                    clock=controller.fpv.clock,
                )
            },
            now=datetime.now(ZoneInfo("Asia/Seoul")),
        )
        recorder.join(
            current,
            CameraTake(
                TPV,
                rig.tpv.spec.model.name,
                "TPV camera",
                str(other.value),
                preroll=True,
                clock=other.clock,
            ),
        )
        assert tpv.post(Cmd.START)
        current.tpv.start = receive(Cmd.START).value
        current.tpv.outcome = Outcome.RECORDED
        print("TPV recording pre-roll", flush=True)
        time.sleep(2.5)
        fadein = (
            Path(config["fadein_image"]).resolve()
            if config.get("fadein_image")
            else None
        )
        fadeout = (
            Path(config["fadeout_image"]).resolve()
            if config.get("fadeout_image")
            else None
        )
        sent, ok = controller.submit(
            controller.start_recording(root, config.get("image"), fadein, fadeout)
        ).result(timeout=20)
        current.fpv.start = ShutterTimes(sent, ok)
        current.fpv.outcome = Outcome.RECORDED
        current.motion = args.motion
        current.motion_offset_s = 0.5
        recorder.save(current)
        times, scale = motion_timeline(args.motion, Path("sw/robot/motions"))
        duration = times[-1] * scale
        print(
            f"BOTH RECORDING: simulated {args.motion} {duration:.3f}s; no robot",
            flush=True,
        )
        time.sleep(0.5 + duration + 1.5)
        stopped_future = controller.submit(controller.stop_recording())
        assert tpv.post(Cmd.STOP)
        stopped = stopped_future.result(timeout=30)
        other_stop = receive(Cmd.STOP)
        current.fpv.stop = stopped.stop
        current.tpv.stop, tpv_files = other_stop.value
        current.fpv.files = [TakeFile(f) for f in stopped.files]
        current.tpv.files = [TakeFile(f) for f in tpv_files]
        recorder.save(current)
        print("Recording stopped; downloading originals", flush=True)
        clips = controller.submit(
            controller.download(
                stopped.files,
                lambda s: print(s, flush=True),
                motion=args.motion,
                motion_offset_s=0.5,
                stamp=current.stamp,
                take_manifest=current.manifest_path,
            )
        ).result(timeout=300)
        for f, clip in zip(current.fpv.files, clips):
            f.local_file, f.downloaded = clip.original, True
        current.fpv.timecode = read_clip_time(clips[0].original)
        recorder.release(FPV, current)
        downloads = [
            (
                f.camera_file,
                root / f"{clip_base(current.stamp, TPV, f.camera_file)}_original.mp4",
            )
            for f in current.tpv.files
        ]
        for f, (_, path) in zip(current.tpv.files, downloads):
            f.local_file = path
        assert tpv.post(Cmd.DOWNLOAD, downloads)
        completed = receive(Cmd.DOWNLOAD, timeout=300).value
        for f in current.tpv.files:
            f.downloaded = f.camera_file in completed
        current.tpv.timecode = read_clip_time(downloads[0][1])
        recorder.release(TPV, current)
        metadata = dict(
            manifest=str(current.manifest_path),
            fpv=str(clips[0].original),
            output=str(clips[0].watermarked),
            tpv=str(downloads[0][1]),
            simulated_trajectory=True,
            motion=args.motion,
            motion_duration_s=duration,
            motion_offset_s=0.5,
            fadein=str(fadein) if fadein else None,
            fadeout=str(fadeout) if fadeout else None,
            slow_motion_percent=config.get("slow_motion_percent", 70),
            exposure=config.get("exposure", 0),
            sync=current.sync_method,
        )
        (root / "capture.json").write_text(json.dumps(metadata, indent=2))
        print(json.dumps(metadata, indent=2), flush=True)
    finally:
        tpv.close(timeout_s=10)
        try:
            controller.submit(controller.shutdown()).result(timeout=15)
        except Exception:
            logging.exception("FPV shutdown")
    if args.render_ai:
        import sys

        subprocess.run(
            [
                sys.executable,
                "-m",
                "experiments.tenstorrent.render_live_take",
                str(root),
                *(["--crop", *map(str, args.crop)] if args.crop else []),
            ],
            check=True,
        )


if __name__ == "__main__":
    main()
