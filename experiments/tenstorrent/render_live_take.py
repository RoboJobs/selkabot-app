"""Run the actual livestream PostProcessor with a scoped P100a reveal preparation.

No robot connection and no uploads. The two-camera sync/planner, fallback,
normalization, slowdowns, watermarks, soundtrack and melt invocation are the app's.
The person crop is an explicitly reviewed experiment input, not auto-detection.
"""

import argparse
import hashlib
import json
import logging
import os
import queue
import subprocess
import time
from dataclasses import asdict
from pathlib import Path
from xml.etree import ElementTree as ET

import cv2
import numpy as np
from PIL import Image

from experiments.tenstorrent.reveal_motion import make_insert
from experiments.tenstorrent.shotcut_reveal import add_reveals, plan_reveals
from sw.livestream import Clip, PostProcessor
from sw.shotcut_hooks import project_transform
from sw.shotcut_pipeline import normalize_source, output_dimensions, probe_video
from sw.shotcut_watermark import settings_for_recording, watermarks_for

REPO = Path(__file__).resolve().parents[2]
NATIVE_PYTHON = Path("/home/juan/repos/tt-metal/.venv/bin/python")


def native(script: str, arguments: list[str], log: Path) -> None:
    env = os.environ | {
        "TT_METAL_ARCH_NAME": "blackhole",
        "PYTHONPATH": "/home/juan/repos/tt-metal",
    }
    with log.open("w") as output:
        subprocess.run(
            [
                str(NATIVE_PYTHON),
                str(REPO / "experiments/tenstorrent" / script),
                *arguments,
            ],
            env=env,
            stdout=output,
            stderr=subprocess.STDOUT,
            check=True,
            timeout=900,
        )


class RevealPreparation:
    def __init__(self, root: Path, clip: Clip, crop: list[int]):
        self.root, self.clip, self.crop = root, clip, crop
        self.success = False

    def __call__(self, project: Path, xml: str) -> str:
        started = time.perf_counter()
        root, clip = self.root, self.clip
        root.mkdir(parents=True, exist_ok=True)
        (root / "base.mlt").write_text(xml)
        settings = settings_for_recording(
            clip.fadein_image,
            clip.fadeout_image,
            clip.motion,
            clip.motion_offset_s,
            slow_motion_percent=clip.slow_motion_percent,
            exposure=clip.exposure,
        )
        source_probe = probe_video(clip.original)
        w, h = output_dimensions(
            source_probe, settings.output_width, settings.output_height
        )
        source, probe = normalize_source(
            clip.original, source_probe, settings.output_fps, w, h
        )
        fps = settings.output_fps
        tree = ET.fromstring(xml)
        fpv = set()
        for producer in tree.findall("producer"):
            props = {p.attrib["name"]: p.text for p in producer.findall("property")}
            if (
                props.get("resource") == str(source)
                and props.get("mlt_service") == "avformat-novalidate"
            ):
                fpv.add(producer.attrib["id"])
        windows = [(round(a * fps), round(b * fps)) for a, b in settings.slowdowns]
        reveals = plan_reveals(xml, fpv, windows, probe.total_frames, guard=2)
        # Per-shot flashes are applied before the overlay. Pick an unflashed shot;
        # global single-camera flashes stay downstream of the nested AI layer.
        reveals = [
            r
            for r in reveals
            if not any(
                f.attrib.get("id", "").startswith("flash_")
                for f in tree.findall(f"producer[@id='{r.producer}']/filter")
            )
        ]
        if not reveals:
            raise ValueError(
                "No visible normal-speed FPV gap suitable for an AI reveal"
            )
        reveal = reveals[0]
        print(f"AI PREPARATION: {asdict(reveal)}", flush=True)
        sources = root / "sources"
        sources.mkdir(exist_ok=True)
        full = sources / "live-01.png"
        subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-v",
                "error",
                "-threads",
                "1",
                "-i",
                str(source),
                "-vf",
                f"select=eq(n\\,{reveal.anchor})",
                "-frames:v",
                "1",
                "-threads",
                "1",
                str(full),
            ],
            check=True,
        )
        image = Image.open(full).convert("RGB")
        x, y, cw, ch = self.crop
        if min(x, y) < 0 or x + cw > image.width or y + ch > image.height:
            raise ValueError("Reviewed crop does not fit normalized frame")
        cropped = image.crop((x, y, x + cw, y + ch)).resize(
            (1024, 1024), Image.Resampling.LANCZOS
        )
        cropped.save(sources / "live-crop-01.png")
        prompt = (
            "high quality cinematic 3D animated fantasy character, 1man, "
            "solo adult man, short curly dark hair, black rectangular eyeglasses, "
            "light stubble, visible face, dynamic crouching martial arts pose, "
            "open hands, preserve exact body pose and composition, "
            "royal guardian knight, fitted gunmetal and sapphire armor, "
            "intricate silver engraving, fitted articulated gauntlets, "
            "natural face proportions, restrained shoulder armor, "
            "fantasy RPG character, masterpiece, best quality, expressive detailed face"
        )
        negative = (
            "lowres, blurry, bad anatomy, deformed hands, extra fingers, "
            "missing fingers, extra limbs, extra people, duplicate face, "
            "helmet, face mask, covered face, giant shoulder armor, wings, "
            "altered pose, text, watermark, oversaturated, "
            "nude, nsfw, ordinary shirt, shorts, casual clothing"
        )
        job = dict(
            id="live-armor",
            case="live",
            source=str(source),
            start=reveal.anchor / fps,
            crop=self.crop,
            frames=1,
            strength=0.65,
            seed=42,
            input_background="neutral",
            prompt=prompt,
            negative=negative,
        )
        (root / "jobs.json").write_text(json.dumps([job], indent=2))
        identity = hashlib.sha256(
            cropped.tobytes() + json.dumps(job, sort_keys=True).encode()
        ).hexdigest()
        cached = (root / "cache-key.txt").exists() and (
            root / "cache-key.txt"
        ).read_text() == identity
        if not cached:
            print("P100a: generating person mask", flush=True)
            native("make_person_masks.py", [str(sources)], root / "segmentation.log")
            mask_path = sources / "live-crop-01-mask.png"
            mask = cv2.imread(str(mask_path), cv2.IMREAD_GRAYSCALE)
            count, labels, stats, _ = cv2.connectedComponentsWithStats(
                (mask > 0).astype("uint8")
            )
            if count < 2:
                raise ValueError("P100a segmentation found no person")
            largest = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
            mask = (labels == largest).astype("uint8") * 255
            coverage = float((mask > 0).mean())
            if not 0.025 < coverage < 0.9:
                raise ValueError(f"Person mask coverage is unsuitable: {coverage}")
            cv2.imwrite(str(mask_path), mask)
            print(
                f"P100a: mask coverage {coverage:.3f}; generating armor keyframe",
                flush=True,
            )
            native(
                "render_sample_batch.py",
                [
                    str(root),
                    "--model",
                    "Lykon/dreamshaper-xl-lightning",
                    "--variant",
                    "fp16",
                    "--steps",
                    "8",
                    "--guidance",
                    "2",
                    "--timestep-spacing",
                    "trailing",
                ],
                root / "generation.log",
            )
            (root / "cache-key.txt").write_text(identity)
        print(
            "AI: propagating the keyframe and preparing the Shotcut insert", flush=True
        )
        metrics = make_insert(
            source,
            reveal.source_start,
            reveal.frames,
            reveal.anchor,
            fps,
            self.crop,
            root / "live-armor/raw-01.png",
            sources / "live-crop-01-mask.png",
            root / "reveal",
        )
        result = add_reveals(xml, [(reveal, root / "reveal/insert.mp4")])
        report = dict(
            project=str(project),
            source=str(source),
            reveal=asdict(reveal),
            fps=fps,
            crop=self.crop,
            preparation_seconds=time.perf_counter() - started,
            two_camera="shot_0" in xml,
            propagation=metrics,
        )
        (root / "integration.json").write_text(json.dumps(report, indent=2))
        self.success = True
        print(
            "AI PREPARATION COMPLETE: handing modified project "
            "to the normal melt renderer",
            flush=True,
        )
        return result


