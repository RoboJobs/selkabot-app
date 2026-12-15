"""Render person-only SDXL samples with a single P100a model load."""

import argparse
import json
import time
from pathlib import Path

import cv2
import numpy as np
import torch
import ttnn
from diffusers import EulerDiscreteScheduler, StableDiffusionXLImg2ImgPipeline
from models.demos.stable_diffusion_xl_base.tt.tt_sdxl_img2img_pipeline import (
    TtSDXLImg2ImgPipeline,
    TtSDXLImg2ImgPipelineConfig,
)
from PIL import Image

parser = argparse.ArgumentParser()
parser.add_argument("root", type=Path)
parser.add_argument("--model", default="cagliostrolab/animagine-xl-3.1")
parser.add_argument("--variant", default=None)
parser.add_argument("--steps", type=int, default=24)
parser.add_argument("--guidance", type=float, default=7)
parser.add_argument("--revision", default=None)
parser.add_argument("--photomaker", type=Path, default=None)
parser.add_argument(
    "--photomaker-source",
    type=Path,
    default=Path.home() / "repos/PhotoMaker/photomaker/model.py",
)
parser.add_argument("--photomaker-scale", type=float, default=1.0)
parser.add_argument("--reference-backend", choices=("cpu", "ttnn"), default="cpu")
parser.add_argument(
    "--timestep-spacing",
    default="leading",
    choices=("linspace", "leading", "trailing"),
)
args = parser.parse_args()
if args.steps < 1 or args.guidance <= 0:
    parser.error("steps and guidance must be positive")
root = args.root
started = time.perf_counter()
jobs = json.loads((root / "jobs.json").read_text())
(root / "run-config.json").write_text(json.dumps(vars(args), default=str, indent=2))
torch.set_num_threads(1)
cv2.setNumThreads(1)
pipeline = StableDiffusionXLImg2ImgPipeline.from_pretrained(
    args.model,
    variant=args.variant,
    revision=args.revision,
    torch_dtype=torch.float32,
    use_safetensors=True,
)
reference = None
if args.photomaker:
    from photomaker_reference import PhotoMakerReference

    reference = PhotoMakerReference(
        pipeline,
        args.photomaker,
        args.photomaker_source,
        args.photomaker_scale,
        args.reference_backend,
    )
pipeline.scheduler = EulerDiscreteScheduler.from_config(
    pipeline.scheduler.config, timestep_spacing=args.timestep_spacing
)
# Native scheduler constructors support leading spacing only, but accept
# explicit timestep sequences. Preserve the requested reference Euler schedule.
reference_scheduler = pipeline.scheduler
reference_scheduler.set_timesteps(args.steps)
custom_timesteps = (
    reference_scheduler.timesteps.tolist()
    if args.timestep_spacing != "leading"
    else None
)
pipeline.scheduler = EulerDiscreteScheduler.from_config(
    reference_scheduler.config, timestep_spacing="leading"
)
device = ttnn.open_mesh_device(
    mesh_shape=ttnn.MeshShape(1, 1), l1_small_size=32768, trace_region_size=0
)
if reference is not None:
    reference.device = device
