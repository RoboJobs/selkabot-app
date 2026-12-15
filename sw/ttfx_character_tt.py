#!/usr/bin/env python3
"""Portrait character transitions on P100a using AnimeGANv3 and TT-XLA.

Run with /home/juan/.venvs/tt-xla-style/bin/python and
TT_METAL_ARCH_NAME=blackhole. Default: eight source frames at 12fps playback.
Use --crop X Y W H to give the face enough pixels. --composite restores the
edited crop with feathered edges; otherwise output is a portrait close-up.
Models: https://github.com/TachibanaYoshino/AnimeGANv3_Portrait_Inference
Upstream model license: noncommercial; commercial use requires authorization.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import time
import urllib.request
from pathlib import Path

MODELS = {
    "ghibli": "AnimeGANv3_large_Ghibli_c1_e299.onnx",
    "sketch": "AnimeGANv3_PortraitSketch_25.onnx",
}
BASE_URL = (
    "https://github.com/TachibanaYoshino/"
    "AnimeGANv3_Portrait_Inference/releases/download/1.0/"
)


def load_graph(style, size):
    """Convert NHWC reflection pads and fold shape calculations for TT-XLA."""
    import onnx
    from onnx import helper
    from onnx2torch import convert
    from onnxsim import simplify

    cache = Path.home() / ".cache/animeganv3"
    cache.mkdir(parents=True, exist_ok=True)
    source = cache / f"{style}.onnx"
    if not source.exists():
        temporary = source.with_suffix(".download")
        urllib.request.urlretrieve(BASE_URL + MODELS[style], temporary)
        temporary.replace(source)
    prepared = cache / f"{style}-{size}-tt-v1.onnx"
    if not prepared.exists():
        model = onnx.load(source)
        nodes = []
        for i, node in enumerate(model.graph.node):
            attrs = {a.name: helper.get_attribute_value(a) for a in node.attribute}
            pads = attrs.get("pads")
            # The original graph pads H/W in NHWC; PyTorch pads NCHW.
            if node.op_type == "Pad" and pads and pads[1] != 0:
                nodes.extend(
                    [
                        helper.make_node(
                            "Transpose",
                            [node.input[0]],
                            [f"tt_pad_in_{i}"],
                            perm=[0, 3, 1, 2],
                        ),
                        helper.make_node(
                            "Pad",
                            [f"tt_pad_in_{i}"],
                            [f"tt_pad_out_{i}"],
                            pads=[pads[j] for j in (0, 3, 1, 2, 4, 7, 5, 6)],
                            mode=attrs["mode"],
                        ),
                        helper.make_node(
                            "Transpose",
                            [f"tt_pad_out_{i}"],
                            [node.output[0]],
                            perm=[0, 2, 3, 1],
                        ),
                    ]
                )
            else:
                nodes.append(node)
        del model.graph.node[:]
        model.graph.node.extend(nodes)
        model = onnx.version_converter.convert_version(model, 13)
        model, valid = simplify(
            model,
            overwrite_input_shapes={model.graph.input[0].name: [1, size, size, 3]},
            check_n=0,
        )
        if not valid:
            raise RuntimeError("ONNX simplification failed")
        onnx.save(model, prepared)
    import torch
    import torch.nn.functional as functional
    from onnx import numpy_helper

    graph = onnx.load(prepared)
    initializers = {t.name: numpy_helper.to_array(t) for t in graph.graph.initializer}
    inferred = onnx.shape_inference.infer_shapes(graph)
    shapes = {
        v.name: tuple(d.dim_value for d in v.type.tensor_type.shape.dim)
        for v in list(inferred.graph.value_info) + list(inferred.graph.input)
    }
    converted = convert(graph)

    class FixedOperation(torch.nn.Module):
        def __init__(self, kind, values, mode="reflect"):
            super().__init__()
            self.kind, self.values, self.mode = kind, values, mode

        def forward(self, tensor, *unused):
            if self.kind == "Reshape":
                return tensor.reshape(self.values)
            if self.kind == "PadNHWC":
                return functional.pad(
                    tensor.permute(0, 3, 1, 2), self.values, mode=self.mode
                ).permute(0, 2, 3, 1)
            if self.kind == "Pad":
                return functional.pad(tensor, self.values, mode=self.mode)
            if self.mode == "bilinear":
                # Original ONNX Upsample uses asymmetric coordinates (x/2),
                # unlike PyTorch's half-pixel bilinear interpolation.
                assert self.values == (2.0, 2.0)
                right = torch.cat((tensor[..., 1:], tensor[..., -1:]), dim=-1)
                tensor = torch.stack((tensor, (tensor + right) * 0.5), dim=-1)
                tensor = tensor.flatten(-2)
                below = torch.cat((tensor[..., 1:, :], tensor[..., -1:, :]), dim=-2)
                return torch.stack((tensor, (tensor + below) * 0.5), dim=-2).flatten(
                    -3, -2
                )
            return functional.interpolate(
                tensor, scale_factor=self.values, mode=self.mode
            )

    for node in graph.graph.node:
        attrs = {a.name: helper.get_attribute_value(a) for a in node.attribute}
        if node.op_type == "Reshape":
            shape = tuple(int(v) for v in initializers[node.input[1]])
            converted.add_module(node.name, FixedOperation("Reshape", shape))
        elif node.op_type == "Pad":
            pads = initializers[node.input[1]].tolist()
            mode = attrs.get("mode", b"constant").decode()
            if pads[1] != 0:
                assert pads[0] == pads[3] == pads[4] == pads[7] == 0
                converted.add_module(
                    node.name,
                    FixedOperation(
                        "PadNHWC", (pads[2], pads[6], pads[1], pads[5]), mode
                    ),
                )
                continue
            assert pads[0] == pads[1] == pads[4] == pads[5] == 0
            converted.add_module(
                node.name,
                FixedOperation("Pad", (pads[3], pads[7], pads[2], pads[6]), mode),
            )
        elif node.op_type == "Resize":
            scales = tuple(float(v) for v in initializers[node.input[2]][2:])
            if not scales:
                target = initializers[node.input[3]][2:]
                source_shape = shapes[node.input[0]][2:]
                scales = tuple(float(a / b) for a, b in zip(target, source_shape))
            mode = attrs.get("mode", b"nearest").decode()
            if mode == "linear":
                mode = "bilinear"
            if mode not in ("nearest", "bilinear"):
                raise ValueError("Unsupported ONNX Resize mode")
            converted.add_module(node.name, FixedOperation("Resize", scales, mode))
    return converted


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--in", dest="source", type=Path, required=True)
    parser.add_argument("--out", dest="output", type=Path, required=True)
    parser.add_argument("--style", choices=MODELS, default="ghibli")
    parser.add_argument("--crop", type=int, nargs=4, metavar=("X", "Y", "W", "H"))
    parser.add_argument("--composite", action="store_true")
    parser.add_argument("--start", type=float, default=0.0)
    parser.add_argument("--max-frames", type=int, default=8)
    parser.add_argument(
        "--fps",
        type=float,
        default=12.0,
        help="output playback rate; source frames stay consecutive",
    )
    args = parser.parse_args()
    if args.source.resolve() == args.output.resolve():
        parser.error("input and output must differ")
    if not args.source.is_file():
        parser.error("input does not exist")
    if not 1 <= args.max_frames <= 9 or args.start < 0 or args.fps <= 0:
        parser.error("use 1–9 frames, nonnegative start, and positive fps")

    import tt_torch  # noqa: F401

    # isort: split
    import numpy as np
    import torch
    import torch_xla.core.xla_model as xm
    from PIL import Image, ImageOps, UnidentifiedImageError

    torch.set_num_threads(1)
    try:
        with Image.open(args.source) as image:
            still = ImageOps.exif_transpose(image).convert("RGB")
        width, height = still.size
    except UnidentifiedImageError:
        still = None
        data = subprocess.check_output(
            [
                "ffprobe",
                "-v",
                "error",
                "-select_streams",
                "v:0",
                "-show_entries",
                "stream=width,height",
                "-of",
                "json",
                str(args.source),
            ]
        )
        stream = json.loads(data)["streams"][0]
        width, height = stream["width"], stream["height"]
    x, y, w, h = args.crop or (0, 0, width, height)
    if min(x, y) < 0 or min(w, h) <= 0 or x + w > width or y + h > height:
        parser.error("crop must be inside the input frame")
    output_size = (width, height) if args.composite else (w, h)
    if still is None and any(v % 2 for v in output_size):
        parser.error("video output dimensions must be even")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    device = xm.xla_device()
    model = load_graph(args.style, 512).eval().to(torch.bfloat16)
    model = torch.compile(model, backend="tt").to(device)
    timings = []

    def transform(frame):
        crop = frame.crop((x, y, x + w, y + h))
        fitted = ImageOps.pad(crop, (512, 512), method=Image.Resampling.LANCZOS)
        pixels = np.asarray(fitted).astype(np.float32)[None] / 127.5 - 1
        started = time.perf_counter()
        tensor = torch.from_numpy(pixels).to(device, dtype=torch.bfloat16)
        with torch.no_grad():
            result = model(tensor)
            xm.mark_step()
            result = result.cpu()
            xm.mark_step()
        timings.append(time.perf_counter() - started)
        art = Image.fromarray(
            np.clip(
                (result[0].float().numpy() + 1) * 127.5,
                0,
                255,
            ).astype(np.uint8)
        )
        scale = min(512 / w, 512 / h)
        rw, rh = round(w * scale), round(h * scale)
        left, top = (512 - rw) // 2, (512 - rh) // 2
        art = art.crop((left, top, left + rw, top + rh)).resize(
            (w, h),
            Image.Resampling.LANCZOS,
        )
        if args.composite:
            yy, xx = np.mgrid[:h, :w]
            edge = np.minimum(np.minimum(xx, w - 1 - xx), np.minimum(yy, h - 1 - yy))
            alpha = Image.fromarray(
                (np.clip(edge / max(1, min(w, h) * 0.1), 0, 1) * 255).astype(np.uint8)
            )
            frame = frame.copy()
            frame.paste(art, (x, y), alpha)
            return frame
        return art

    if still is not None:
        transform(still).save(args.output)
    else:
        decode = subprocess.Popen(
            [
                "ffmpeg",
                "-v",
                "error",
                "-threads",
                "1",
                "-ss",
                str(args.start),
                "-i",
                str(args.source),
                "-frames:v",
                str(args.max_frames),
                "-f",
                "rawvideo",
                "-pix_fmt",
                "rgb24",
                "-",
            ],
            stdout=subprocess.PIPE,
        )
        encode = subprocess.Popen(
            [
                "ffmpeg",
                "-v",
                "error",
                "-y",
                "-f",
                "rawvideo",
                "-pix_fmt",
                "rgb24",
                "-s",
                f"{output_size[0]}x{output_size[1]}",
                "-r",
                str(args.fps),
                "-i",
                "-",
                "-an",
                "-c:v",
                "libx264",
                "-threads",
                "1",
                "-preset",
                "fast",
                "-crf",
                "17",
                "-pix_fmt",
                "yuv420p",
                str(args.output),
            ],
            stdin=subprocess.PIPE,
        )
        try:
            for i in range(args.max_frames):
                raw = decode.stdout.read(width * height * 3)
                if not raw:
                    break
                if len(raw) != width * height * 3:
                    raise RuntimeError("Incomplete decoded frame")
                frame = Image.frombytes("RGB", (width, height), raw)
                encode.stdin.write(transform(frame).tobytes())
                print(f"Frame {i + 1}: {timings[-1]:.3f}s", flush=True)
        finally:
            decode.stdout.close()
            decode.wait()
            encode.stdin.close()
            encode.wait()
        if decode.returncode or encode.returncode:
            raise RuntimeError("FFmpeg failed")
        if not timings:
            raise RuntimeError("No frames at the requested start time")
    import torch_xla.debug.metrics as metrics

    report = {
        "style": args.style,
        "backend": "TT-XLA/P100a",
        "crop": [x, y, w, h],
        "frames": len(timings),
        "inference_seconds": timings,
        "first_call_includes_compilation": True,
        "xla_aten_counters": {
            name: metrics.counter_value(name)
            for name in metrics.counter_names()
            if name.startswith("aten::")
        },
    }
    args.output.with_suffix(".timing.json").write_text(json.dumps(report, indent=2))
    print(json.dumps(report), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
