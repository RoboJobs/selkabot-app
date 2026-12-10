"""Propagate a P100a-generated keyframe with source optical flow; no new diffusion."""

import argparse
import json
import subprocess
import time
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

parser = argparse.ArgumentParser()
parser.add_argument("root", type=Path)
parser.add_argument("job")
parser.add_argument("--frames", type=int, default=8)
args = parser.parse_args()
if not 1 <= args.frames <= 9:
    parser.error("use 1–9 frames")
cv2.setNumThreads(1)
job = next(
    j for j in json.loads((args.root / "jobs.json").read_text()) if j["id"] == args.job
)
out = args.root / "temporal" / args.job
out.mkdir(parents=True, exist_ok=True)
cmd = ["ffmpeg", "-y", "-v", "error", "-ss", str(job["start"]), "-i", job["source"]]
if job.get("extraction_filter"):
    cmd += ["-vf", job["extraction_filter"]]
subprocess.run(
    cmd + ["-frames:v", str(args.frames), str(out / "source-%02d.png")], check=True
)
anchor = np.asarray(Image.open(args.root / args.job / "raw-01.png").convert("RGB"))
mask = (
    np.asarray(Image.open(args.root / "sources" / f"{job['case']}-crop-01-mask.png"))
    > 0
)
alpha = np.minimum(cv2.distanceTransform(mask.astype("uint8"), cv2.DIST_L2, 5) / 8, 1)
ref = np.asarray(
    Image.open(args.root / "sources" / f"{job['case']}-crop-01.png").convert("RGB")
)
refgray = cv2.resize(cv2.cvtColor(ref, cv2.COLOR_RGB2GRAY), (512, 512))
flow = cv2.DISOpticalFlow_create(cv2.DISOPTICAL_FLOW_PRESET_FAST)
y, x = np.mgrid[:1024, :1024].astype("float32")
sy, sx = np.mgrid[:512, :512].astype("float32")
records = []
for i in range(1, args.frames + 1):
    source = Image.open(out / f"source-{i:02d}.png").convert("RGB")
    cx, cy, w, h = job["crop"]
    crop = np.asarray(
        source.crop((cx, cy, cx + w, cy + h)).resize(
            (1024, 1024), Image.Resampling.LANCZOS
        )
    )
    tick, cpu = time.perf_counter(), time.process_time()
    gray = cv2.resize(cv2.cvtColor(crop, cv2.COLOR_RGB2GRAY), (512, 512))
    backward = flow.calc(gray, refgray, None)
    forward = flow.calc(refgray, gray, None)
    mapped = cv2.remap(
        forward, sx + backward[:, :, 0], sy + backward[:, :, 1], cv2.INTER_LINEAR
    )
    error = np.linalg.norm(backward + mapped, axis=2)
    confidence = cv2.resize(np.clip(1 - error / 3, 0, 1), (1024, 1024))
    displacement = cv2.resize(backward, (1024, 1024)) * 2
    mx, my = x + displacement[:, :, 0], y + displacement[:, :, 1]
    art = cv2.remap(anchor, mx, my, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT)
    matte = (
        cv2.remap(alpha, mx, my, cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT)
        * confidence
    )
    result = np.rint(crop * (1 - matte[..., None]) + art * matte[..., None]).astype(
        "uint8"
    )
    records.append(
        dict(
            frame=i,
            processing_seconds=time.perf_counter() - tick,
            cpu_seconds=time.process_time() - cpu,
            mean_confidence=float(confidence[mask].mean()),
        )
    )
    Image.fromarray(result).save(out / f"crop-{i:02d}.png")
    full = np.asarray(source).copy()
    bigalpha = cv2.resize(matte, (w, h))[..., None]
    bigart = cv2.resize(art, (w, h), interpolation=cv2.INTER_CUBIC)
    full[cy : cy + h, cx : cx + w] = np.rint(
        full[cy : cy + h, cx : cx + w] * (1 - bigalpha) + bigart * bigalpha
    ).astype("uint8")
    Image.fromarray(full).save(out / f"frame-{i:02d}.png")
subprocess.run(
    [
        "ffmpeg",
        "-y",
        "-v",
        "error",
        "-framerate",
        "12",
        "-i",
        str(out / "frame-%02d.png"),
        "-frames:v",
        str(args.frames),
        "-c:v",
        "libx264",
        "-threads",
        "2",
        "-crf",
        "16",
        "-pix_fmt",
        "yuv420p",
        str(out / "transition.mp4"),
    ],
    check=True,
)
(out / "metrics.json").write_text(json.dumps(records, indent=2))
print(json.dumps(records, indent=2))
