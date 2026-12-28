"""Render a reusable P100a/Shotcut hero edit for a robot-arm GoPro take.

The product edit is deliberately sparse: generate one identity-conditioned anchor
on the P100a, transport it over a short interval with optical flow, and insert that
interval into an ordinary Shotcut/MLT project.  The original camera, watermark and
audio remain authoritative everywhere else.  This avoids the flicker and identity
drift caused by re-diffusing every video frame.

Typical invocation (from the repository):

    TT_METAL_ARCH_NAME=blackhole \
    PYTHONPATH=/home/juan/repos/photobot:/home/juan/repos/tt-metal \
    /home/juan/repos/tt-metal/.venv/bin/python \
    experiments/tenstorrent/kai_product_pipeline.py \
    /home/juan/Downloads/kai/kai2026day2_20261212_114322_fpv_GX012669_watermarked.mp4 \
    /home/juan/Pictures/kai-product/GX012669 --anchor 5.0 --style armor

The first run compiles SDXL/SegFormer graphs. Subsequent runs reuse the model
cache; only one P100a device-owning process should run at a time.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw

from experiments.tenstorrent.reveal_motion import make_insert
from experiments.tenstorrent.shotcut_reveal import Reveal, add_reveals
from sw.shotcut_pipeline import MELT, build_project_xml, probe_video

PROMPTS = {
    "armor": (
        "premium family animated feature, same recognizable adult person, "
        "charming beautiful expressive eyes, gentle confident smile, polished "
        "cinematic 3D character, elegant sapphire and silver hero armor, subtle "
        "gold trim, realistic fabric and metal, flattering studio rim light, "
        "same pose, same camera framing, full upper body, solo"
    ),
    "storybook": (
        "premium family animated feature, same recognizable adult person, "
        "cute beautiful storybook hero, warm expressive eyes, gentle smile, "
        "soft cinematic 3D animation, tailored fantasy travel outfit with a "
        "small polished shoulder guard, luminous warm rim light, same pose, "
        "same camera framing, upright standing pose, same leg position, no "
        "sitting, full upper body, solo"
    ),
    "cyberpunk": (
        "premium cinematic character portrait, same recognizable adult person, "
        "beautiful expressive face, tasteful neon cyberpunk explorer jacket, "
        "magenta and cyan edge light, high-end game character concept art, "
        "same pose, same camera framing, full upper body, solo"
    ),
    "enhance": (
        "premium natural portrait enhancement, same recognizable adult person, "
        "preserve exact facial identity, same glasses, same hair, same clothing, "
        "subtle skin cleanup, clear natural eyes, flattering balanced light, "
        "realistic camera detail, no makeup transformation, same pose, same "
        "camera framing, full upper body, solo"
    ),
}

NEGATIVE = (
    "different person, child, baby, teenager, aged face, group, crowd, multiple "
    "people, extra person, duplicate body, close-up crop, cropped head, "
    "crossed eyes, asymmetrical eyes, "
    "deformed face, malformed hands, extra fingers, missing fingers, bad anatomy, "
    "plastic skin, text, logo, watermark, blurry, low resolution"
)


def _run(command: list[str]) -> None:
    print("+", " ".join(map(str, command)), flush=True)
    subprocess.run(command, check=True)


def _face_crop(frame: np.ndarray, width: int, height: int) -> tuple[int, int, int, int]:
    """Pick a square portrait crop without a heavyweight detector.

    Haar is only used to place the crop; identity and segmentation stay on the
    P100a.  A centered crop is the safe fallback for hats, profiles and children.
    """
    # Leave a little margin around the subject.  A full-width crop often includes
    # a neighbour's hand or face at an event booth; PhotoMaker can mistake that
    # sliver for a second identity and synthesize a group.
    side = round(min(width, height) * 0.82)
    gray = cv2.cvtColor(frame, cv2.COLOR_RGB2GRAY)
    cascade = cv2.CascadeClassifier(
        cv2.data.haarcascades + "haarcascade_frontalface_default.xml"
    )
    boxes = cascade.detectMultiScale(gray, 1.05, 3, minSize=(30, 30))
    # Reject common false positives on logos/clothing and favour faces in the
    # upper two thirds of a standing portrait.
    boxes = [b for b in boxes if b[1] < height * 0.45] or list(boxes)
    if len(boxes):
        x, y, w, h = max(boxes, key=lambda b: b[2] * b[3])
        center_x = x + w // 2
        left = max(0, min(width - side, center_x - side // 2))
        # Keep headroom above the face. Cropping at the hairline creates a
        # visible horizontal diffusion rectangle in the composite.
        top = max(0, min(height - side, y - round(side * 0.12)))
    else:
        left = max(0, (width - side) // 2)
        top = max(0, (height - side) // 2)
    return int(left), int(top), int(side), int(side)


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


def _refine_person_mask(image_path: Path, mask_path: Path) -> None:
    """Remove SegFormer's booth/background blobs with one conservative GrabCut pass."""
    image = cv2.imread(str(image_path), cv2.IMREAD_COLOR)
    coarse = cv2.imread(str(mask_path), cv2.IMREAD_GRAYSCALE)
    if image is None or coarse is None:
        raise ValueError("could not read segmentation inputs")
    binary = (coarse > 0).astype("uint8")
    count, labels, stats, _ = cv2.connectedComponentsWithStats(binary)
    if count > 1:
        keep = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
        binary = (labels == keep).astype("uint8")
    state = np.full(binary.shape, cv2.GC_PR_BGD, dtype="uint8")
    state[binary > 0] = cv2.GC_PR_FGD
    core = cv2.erode(binary, np.ones((21, 21), np.uint8), iterations=1)
    state[core > 0] = cv2.GC_FGD
    # A connected component that reaches a side is usually SegFormer absorbing the
    # booth wall. Give GrabCut a background hint only on that suspicious side.
    h, w = binary.shape
    if binary[:, int(w * 0.76) :].mean() > 0.03:
        state[:, int(w * 0.76) :] = cv2.GC_BGD
    for edge in (state[:12], state[-12:]):
        edge[:] = cv2.GC_BGD
    bgd, fgd = np.zeros((1, 65), np.float64), np.zeros((1, 65), np.float64)
    cv2.grabCut(image, state, None, bgd, fgd, 4, cv2.GC_INIT_WITH_MASK)
    refined = np.where((state == cv2.GC_FGD) | (state == cv2.GC_PR_FGD), 255, 0).astype(
        "uint8"
    )
    refined = cv2.morphologyEx(refined, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))
    cv2.imwrite(str(mask_path), refined)


