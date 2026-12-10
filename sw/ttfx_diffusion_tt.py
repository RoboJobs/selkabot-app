#!/usr/bin/env python3
"""Short SDXL character transitions on a single P100a using native TTNN.

Use tt-metal/.venv with PYTHONPATH=/home/juan/repos/tt-metal and
TT_METAL_ARCH_NAME=blackhole. Text encoding, VAE encoding/decoding and denoising
run on the card. CPU handles loading weights, tokenization, scheduling and IO.
Default is four frames. First model preparation compiles many device kernels.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import time
from pathlib import Path

PRESETS = {
    "anime": (
        "1girl, solo, upper body, brown hair, smiling, looking at viewer, "
        "anime screencap, expressive eyes, beautiful detailed face, "
        "colorful festival background, masterpiece, best quality, very aesthetic"
    ),
    "hero": (
        "1girl, solo, upper body, brown hair, smiling, superhero, "
        "visible face, red cape, blue bodysuit, comic book illustration, "
        "dynamic lighting, masterpiece, best quality, very aesthetic"
    ),
    "fantasy": (
        "1girl, solo, upper body, brown hair, smiling, fantasy adventurer, "
        "intricate silver armor, glowing magical particles, elf ears, "
        "rpg character portrait, masterpiece, best quality, very aesthetic"
    ),
}
NEGATIVE = (
    "photo, realistic, lowres, blurry, bad anatomy, bad hands, text, error, "
    "extra fingers, worst quality, low quality, jpeg artifacts, watermark, "
    "helmet, face mask, covered face, duplicate face"
)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--in", dest="source", type=Path, required=True)
    parser.add_argument("--out", dest="output", type=Path, required=True)
    parser.add_argument("--model", default="cagliostrolab/animagine-xl-3.1")
    parser.add_argument("--variant", default=None)
    parser.add_argument("--preset", choices=(*PRESETS, "cycle"), default="anime")
    parser.add_argument("--prompt", help="override the preset; describe your subject")
    parser.add_argument("--negative-prompt", default=NEGATIVE)
    parser.add_argument("--crop", type=int, nargs=4, metavar=("X", "Y", "W", "H"))
    parser.add_argument("--start", type=float, default=0.0)
    parser.add_argument("--max-frames", type=int, default=4)
    parser.add_argument("--fps", type=float, default=12)
    parser.add_argument("--steps", type=int, default=24)
    parser.add_argument("--strength", type=float, default=0.7)
    parser.add_argument("--guidance", type=float, default=7)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()
    if not args.source.is_file() or args.source.resolve() == args.output.resolve():
        parser.error("provide an existing input and a different output")
    if not 1 <= args.max_frames <= 9:
        parser.error("use 1–9 frames")
    if not 0 < args.strength <= 1 or args.steps * args.strength < 1:
        parser.error("strength must be in (0, 1] and leave at least one denoising step")
    if args.start < 0 or args.fps <= 0:
        parser.error("start must be nonnegative and fps positive")

    import torch
    import ttnn
    from diffusers import EulerDiscreteScheduler, StableDiffusionXLImg2ImgPipeline
    from models.demos.stable_diffusion_xl_base.tt.tt_sdxl_img2img_pipeline import (
        TtSDXLImg2ImgPipeline,
        TtSDXLImg2ImgPipelineConfig,
    )
    from PIL import Image, ImageOps, UnidentifiedImageError

    torch.set_num_threads(1)
    try:
        with Image.open(args.source) as opened:
            frames = [ImageOps.exif_transpose(opened).convert("RGB")]
        video = False
    except UnidentifiedImageError:
        video = True
        data = json.loads(
            subprocess.check_output(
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
        )["streams"][0]
        width, height = data["width"], data["height"]
        raw = subprocess.check_output(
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
            ]
        )
        stride = width * height * 3
        frames = [
            Image.frombytes("RGB", (width, height), raw[i : i + stride])
            for i in range(0, len(raw), stride)
        ]
        del raw
    if not frames:
        parser.error("no frames at the requested start time")
    if args.crop:
        x, y, w, h = args.crop
        width, height = frames[0].size
        if min(x, y) < 0 or min(w, h) <= 0 or x + w > width or y + h > height:
            parser.error("crop must be inside the image")
        frames = [frame.crop((x, y, x + w, y + h)) for frame in frames]
    # A square character insert is intentional: fit a portrait, never stretch it.
    frames = [
        ImageOps.fit(frame, (1024, 1024), method=Image.Resampling.LANCZOS)
        for frame in frames
    ]
    args.output.parent.mkdir(parents=True, exist_ok=True)
    started = time.perf_counter()
    pipeline = StableDiffusionXLImg2ImgPipeline.from_pretrained(
        args.model,
        variant=args.variant,
        torch_dtype=torch.float32,
        use_safetensors=True,
    )
    pipeline.scheduler = EulerDiscreteScheduler.from_config(pipeline.scheduler.config)
    device = ttnn.open_mesh_device(
        mesh_shape=ttnn.MeshShape(1, 1),
        l1_small_size=32768,
        trace_region_size=0,
    )
    results, timings, cpu_timings = [], [], []
    styles = list(PRESETS) if args.preset == "cycle" else [args.preset]
    prompts = [
        args.prompt or PRESETS[styles[i % len(styles)]] for i in range(len(frames))
    ]
    try:
        config = TtSDXLImg2ImgPipelineConfig(
            num_inference_steps=args.steps,
            guidance_scale=args.guidance,
            is_galaxy=False,
            capture_trace=False,
            vae_on_device=True,
            encoders_on_device=True,
            strength=args.strength,
        )
        model = TtSDXLImg2ImgPipeline(device, pipeline, config)
        model.compile_text_encoding()
        embeddings, pooled = model.encode_prompts(
            [prompts[0]],
            [args.negative_prompt],
        )
        for index, frame in enumerate(frames):
            tick = time.perf_counter()
            cpu_tick = time.process_time()
            if index and prompts[index] != prompts[index - 1]:
                embeddings, pooled = model.encode_prompts(
                    [prompts[index]],
                    [args.negative_prompt],
                )
            pixels = pipeline.image_processor.preprocess(frame).float()
            latents, prompt_embeds, text_embeds = model.generate_input_tensors(
                all_prompt_embeds_torch=embeddings,
                torch_add_text_embeds=pooled,
                torch_image=pixels,
                start_latent_seed=args.seed,
            )
            if not model.image_processing_compiled:
                model.compile_image_processing()
                # Warmup advances the scheduler and writes latent buffers. Restore
                # the original noisy image and img2img timestep count afterward.
                latents, prompt_embeds, text_embeds = model.generate_input_tensors(
                    all_prompt_embeds_torch=embeddings,
                    torch_add_text_embeds=pooled,
                    torch_image=pixels,
                    start_latent_seed=args.seed,
                )
            model.prepare_input_tensors([latents, prompt_embeds[0], text_embeds[0]])
            images = model.generate_images()
            results.append(
                pipeline.image_processor.postprocess(
                    images[0].unsqueeze(0),
                    output_type="pil",
                )[0]
            )
            timings.append(time.perf_counter() - tick)
            cpu_timings.append(time.process_time() - cpu_tick)
            # Save each frame as soon as it is produced, including during video runs.
            frame_path = args.output.with_name(f"{args.output.stem}-{index:02d}.png")
            results[-1].save(frame_path)
            print(f"Frame {index + 1}: {timings[-1]:.3f}s -> {frame_path}", flush=True)
    finally:
        ttnn.close_mesh_device(device)
    if video:
        subprocess.run(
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
                "1024x1024",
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
            input=b"".join(frame.tobytes() for frame in results),
            check=True,
        )
    else:
        results[0].save(args.output)
    report = {
        "model": args.model,
        "preset": args.preset,
        "prompts": prompts,
        "seed": args.seed,
        "strength": args.strength,
        "steps": args.steps,
        "backend": "native TTNN/P100a",
        "frames": len(results),
        "frame_seconds": timings,
        "host_process_cpu_seconds": cpu_timings,
        "total_seconds": time.perf_counter() - started,
        "first_frame_includes_compilation": True,
    }
    args.output.with_suffix(".timing.json").write_text(json.dumps(report, indent=2))
    print(json.dumps(report), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
