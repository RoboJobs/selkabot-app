#!/usr/bin/env python3
"""Painterly photo/video stylization on a Tenstorrent Blackhole card.

The four pretrained styles come from PyTorch's Fast Neural Style example:
``mosaic``, ``candy``, ``rain_princess``, and ``udnie``. Inference runs through
TT-XLA on the P100a; the CPU handles resizing and video decode/encode.

Activate the isolated TT-XLA environment and run from the Photobot repository::

    TT_METAL_ARCH_NAME=blackhole \
      /home/juan/.venvs/tt-xla-style/bin/python -m sw.ttfx_faststyle_tt \
      --in portrait.jpg --out portrait-mosaic.png --style mosaic --size 1024

For video, use ``--size 512`` for the quicker option. The 1024px mode fits the
P100a for stills and gives more detail. First-run graph compilation takes tens
of seconds; later frames in the same process were measured at 0.31s (512px) and
1.15s (1024px). A generated MP4 is standard H.264 and can go straight into
Photobot's Shotcut/MLT render pipeline.

Model architecture and sample checkpoints: https://github.com/pytorch/examples/tree/main/fast_neural_style
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import time
import urllib.request
import zipfile
from pathlib import Path

STYLES = ("mosaic", "candy", "rain_princess", "udnie")
WEIGHTS_URL = "https://www.dropbox.com/s/lrvwfehqdcxoza8/saved_models.zip?dl=1"


def checkpoints() -> Path:
    cache = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache"))
    model_dir = cache / "pytorch-fast-style" / "saved_models"
    required = [model_dir / f"{style}.pth" for style in STYLES]
    if not all(path.is_file() for path in required):
        model_dir.parent.mkdir(parents=True, exist_ok=True)
        archive = model_dir.parent / "saved_models.zip"
        if not archive.is_file():
            print("Downloading PyTorch example style weights (27 MB)...", flush=True)
            urllib.request.urlretrieve(WEIGHTS_URL, archive)
        with zipfile.ZipFile(archive) as zipped:
            for style in STYLES:
                member = f"saved_models/{style}.pth"
                target = model_dir / f"{style}.pth"
                if not target.is_file():
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(zipped.read(member))
    return model_dir


def build_model(torch):
    """Fast Neural Style TransformerNet (PyTorch examples, MIT licensed)."""
    nn = torch.nn

    class ConvLayer(nn.Module):
        def __init__(self, in_channels, out_channels, kernel_size, stride):
            super().__init__()
            self.reflection_pad = nn.ReflectionPad2d(kernel_size // 2)
            self.conv2d = nn.Conv2d(in_channels, out_channels, kernel_size, stride)

        def forward(self, x):
            return self.conv2d(self.reflection_pad(x))

    class ResidualBlock(nn.Module):
        def __init__(self, channels):
            super().__init__()
            self.conv1 = ConvLayer(channels, channels, 3, 1)
            self.in1 = nn.InstanceNorm2d(channels, affine=True)
            self.conv2 = ConvLayer(channels, channels, 3, 1)
            self.in2 = nn.InstanceNorm2d(channels, affine=True)
            self.relu = nn.ReLU()

        def forward(self, x):
            y = self.relu(self.in1(self.conv1(x)))
            return self.in2(self.conv2(y)) + x

    class UpsampleConvLayer(nn.Module):
        def __init__(
            self, in_channels, out_channels, kernel_size, stride, upsample=None
        ):
            super().__init__()
            self.upsample = upsample
            self.reflection_pad = nn.ReflectionPad2d(kernel_size // 2)
            self.conv2d = nn.Conv2d(in_channels, out_channels, kernel_size, stride)

        def forward(self, x):
            if self.upsample:
                x = torch.nn.functional.interpolate(
                    x, mode="nearest", scale_factor=self.upsample
                )
            return self.conv2d(self.reflection_pad(x))

    class TransformerNet(nn.Module):
        def __init__(self):
            super().__init__()
            self.conv1 = ConvLayer(3, 32, 9, 1)
            self.in1 = nn.InstanceNorm2d(32, affine=True)
            self.conv2 = ConvLayer(32, 64, 3, 2)
            self.in2 = nn.InstanceNorm2d(64, affine=True)
            self.conv3 = ConvLayer(64, 128, 3, 2)
            self.in3 = nn.InstanceNorm2d(128, affine=True)
            self.res1 = ResidualBlock(128)
            self.res2 = ResidualBlock(128)
            self.res3 = ResidualBlock(128)
            self.res4 = ResidualBlock(128)
            self.res5 = ResidualBlock(128)
            self.deconv1 = UpsampleConvLayer(128, 64, 3, 1, 2)
            self.in4 = nn.InstanceNorm2d(64, affine=True)
            self.deconv2 = UpsampleConvLayer(64, 32, 3, 1, 2)
            self.in5 = nn.InstanceNorm2d(32, affine=True)
            self.deconv3 = ConvLayer(32, 3, 9, 1)
            self.relu = nn.ReLU()

        def forward(self, x):
            x = self.relu(self.in1(self.conv1(x)))
            x = self.relu(self.in2(self.conv2(x)))
            x = self.relu(self.in3(self.conv3(x)))
            x = self.res1(x)
            x = self.res2(x)
            x = self.res3(x)
            x = self.res4(x)
            x = self.res5(x)
            x = self.relu(self.in4(self.deconv1(x)))
            x = self.relu(self.in5(self.deconv2(x)))
            return self.deconv3(x)

    return TransformerNet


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
    numerator, denominator = (int(v) for v in stream["r_frame_rate"].split("/"))
    return int(stream["width"]), int(stream["height"]), numerator / denominator


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--in", dest="source", type=Path, required=True)
    parser.add_argument("--out", dest="output", type=Path, required=True)
    parser.add_argument("--style", choices=STYLES, default="mosaic")
    parser.add_argument(
        "--size",
        type=int,
        choices=(512, 1024),
        default=1024,
        help="model input width/height; 1024 is sharper, 512 is faster",
    )
    parser.add_argument(
        "--max-frames",
        type=int,
        default=0,
        help="optional smaller frame cap; videos are limited to the first second",
    )
    parser.add_argument("--keep-audio", action="store_true")
    args = parser.parse_args()

    source, output = args.source.resolve(), args.output.resolve()
    if source == output:
        parser.error("input and output must be different files")
    if not source.is_file():
        parser.error(f"input not found: {source}")
    if args.max_frames < 0:
        parser.error("--max-frames must be nonnegative")
    if args.keep_audio and args.max_frames:
        parser.error("--keep-audio cannot be combined with --max-frames")

    # Load TT-XLA before torch so the Tenstorrent PJRT plugin is registered.
    import tt_torch  # noqa: F401

    # isort: split
    import numpy as np
    import torch
    import torch_xla.core.xla_model as xm
    from PIL import Image, ImageOps, UnidentifiedImageError

    torch.set_num_threads(1)
    checkpoint_dir = checkpoints()
    state = torch.load(
        checkpoint_dir / f"{args.style}.pth", map_location="cpu", weights_only=True
    )
    # Old PyTorch example checkpoints include unused InstanceNorm running stats.
    for key in list(state):
        if key.endswith(".running_mean") or key.endswith(".running_var"):
            del state[key]
    model = build_model(torch)().eval()
    model.load_state_dict(state)
    model.to(torch.bfloat16)
    device = xm.xla_device()
    model = torch.compile(model, backend="tt").to(device)

    def transform(rgb: np.ndarray) -> np.ndarray:
        height, width = rgb.shape[:2]
        scale = min(args.size / width, args.size / height)
        resized_w, resized_h = (
            max(1, round(width * scale)),
            max(1, round(height * scale)),
        )
        resized = Image.fromarray(rgb).resize(
            (resized_w, resized_h), Image.Resampling.LANCZOS
        )
        left, top = (args.size - resized_w) // 2, (args.size - resized_h) // 2
        canvas = Image.new("RGB", (args.size, args.size), (127, 127, 127))
        canvas.paste(resized, (left, top))
        pixels = np.asarray(canvas, dtype=np.float32).transpose(2, 0, 1)[None]
        tensor = torch.from_numpy(pixels).to(dtype=torch.bfloat16, device=device)
        with torch.no_grad():
            result = model(tensor)
            xm.mark_step()
            result = result.cpu()
            xm.mark_step()
        art = np.clip(result[0].float().numpy().transpose(1, 2, 0), 0, 255).astype(
            np.uint8
        )
        art = np.asarray(
            Image.fromarray(art).crop((left, top, left + resized_w, top + resized_h))
        )
        return np.asarray(
            Image.fromarray(art).resize((width, height), Image.Resampling.LANCZOS)
        )

    try:
        with Image.open(source) as still:
            rgb = np.asarray(ImageOps.exif_transpose(still).convert("RGB"))
    except (UnidentifiedImageError, OSError):
        rgb = None
    if rgb is not None:
        output.parent.mkdir(parents=True, exist_ok=True)
        started = time.perf_counter()
        Image.fromarray(transform(rgb)).save(output)
        print(
            f"P100a fast neural style {args.style} {args.size}px: {output}; "
            f"{time.perf_counter() - started:.2f}s including first-call compile"
        )
        return 0

    output.parent.mkdir(parents=True, exist_ok=True)
    width, height, fps = probe(source)
    # Limit inference as well as the encoded output to a one-second preview.
    frame_limit = max(1, round(fps))
    if args.max_frames:
        frame_limit = min(frame_limit, args.max_frames)
    frame_bytes = width * height * 3
    decode_cmd = ["ffmpeg", "-v", "error", "-threads", "1", "-i", str(source)]
    decode_cmd += ["-t", "1", "-frames:v", str(frame_limit)]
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
    encode_cmd += ["-t", "1", "-frames:v", str(frame_limit)]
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
    elapsed_first = None
    started = time.perf_counter()
    try:
        while count < frame_limit:
            raw = decoder.stdout.read(frame_bytes)
            if len(raw) != frame_bytes:
                break
            frame = np.frombuffer(raw, dtype=np.uint8).reshape(height, width, 3)
            frame_start = time.perf_counter()
            encoder.stdin.write(transform(frame).tobytes())
            if count == 0:
                elapsed_first = time.perf_counter() - frame_start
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
        f"P100a fast neural style {args.style} {args.size}px: "
        f"{count} frames -> {output}; "
        f"first frame {elapsed_first:.2f}s (includes any graph compilation), "
        f"overall {count / elapsed:.2f} fps"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