def _detected_face_count(image_path: Path) -> int:
    image = cv2.imread(str(image_path), cv2.IMREAD_GRAYSCALE)
    cascade = cv2.CascadeClassifier(
        cv2.data.haarcascades + "haarcascade_frontalface_default.xml"
    )
    height = image.shape[0]
    boxes = cascade.detectMultiScale(image, 1.05, 3, minSize=(30, 30))
    # Haar produces torso/scarf false positives on stylized armor. A real face
    # in these square hero crops is large and in the upper half of the frame.
    return sum(1 for x, y, w, h in boxes if y < height * 0.5 and w >= 80 and h >= 80)


def _render_mlt(xml: str, project: Path, output: Path) -> None:
    project.write_text(xml)
    temporary = output.with_name(output.stem + ".rendering.mp4")
    _run(
        [
            MELT,
            str(project),
            "-consumer",
            f"avformat:{temporary}",
            "vcodec=libx264",
            "crf=18",
            "preset=fast",
            "threads=2",
            "acodec=aac",
            "ab=192k",
            "pix_fmt=yuv420p",
            "movflags=+faststart",
        ]
    )
    temporary.replace(output)


def _gallery(
    source: Image.Image, generated: Image.Image, output: Path, label: str
) -> None:
    canvas = Image.new("RGB", (source.width * 2, source.height + 54), "#10151d")
    canvas.paste(source, (0, 54))
    canvas.paste(generated, (source.width, 54))
    draw = ImageDraw.Draw(canvas)
    draw.text((18, 18), "ORIGINAL", fill="white")
    draw.text((source.width + 18, 18), label.upper(), fill="white")
    canvas.save(output, quality=94)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--anchor", type=float, default=5.0)
    parser.add_argument("--style", choices=sorted(PROMPTS), default="armor")
    parser.add_argument(
        "--input-background",
        choices=("original", "neutral"),
        default="neutral",
        help="background presented to diffusion; neutral reduces booth-text rewriting",
    )
    parser.add_argument(
        "--strength",
        type=float,
        default=None,
        help=(
            "img2img strength; defaults to 0.35 for enhance and 0.65 for "
            "character styles"
        ),
    )
    parser.add_argument(
        "--identity-word",
        default="person",
        help="PhotoMaker identity noun, e.g. man, woman, child",
    )
    parser.add_argument(
        "--subject-description",
        default=None,
        help="visible identity cues, e.g. adult man with glasses and short dark hair",
    )
    parser.add_argument(
        "--crop",
        help="explicit x,y,w,h square crop; use this for profiles or crowded frames",
    )
    parser.add_argument("--frames", type=int, default=18)
    parser.add_argument("--model", default="SG161222/RealVisXL_V4.0")
    parser.add_argument(
        "--photomaker",
        type=Path,
        default=Path("/home/juan/models/photomaker-v1/photomaker-v1.bin"),
    )
    parser.add_argument(
        "--photomaker-source",
        type=Path,
        default=Path("/home/juan/repos/PhotoMaker/photomaker/model.py"),
    )
    parser.add_argument("--reference-backend", choices=("cpu", "ttnn"), default="cpu")
    parser.add_argument(
        "--skip-generation",
        action="store_true",
        help="reuse an existing raw-01.png in output/job",
    )
    args = parser.parse_args()
    if not args.source.is_file():
        parser.error(f"source does not exist: {args.source}")
    if not 9 <= args.frames <= 24:
        parser.error("--frames must be between 9 and 24")
    probe = probe_video(args.source)
    fps = probe.fps_num / probe.fps_den
    anchor_frame = max(0, min(probe.total_frames - 1, round(args.anchor * fps)))
    first = max(
        0, min(probe.total_frames - args.frames, anchor_frame - args.frames // 2)
    )
    args.output.mkdir(parents=True, exist_ok=True)
    sources = args.output / "sources"
    sources.mkdir(exist_ok=True)
    full = sources / "kai-01.png"
    crop = sources / "kai-crop-01.png"
    _extract(args.source, anchor_frame / fps, full)
    rgb = np.asarray(Image.open(full).convert("RGB"))
    if args.crop:
        try:
            x, y, w, h = (int(v) for v in args.crop.split(","))
        except ValueError:
            parser.error("--crop must be x,y,w,h")
        if w != h or min(x, y, w, h) < 0 or x + w > probe.width or y + h > probe.height:
            parser.error("--crop must be a nonnegative square inside the video")
    else:
        x, y, w, h = _face_crop(rgb, probe.width, probe.height)
    Image.fromarray(rgb[y : y + h, x : x + w]).resize(
        (1024, 1024), Image.Resampling.LANCZOS
    ).save(crop)
    prompt = PROMPTS[args.style]
    if args.subject_description:
        prompt += ", " + args.subject_description
    elif args.identity_word not in prompt.split():
        prompt += f", adult {args.identity_word}"
    strength = args.strength
    if strength is None:
        strength = 0.35 if args.style == "enhance" else 0.65
    if not 0.05 <= strength <= 0.95:
        parser.error("--strength must be between 0.05 and 0.95")
    jobs = [
        {
            "case": "kai",
            "id": f"kai-{args.style}",
            "style": args.style,
            "strength": strength,
            "prompt": prompt,
            "negative": NEGATIVE,
            "seed": 90210 + anchor_frame,
            "frames": 1,
            "input_background": args.input_background,
            "identity_word": args.identity_word,
            "reference_crop": None,
            "crop": [x, y, w, h],
            "start": args.anchor,
            "source": str(args.source),
        }
    ]
    (args.output / "jobs.json").write_text(json.dumps(jobs, indent=2) + "\n")
    # SegFormer expects the crop and writes a 1024px person mask next to it.
    mask = sources / "kai-crop-01-mask.png"
    if not mask.exists():
        _run(
            [
                sys.executable,
                str(Path(__file__).with_name("make_person_masks.py")),
                str(sources),
            ]
        )
    _refine_person_mask(crop, mask)
    job_root = args.output / jobs[0]["id"]
    raw = job_root / "raw-01.png"
    started = time.perf_counter()
    if not args.skip_generation or not raw.exists():
        _run(
            [
                sys.executable,
                str(Path(__file__).with_name("render_sample_batch.py")),
                str(args.output),
                "--model",
                args.model,
                "--photomaker",
                str(args.photomaker),
                "--photomaker-source",
                str(args.photomaker_source),
                "--reference-backend",
                args.reference_backend,
            ]
        )
    generated_face_count = _detected_face_count(raw)
    if generated_face_count > 1:
        raise ValueError(
            f"rejecting {raw}: detected {generated_face_count} faces; "
            "tighten the crop or identity prompt"
        )
    insert = args.output / "insert"
    propagation = make_insert(
        args.source,
        first,
        args.frames,
        anchor_frame,
        round(fps),
        [x, y, w, h],
        raw,
        mask,
        insert,
        mode="dissolve",
    )
    xml, total = build_project_xml(
        args.source,
        probe,
        [],
        None,
        None,
        (0, probe.total_frames),
        [],
        1.0,
        flash_enabled=False,
        output_fps=round(fps),
        output_width=probe.width,
        output_height=probe.height,
    )
    reveal = Reveal(first, first, args.frames, anchor_frame, "main")
    patched = add_reveals(xml, [(reveal, insert / "insert.mp4")])
    rendered = args.output / f"kai-{args.style}.mp4"
    _render_mlt(patched, args.output / f"kai-{args.style}.mlt", rendered)
    _gallery(
        Image.open(crop),
        Image.open(raw),
        args.output / f"kai-{args.style}-anchor.jpg",
        args.style,
    )
    manifest = {
        "source": str(args.source),
        "output": str(rendered),
        "style": args.style,
        "prompt": prompt,
        "negative": NEGATIVE,
        "identity_word": args.identity_word,
        "strength": jobs[0]["strength"],
        "anchor_seconds": anchor_frame / fps,
        "anchor_frame": anchor_frame,
        "reveal_first_frame": first,
        "reveal_frames": args.frames,
        "crop": [x, y, w, h],
        "model": args.model,
        "photomaker": str(args.photomaker),
        "input_background": args.input_background,
        "generated_face_count": generated_face_count,
        "propagation": propagation,
        "generation_and_render_seconds": time.perf_counter() - started,
        "audio_policy": "base audio is kept by the Shotcut/MLT project",
    }
    (args.output / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    print(json.dumps(manifest, indent=2), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
