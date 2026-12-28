"""Run a controlled P100a prompt/strength/background search for Kai anchors.

The search intentionally generates a small, auditable candidate set in one TTNN
process. It does not render full videos: the contact sheet is the cheap quality
gate. The winning job can then be passed to ``kai_product_pipeline.py`` for the
flow-propagated Shotcut render.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw

from experiments.tenstorrent.kai_product_pipeline import (
    NEGATIVE,
    PROMPTS,
    _face_crop,
    _refine_person_mask,
)
from sw.shotcut_pipeline import probe_video


def _run(command: list[str]) -> None:
    print("+", " ".join(map(str, command)), flush=True)
    subprocess.run(command, check=True)


def _extract(source: Path, seconds: float, destination: Path) -> None:
    _run(
        [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            "-ss",
            f"{seconds:.6f}",
            "-i",
            str(source),
            "-frames:v",
            "1",
            "-update",
            "1",
            str(destination),
        ]
    )


def _face_boxes(path: Path) -> list[tuple[int, int, int, int]]:
    image = cv2.imread(str(path), cv2.IMREAD_GRAYSCALE)
    cascade = cv2.CascadeClassifier(
        cv2.data.haarcascades + "haarcascade_frontalface_default.xml"
    )
    height = image.shape[0]
    return [
        tuple(int(value) for value in box)
        for box in cascade.detectMultiScale(image, 1.05, 3, minSize=(30, 30))
        if box[1] < height * 0.5 and box[2] >= 80 and box[3] >= 80
    ]


def _face_score(source: Path, candidate: Path) -> tuple[int, float | None]:
    source_faces = _face_boxes(source)
    candidate_faces = _face_boxes(candidate)
    if len(source_faces) != 1 or len(candidate_faces) != 1:
        return len(candidate_faces), None
    sx, sy, sw, sh = source_faces[0]
    cx, cy, cw, ch = candidate_faces[0]
    source_shape = np.array(
        [(sx + sw / 2) / 1024, (sy + sh / 2) / 1024, sw / 1024, sh / 1024]
    )
    candidate_shape = np.array(
        [(cx + cw / 2) / 1024, (cy + ch / 2) / 1024, cw / 1024, ch / 1024]
    )
    return 1, float(max(0.0, 1.0 - np.abs(source_shape - candidate_shape).mean() * 4.0))


def _contact_sheet(root: Path, jobs: list[dict], destination: Path) -> None:
    tiles = []
    for job in jobs:
        raw = Image.open(root / job["id"] / "raw-01.png").convert("RGB")
        frame = Image.open(root / job["id"] / "frame-01.png").convert("RGB")
        tile = Image.new("RGB", (raw.width * 2, raw.height + 48), "#10151d")
        tile.paste(raw, (0, 48))
        tile.paste(frame, (raw.width, 48))
        draw = ImageDraw.Draw(tile)
        draw.text((12, 12), job["id"], fill="white")
        tiles.append(tile)
    cols = 2
    rows = (len(tiles) + cols - 1) // cols
    canvas = Image.new(
        "RGB", (tiles[0].width * cols, tiles[0].height * rows), "#10151d"
    )
    for index, tile in enumerate(tiles):
        canvas.paste(tile, ((index % cols) * tile.width, (index // cols) * tile.height))
    canvas.save(destination, quality=92)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--anchor", type=float, default=5.0)
    parser.add_argument("--style", choices=sorted(PROMPTS), default="armor")
    parser.add_argument("--identity-word", default="person")
    parser.add_argument("--subject-description", default=None)
    parser.add_argument("--crop", help="explicit x,y,w,h square crop")
    args = parser.parse_args()
    if not args.source.is_file():
        parser.error(f"source does not exist: {args.source}")
    if args.style == "enhance":
        parser.error(
            "search character styles; enhance remains a separate low-strength "
            "experiment"
        )

    probe = probe_video(args.source)
    fps = probe.fps_num / probe.fps_den
    anchor_frame = round(args.anchor * fps)
    args.output.mkdir(parents=True, exist_ok=True)
    sources = args.output / "sources"
    sources.mkdir(exist_ok=True)
    full = sources / "search-01.png"
    crop = sources / "search-crop-01.png"
    _extract(args.source, anchor_frame / fps, full)
    rgb = np.asarray(Image.open(full).convert("RGB"))
    if args.crop:
        x, y, w, h = (int(value) for value in args.crop.split(","))
    else:
        x, y, w, h = _face_crop(rgb, probe.width, probe.height)
    if w != h or min(x, y, w, h) < 0 or x + w > probe.width or y + h > probe.height:
        parser.error("crop must be a nonnegative square inside the video")
    Image.fromarray(rgb[y : y + h, x : x + w]).resize(
        (1024, 1024), Image.Resampling.LANCZOS
    ).save(crop)
    _run(
        [
            sys.executable,
            str(Path(__file__).with_name("make_person_masks.py")),
            str(sources),
        ]
    )
    _refine_person_mask(crop, sources / "search-crop-01-mask.png")

    identity = args.subject_description or f"adult {args.identity_word}"
    base = PROMPTS[args.style]
    variants = [
        ("safe045", 0.45, "original", base),
        ("safe055", 0.55, "original", base),
        ("hero065", 0.65, "original", base),
        (
            "cute055",
            0.55,
            "original",
            base + ", extra charming family-film warmth, cute but natural proportions",
        ),
        ("neutral065", 0.65, "neutral", base),
        ("neutral075", 0.75, "neutral", base),
    ]
    jobs = []
    for index, (label, strength, background, prompt) in enumerate(variants):
        jobs.append(
            {
                "case": "search",
                "id": f"{args.style}-{label}",
                "style": args.style,
                "strength": strength,
                "prompt": f"{prompt}, {identity}",
                "negative": NEGATIVE,
                "seed": 91000 + index,
                "frames": 1,
                "input_background": background,
                "identity_word": args.identity_word,
                "reference_crop": None,
                "crop": [x, y, w, h],
                "start": args.anchor,
                "source": str(args.source),
            }
        )
    (args.output / "jobs.json").write_text(json.dumps(jobs, indent=2) + "\n")
    _run(
        [
            sys.executable,
            str(Path(__file__).with_name("render_sample_batch.py")),
            str(args.output),
            "--model",
            "SG161222/RealVisXL_V4.0",
            "--photomaker",
            "/home/juan/models/photomaker-v1/photomaker-v1.bin",
            "--photomaker-source",
            "/home/juan/repos/PhotoMaker/photomaker/model.py",
            "--reference-backend",
            "cpu",
        ]
    )
    report = []
    source_faces = sources / "search-crop-01.png"
    for job in jobs:
        raw = args.output / job["id"] / "raw-01.png"
        face_count, identity_score = _face_score(source_faces, raw)
        report.append(
            {
                "id": job["id"],
                "strength": job["strength"],
                "input_background": job["input_background"],
                "face_count": face_count,
                "identity_geometry_score": identity_score,
                "raw": str(raw),
                "frame": str(args.output / job["id"] / "frame-01.png"),
            }
        )
    (args.output / "search-report.json").write_text(json.dumps(report, indent=2) + "\n")
    _contact_sheet(args.output, jobs, args.output / "search-contact-sheet.jpg")
    print(json.dumps(report, indent=2), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
