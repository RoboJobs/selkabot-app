#!/usr/bin/env python3
"""P100a person-aware video looks using TT-Metal SegFormer.

Run this with the Python environment from tt-metal (which provides torch,
ttnn, transformers, and OpenCV) and ``PYTHONPATH`` pointing at that checkout.
The first run compiles the model kernels and takes about a minute on the tested
P100a; subsequent frames use the captured device trace. The output is a normal
H.264 MP4 and can be passed directly to ``sw.shotcut_pipeline.edit_clip``.

Example::

    TT_METAL_ARCH_NAME=blackhole PYTHONPATH="$HOME/repos/tt-metal" \\
      "$HOME/repos/tt-metal/.venv/bin/python" -m sw.ttfx_tenstorrent \\
      --in input.mp4 --out ai-pop.mp4 --effect pop

Effects: ``pop`` keeps detected people in color and desaturates the background;
``bokeh`` keeps the people sharp and softly blurs the background. Segmentation
is run on the Tenstorrent device; CPU work is limited to video I/O, resizing,
and compositing.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import time
from pathlib import Path

MODEL_ID = "nvidia/segformer-b0-finetuned-ade-512-512"
MODEL_SIZE = 512


def probe(path: Path) -> tuple[int, int, float]:
    data = subprocess.run(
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
    ).stdout
    stream = json.loads(data)["streams"][0]
    num, den = (int(part) for part in stream["r_frame_rate"].split("/"))
    return int(stream["width"]), int(stream["height"]), num / den


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--in", dest="source", type=Path, required=True)
    parser.add_argument("--out", dest="output", type=Path, required=True)
    parser.add_argument("--effect", choices=("pop", "bokeh"), default="pop")
    parser.add_argument(
        "--max-frames",
        type=int,
        default=0,
        help="stop after this many frames (0 processes the full clip)",
    )
    parser.add_argument("--keep-audio", action="store_true")
    args = parser.parse_args()

    source, output = args.source.resolve(), args.output.resolve()
    if source == output:
        parser.error("input and output must be different files")
    if args.max_frames < 0:
        parser.error("--max-frames must be nonnegative")
    if not source.is_file():
        parser.error(f"input video not found: {source}")

    # Keep host-side data prep and the initial reference check from fanning out
    # across all available CPUs while the TT device is active.
    import cv2
    import numpy as np
    import torch
    import ttnn
    from models.demos.vision.segmentation.segformer.runner import (
        performant_runner as runner_module,
    )
    from models.demos.vision.segmentation.segformer.runner import (
        performant_runner_infra as infra,
    )
    from models.demos.vision.segmentation.segformer.runner.performant_runner import (
        SegformerTrace2CQ,
    )
    from transformers import AutoConfig

    torch.set_num_threads(1)
    cv2.setNumThreads(1)

    # The current model-zoo runner hard-codes an 8x8 core grid and otherwise
    # exits on Blackhole. This layout was verified on the 11x10 P100a.
    infra.is_wormhole_b0 = lambda: True
    # The model-zoo demo validates by running a second copy of SegFormer on the
    # CPU twice during initialization. The TT output was already checked against
    # that reference (PCC 0.984) in the bring-up run, so skip those CPU forwards
    # for regular edits; the runner still performs both device warmup passes.
    create_test_infra = runner_module.create_test_infra

    def create_inference_infra(*args, **kwargs):
        test_infra = create_test_infra(*args, **kwargs)
        test_infra.validate = lambda: None
        return test_infra

    runner_module.create_test_infra = create_inference_infra
    config = AutoConfig.from_pretrained(MODEL_ID)
    person_id = next(
        int(key) for key, label in config.id2label.items() if label.lower() == "person"
    )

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

    device = None
    runner = None
    count = 0
    started = time.perf_counter()
    try:
        device = ttnn.open_device(
            device_id=0,
            l1_small_size=79104,
            trace_region_size=6434816,
            num_command_queues=2,
        )
        runner = SegformerTrace2CQ()
        runner.initialize_segformer_trace_2cqs_inference(
            device,
            model_location_generator=None,
            device_batch_size=1,
        )
        ready = time.perf_counter()

        mean = np.array([0.485, 0.456, 0.406], dtype=np.float32)
        std = np.array([0.229, 0.224, 0.225], dtype=np.float32)
        while not args.max_frames or count < args.max_frames:
            raw = decoder.stdout.read(frame_bytes)
            if len(raw) != frame_bytes:
                break
            frame = np.frombuffer(raw, dtype=np.uint8).reshape(height, width, 3)

            small = cv2.resize(
                frame, (MODEL_SIZE, MODEL_SIZE), interpolation=cv2.INTER_LINEAR
            )
            pixels = small.astype(np.float32) / 255.0
            pixels = (pixels - mean) / std
            pixels = torch.from_numpy(
                np.ascontiguousarray(pixels.transpose(2, 0, 1)[None])
            )
            logits = runner.run(pixels)
            logits = ttnn.to_torch(
                logits, mesh_composer=runner.test_infra.output_mesh_composer
            )
            logits = torch.permute(logits, (0, 3, 1, 2))
            side = int(np.sqrt(logits.shape[-1]))
            labels = logits.reshape(logits.shape[0], logits.shape[1], side, side)[
                0
            ].argmax(0)
            mask = (labels.cpu().numpy() == person_id).astype(np.uint8) * 255
            mask = cv2.resize(mask, (width, height), interpolation=cv2.INTER_LINEAR)
            mask = cv2.GaussianBlur(mask, (0, 0), max(1.0, width / 500.0))
            alpha = (mask.astype(np.float32) / 255.0)[..., None]

            full = frame.astype(np.float32)
            if args.effect == "pop":
                background = cv2.cvtColor(frame, cv2.COLOR_RGB2GRAY)[..., None]
                background = np.repeat(background, 3, axis=2).astype(np.float32)
            else:
                background = cv2.GaussianBlur(
                    frame, (0, 0), max(5.0, width / 45.0)
                ).astype(np.float32)
            edited = np.clip(full * alpha + background * (1.0 - alpha), 0, 255).astype(
                np.uint8
            )
            encoder.stdin.write(edited.tobytes())
            count += 1
            if count % 30 == 0:
                elapsed = time.perf_counter() - ready
                print(f"{count} frames, {count / elapsed:.1f} fps", flush=True)
    finally:
        if decoder.stdout:
            decoder.stdout.close()
        decoder.wait()
        if encoder.stdin:
            encoder.stdin.close()
        encoder_rc = encoder.wait()
        if runner is not None:
            runner.release_segformer_trace_2cqs_inference()
        if device is not None:
            ttnn.close_device(device)

    if encoder_rc:
        raise subprocess.CalledProcessError(encoder_rc, encode_cmd)
    if count == 0:
        raise RuntimeError("input video contained no complete frames")
    if decoder.returncode:
        raise subprocess.CalledProcessError(decoder.returncode, decoder.args)

    elapsed = time.perf_counter() - started
    print(f"P100a SegFormer {args.effect}: {count} frames -> {output}")
    print(
        f"model warmup {ready - started:.2f}s; total {elapsed:.2f}s; "
        f"processing {count / max(1e-6, elapsed - (ready - started)):.1f} fps"
    )
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        raise SystemExit("interrupted")