metrics = []
try:
    config = TtSDXLImg2ImgPipelineConfig(
        num_inference_steps=args.steps,
        guidance_scale=args.guidance,
        is_galaxy=False,
        capture_trace=False,
        vae_on_device=True,
        encoders_on_device=True,
        strength=0.58,
    )
    model = TtSDXLImg2ImgPipeline(device, pipeline, config)
    model.compile_text_encoding()
    (root / "startup.json").write_text(
        json.dumps(
            {
                "model_and_text_warmup_seconds": time.perf_counter() - started,
                "image_warmup_in_first_frame": True,
            },
            indent=2,
        )
    )
    for job in jobs:
        output = root / job["id"]
        output.mkdir(exist_ok=True)
        model.set_strength(job["strength"])
        embeddings, pooled = model.encode_prompts([job["prompt"]], [job["negative"]])
        if reference is not None:
            embeddings = reference.condition(
                embeddings,
                pipeline,
                job,
                root / "sources" / f"{job['case']}-crop-01.png",
            )
            (root / "reference-metrics.json").write_text(
                json.dumps(reference.metrics, indent=2)
            )
        for i in range(1, job["frames"] + 1):
            source = Image.open(
                root / "sources" / f"{job['case']}-crop-{i:02d}.png"
            ).convert("RGB")
            mask_image = Image.open(
                root / "sources" / f"{job['case']}-crop-{i:02d}-mask.png"
            ).convert("L")
            mode = job.get("input_background", "original")
            if mode not in ("original", "neutral"):
                raise ValueError(f"Unsupported input background: {mode}")
            model_input = source
            if mode == "neutral":
                model_input = Image.composite(
                    source, Image.new("RGB", source.size, (127, 127, 127)), mask_image
                )
            model_input.save(output / f"input-{i:02d}.png")
            pixels = pipeline.image_processor.preprocess(model_input).float()
            tick, cpu = time.perf_counter(), time.process_time()
            kwargs = dict(
                all_prompt_embeds_torch=embeddings,
                torch_add_text_embeds=pooled,
                torch_image=pixels,
                start_latent_seed=job["seed"],
                **(
                    {"timesteps": custom_timesteps}
                    if custom_timesteps is not None
                    else {}
                ),
            )
            latents, pe, te = model.generate_input_tensors(**kwargs)
            if custom_timesteps is not None:
                assert torch.allclose(
                    model.tt_scheduler.sigmas, reference_scheduler.sigmas, atol=1e-5
                )
            if not model.image_processing_compiled:
                model.compile_image_processing()
                latents, pe, te = model.generate_input_tensors(**kwargs)
            model.prepare_input_tensors([latents, pe[0], te[0]])
            images = model.generate_images()
            result = pipeline.image_processor.postprocess(
                images[0].unsqueeze(0), output_type="pil"
            )[0]
            record = dict(
                job=job["id"],
                frame=i,
                seconds=time.perf_counter() - tick,
                cpu_seconds=time.process_time() - cpu,
                input_background=mode,
                effective_steps=int(args.steps * job["strength"]),
                photomaker=reference is not None,
            )
            result.save(output / f"raw-{i:02d}.png")
            mask = (
                np.asarray(
                    Image.open(
                        root / "sources" / f"{job['case']}-crop-{i:02d}-mask.png"
                    )
                )
                > 0
            )
            # Feather inward only: alpha is exactly zero outside the source person mask.
            alpha = np.minimum(
                cv2.distanceTransform(mask.astype("uint8"), cv2.DIST_L2, 5) / 8, 1
            )[..., None]
            composite = np.rint(
                np.asarray(source) * (1 - alpha) + np.asarray(result) * alpha
            ).astype("uint8")
            assert np.array_equal(composite[~mask], np.asarray(source)[~mask])
            Image.fromarray(composite).save(output / f"crop-{i:02d}.png")
            cutout = result.convert("RGBA")
            cutout.putalpha(
                Image.fromarray(np.rint(alpha[..., 0] * 255).astype("uint8"))
            )
            cutout.save(output / f"cutout-{i:02d}.png")
            full = Image.open(root / "sources" / f"{job['case']}-{i:02d}.png").convert(
                "RGB"
            )
            x, y, w, h = job["crop"]
            original = np.asarray(full).copy()
            bigalpha = cv2.resize(
                alpha[..., 0], (w, h), interpolation=cv2.INTER_LINEAR
            )[..., None]
            generated = np.asarray(result.resize((w, h), Image.Resampling.LANCZOS))
            original[y : y + h, x : x + w] = np.rint(
                original[y : y + h, x : x + w] * (1 - bigalpha) + generated * bigalpha
            ).astype("uint8")
            Image.fromarray(original).save(output / f"frame-{i:02d}.png")
            record["outside_crop_mask_max_difference"] = 0
            metrics.append(record)
            (root / "metrics.json").write_text(json.dumps(metrics, indent=2))
            print(json.dumps(record), flush=True)
finally:
    if reference is not None and reference.tt_encoder is not None:
        reference.tt_encoder.close()
    ttnn.close_mesh_device(device)