class LiveExperimentProcessor(PostProcessor):
    """Only supplies the scoped hook; the inherited processing path does the work."""

    def _process(self, clip):
        with project_transform(self.preparation):
            super()._process(clip)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--crop", type=int, nargs=4, default=[250, 0, 1080, 1080])
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    root = args.root.resolve()
    capture = json.loads((root / "capture.json").read_text())
    output = Path(capture["output"])
    clip = Clip(
        original=Path(capture["fpv"]),
        watermarked=output,
        qr_file=output.with_suffix(".png"),
        key=output.name,
        watermarks=watermarks_for(None),
        fadein_image=Path(capture["fadein"]) if capture["fadein"] else None,
        fadeout_image=Path(capture["fadeout"]) if capture["fadeout"] else None,
        motion=capture["motion"],
        motion_offset_s=capture["motion_offset_s"],
        slow_motion_percent=capture["slow_motion_percent"],
        exposure=capture["exposure"],
        take_manifest=Path(capture["manifest"]),
    )
    events = queue.Queue()
    done = []
    errors = []
    processor = LiveExperimentProcessor(
        upload=False,
        events=events,
        on_done=done.append,
        on_error=lambda clip, error: errors.append(str(error)),
    )
    preparation = RevealPreparation(root / "ai", clip, args.crop)
    processor.preparation = preparation
    processor.submit(clip)
    processor.stop()
    try:
        while processor._thread.is_alive() or not events.empty():
            try:
                events.get(timeout=0.5)()
            except queue.Empty:
                pass
    finally:
        processor._thread.join()
    if errors or not done or not preparation.success:
        raise RuntimeError(
            f"Live AI experiment incomplete: {errors}; AI={preparation.success}"
        )
    print(f"FINAL VIDEO: {output}", flush=True)


if __name__ == "__main__":
    main()
