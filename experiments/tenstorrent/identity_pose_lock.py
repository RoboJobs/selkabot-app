"""Create identity/pose-locked variants from one generated P100a keyframe.

This is a product experiment, not a new diffusion pass. It aligns the source
face to the generated face and constrains the generated character to the source
person silhouette. The CPU work happens once per keyframe and is independent of
the accelerator denoising path.
"""

import argparse
import json
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

HAAR = (
    Path(__file__).resolve().parents[2]
    / ".venv/lib/python3.12/site-packages/cv2/data/haarcascade_frontalface_default.xml"
)


def largest_face(image):
    gray = cv2.cvtColor(image, cv2.COLOR_RGB2GRAY)
    detector = cv2.CascadeClassifier(str(HAAR))
    boxes = detector.detectMultiScale(gray, 1.05, 2, minSize=(30, 30))
    if len(boxes) == 0:
        raise RuntimeError("No face detected")
    return max(boxes, key=lambda box: int(box[2]) * int(box[3]))


def expanded(box, size, scale=1.15):
    x, y, w, h = [int(value) for value in box]
    side = int(max(w, h) * scale)
    cx, cy = x + w // 2, y + h // 2
    left = max(0, min(size[0] - side, cx - side // 2))
    top = max(0, min(size[1] - side, cy - side // 2))
    return left, top, min(side, size[0] - left, size[1] - top)


def align_face(source, generated, source_box, generated_box, blend):
    sx, sy, side = expanded(source_box, (source.shape[1], source.shape[0]))
    gx, gy, gside = expanded(generated_box, (generated.shape[1], generated.shape[0]))
    patch = cv2.resize(
        source[sy : sy + side, sx : sx + side], (gside, gside), cv2.INTER_LANCZOS4
    )
    mask = np.zeros((gside, gside), dtype=np.float32)
    cv2.ellipse(
        mask,
        (gside // 2, gside // 2),
        (int(gside * 0.43), int(gside * 0.47)),
        0,
        0,
        360,
        1,
        -1,
    )
    mask = cv2.GaussianBlur(mask, (0, 0), max(3, gside // 10)) * blend
    hard_mask = np.rint(mask / max(blend, 1e-6) * 255).clip(0, 255).astype("uint8")
    target = generated.copy()
    center = (gx + gside // 2, gy + gside // 2)
    blended = cv2.seamlessClone(patch, target, hard_mask, center, cv2.MIXED_CLONE)
    result = target.astype(np.float32)
    region = blended[gy : gy + gside, gx : gx + gside]
    original_region = target[gy : gy + gside, gx : gx + gside]
    soft = cv2.GaussianBlur(mask, (0, 0), max(4, gside // 12))[..., None]
    result[gy : gy + gside, gx : gx + gside] = (
        original_region * (1 - soft) + region * soft
    )
    return np.rint(result).clip(0, 255).astype("uint8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument(
        "--jobs", nargs="+", default=["live-guardian-0.85", "GX012523-guardian-0.85"]
    )
    args = parser.parse_args()
    jobs = {job["id"]: job for job in json.loads((args.root / "jobs.json").read_text())}
    output = args.root / "identity-pose-lock"
    output.mkdir(exist_ok=True)
    records = []
    for job_id in args.jobs:
        job = jobs[job_id]
        source = np.asarray(
            Image.open(args.root / "sources" / f"{job['case']}-crop-01.png").convert(
                "RGB"
            )
        )
        generated = np.asarray(
            Image.open(args.root / job_id / "raw-01.png").convert("RGB")
        )
        source_box, generated_box = largest_face(source), largest_face(generated)
        for blend in (0.55, 0.8, 1.0):
            face_locked = align_face(
                source, generated, source_box, generated_box, blend
            )
            stem = f"{job_id}-face-{blend:g}"
            Image.fromarray(face_locked).save(output / f"{stem}.png")
            mask = np.asarray(
                Image.open(
                    args.root / "sources" / f"{job['case']}-crop-01-mask.png"
                ).convert("L")
            )
            mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((13, 13), np.uint8))
            mask = cv2.GaussianBlur(mask, (0, 0), 6) / 255
            pose_locked = (
                np.rint(face_locked * mask[..., None] + source * (1 - mask[..., None]))
                .clip(0, 255)
                .astype("uint8")
            )
            Image.fromarray(pose_locked.astype("uint8")).save(
                output / f"{job_id}-pose-{blend:g}.png"
            )
            records.append(
                dict(
                    job=job_id,
                    blend=blend,
                    source_face=source_box.tolist(),
                    generated_face=generated_box.tolist(),
                )
            )
    (output / "metrics.json").write_text(json.dumps(records, indent=2))
    print(f"Wrote {len(records)} identity/pose-lock variants to {output}")


if __name__ == "__main__":
    main()
