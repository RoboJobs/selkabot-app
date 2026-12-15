#!/usr/bin/env python3
"""AnimeGANv2 photo-to-art stylization on a Tenstorrent Blackhole card.

Requires the isolated TT-XLA environment (``pjrt-plugin-tt``), the model zoo's
SFPI toolchain, and ffmpeg for video inputs. Run from the Photobot repository:

    TT_METAL_ARCH_NAME=blackhole \
      /home/juan/.venvs/tt-xla-style/bin/python -m sw.ttfx_animegan_tt \
      --in input.mp4 --out illustrated.mp4 --style paprika

``paprika`` produces a colorful animated-film look. ``face_paint_512_v2``
produces a softer painterly portrait look. Neural stylization runs on the P100a;
CPU work is limited to video decode/encode and resizing. The model accepts a
512x512 input here, with aspect-preserving padding before inference.

The first cold compile is slow (about 90 seconds in the bring-up run); the
compiled graph is cached. At 512px, steady inference was about 0.7 seconds per
frame on this P100a. For a still image this is interactive; full-motion video
will render more slowly than real time.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import time
from pathlib import Path

STYLES = ("paprika", "face_paint_512_v2", "face_paint_512_v1", "celeba_distill")
MODEL_SIZE = 512


def probe(path: Path) -> tuple[int, int, float]:
    result = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-show_entries",
            "stream=width,height,r_frame_rate",
            "-of",
            "json",
            str(path),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    stream = json.loads(result.stdout)["streams"][0]
    numerator, denominator = (int(value) for value in stream["r_frame_rate"].split("/"))
    return int(stream["width"]), int(stream["height"]), numerator / denominator


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--in", dest="source", type=Path, required=True)
    parser.add_argument("--out", dest="output", type=Path, required=True)
    parser.add_argument("--style", choices=STYLES, default="paprika")
    parser.add_argument("--max-frames", type=int, default=0)
    parser.add_argument("--keep-audio", action="store_true")
    args = parser.parse_args()

    source, output = args.source.resolve(), args.output.resolve()
    if source == output:
        parser.error("input and output must be different files")
    if not source.is_file():
        parser.error(f"input not found: {source}")
    if args.max_frames < 0:
        parser.error("--max-frames must be nonnegative")

    # Import the Tenstorrent backend before torch, as required by TT-XLA.
    import tt_torch  # noqa: F401

    # isort: split
    import numpy as np
    import torch
    import torch_xla.core.xla_model as xm
    from PIL import Image, UnidentifiedImageError

    torch.set_num_threads(1)

    weights = (
        torch.hub.load(
            "bryandlee/animegan2-pytorch:main",
            "generator",
            pretrained=args.style,
            trust_repo=True,
        )
        .eval()
        .to(torch.bfloat16)
    )
    device = xm.xla_device()
    stylize = torch.compile(weights, backend="tt").to(device)

    def transform(rgb: np.ndarray) -> np.ndarray:
        height, width = rgb.shape[:2]
        scale = min(MODEL_SIZE / width, MODEL_SIZE / height)
        resized_w = max(1, round(width * scale))
        resized_h = max(1, round(height * scale))
        resized = Image.fromarray(rgb).resize(
            (resized_w, resized_h),
            Image.Resampling.LANCZOS,
        )
        left = (MODEL_SIZE - resized_w) // 2
        top = (MODEL_SIZE - resized_h) // 2
        canvas = Image.new("RGB", (MODEL_SIZE, MODEL_SIZE), (127, 127, 127))
        canvas.paste(resized, (left, top))
        pixels = np.asarray(canvas, dtype=np.float32) / 127.5 - 1.0
        tensor = torch.from_numpy(pixels.transpose(2, 0, 1).copy())
        tensor = tensor.unsqueeze(0).to(dtype=torch.bfloat16, device=device)
        with torch.no_grad():
            result = stylize(tensor)
            xm.mark_step()
            result = result.cpu()
            xm.mark_step()
        art = (result[0].float().numpy().transpose(1, 2, 0) + 1.0) * 127.5
        art = np.clip(art, 0, 255).astype(np.uint8)
        art = np.asarray(
            Image.fromarray(art).crop(
                (left, top, left + resized_w, top + resized_h),
            )
        )
        return np.asarray(
            Image.fromarray(art).resize(
                (width, height),
                Image.Resampling.LANCZOS,
            )
        )

    # Try a still first; PIL cleanly rejects video containers.
    try:
        with Image.open(source) as still:
            rgb = np.asarray(still.convert("RGB"))
    except (UnidentifiedImageError, OSError):
        rgb = None
    if rgb is not None:
        started = time.perf_counter()
        edited = transform(rgb)
        output.parent.mkdir(parents=True, exist_ok=True)
        Image.fromarray(edited).save(output)
        print(
            f"P100a AnimeGANv2 {args.style}: {output} "
            f"({time.perf_counter() - started:.2f}s including first-call compile)"
        )
        return 0

    if args.keep_audio and args.max_frames:
        parser.error("--keep-audio cannot be combined with --max-frames")
    output.parent.mkdir(parents=True, exist_ok=True)
    width, height, fps = probe(source)
    frame_bytes = width * height * 3
    decode_cmd = ["ffmpeg", "-v", "error", "-threads", "1", "-i", str(source)]
    if args.max_frames:
        decode_cmd += ["-frames:v", str(args.max_frames)]
    decode_cmd += ["-f", "rawvideo", "-pix_fmt", "rgb24", "-"]
    decoder = subprocess.Popen(decode_cmd, stdout=subprocess.PIPE)
    assert decoder.stdout is not None

    encode_cmd = [
        "ffmpeg",
        "-v",
        "error",
        "-y",
        "-threads:v",
        "1",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "rgb24",
        "-s",
        f"{width}x{height}",
        "-r",
        f"{fps:.8f}",
        "-i",
        "-",
    ]
    if args.keep_audio:
        encode_cmd += [
            "-i",
            str(source),
            "-map",
            "0:v:0",
            "-map",
            "1:a?",
            "-c:a",
            "copy",
            "-shortest",
        ]
    if args.max_frames:
        encode_cmd += ["-frames:v", str(args.max_frames)]
    encode_cmd += [
        "-c:v",
        "libx264",
        "-threads",
        "1",
        "-preset",
        "ultrafast",
        "-crf",
        "18",
        "-pix_fmt",
        "yuv420p",
        str(output),
    ]
    encoder = subprocess.Popen(encode_cmd, stdin=subprocess.PIPE)
    assert encoder.stdin is not None

    count = 0
    started = time.perf_counter()
    try:
        while not args.max_frames or count < args.max_frames:
            raw = decoder.stdout.read(frame_bytes)
            if len(raw) != frame_bytes:
                break
            frame = np.frombuffer(raw, dtype=np.uint8).reshape(height, width, 3)
            encoder.stdin.write(transform(frame).tobytes())
            count += 1
            if count % 30 == 0:
                print(
                    f"{count} frames, "
                    f"{count / (time.perf_counter() - started):.2f} fps",
                    flush=True,
                )
    finally:
        decoder.stdout.close()
        decoder.wait()
        encoder.stdin.close()
        encoder_rc = encoder.wait()

    if encoder_rc:
        raise subprocess.CalledProcessError(encoder_rc, encode_cmd)
    if decoder.returncode:
        raise subprocess.CalledProcessError(decoder.returncode, decode_cmd)
    if count == 0:
        raise RuntimeError("input video contained no complete frames")
    elapsed = time.perf_counter() - started
    print(
        f"P100a AnimeGANv2 {args.style}: {count} frames -> {output}; "
        f"{count / elapsed:.2f} fps after model initialization"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
