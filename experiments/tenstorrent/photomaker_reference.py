"""Experimental PhotoMaker V1 conditioning for native TTNN SDXL.

The reference encoder runs once per portrait on one CPU thread, and is cached.
SDXL text encoders, fused UNet, and VAE still execute on P100a. This is not an
all-accelerator PhotoMaker port. Upstream Apache-2.0 implementation is loaded from
an explicit local checkout, without importing the V2/InsightFace dependencies.
"""

import importlib.util
import time

import torch
from PIL import Image
from transformers import CLIPImageProcessor


class PhotoMakerReference:
    def __init__(self, pipeline, checkpoint, source, lora_scale=1.0, backend="cpu"):
        tick = time.perf_counter()
        state = torch.load(checkpoint, map_location="cpu", weights_only=True, mmap=True)
        spec = importlib.util.spec_from_file_location("photomaker_v1_model", source)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.encoder = module.PhotoMakerIDEncoder().eval().requires_grad_(False)
        self.encoder.load_state_dict(state["id_encoder"], strict=True)
        self.processor = CLIPImageProcessor()
        # Merge before native conversion, then remove adapter metadata because the
        # TTNN pipeline requires plain weights. No per-step host LoRA work remains.
        pipeline.load_lora_weights(state["lora_weights"], adapter_name="photomaker")
        pipeline.fuse_lora(adapter_names=["photomaker"], lora_scale=lora_scale)
        pipeline.unload_lora_weights()
        self.cache = {}
        self.backend = backend
        self.device = None
        self.tt_encoder = None
        self.metrics = {
            "load_fuse_seconds": time.perf_counter() - tick,
            "references": [],
        }

    @torch.inference_mode()
    def condition(self, embeddings, pipeline, job, source_path):
        reference = job.get("reference_image", str(source_path))
        box = job.get("reference_crop")
        key = (reference, tuple(box) if box else None)
        if key not in self.cache:
            image = Image.open(reference).convert("RGB")
            if box:
                image = image.crop(box)
            tick, cpu = time.perf_counter(), time.process_time()
            pixels = self.processor(images=image, return_tensors="pt").pixel_values
            if self.backend == "ttnn":
                if self.tt_encoder is None:
                    from tt_photomaker_vision import TtPhotoMakerVision

                    self.tt_encoder = TtPhotoMakerVision(self.device, self.encoder)
                identity = self.tt_encoder(pixels)
            else:
                shared = self.encoder.vision_model(pixels)[1]
                identity = torch.cat(
                    [
                        self.encoder.visual_projection(shared),
                        self.encoder.visual_projection_2(shared),
                    ],
                    dim=-1,
                ).reshape(1, 1, 1, 2048)
            self.cache[key] = identity
            self.metrics["references"].append(
                dict(
                    reference=reference,
                    crop=box,
                    backend=self.backend,
                    seconds=time.perf_counter() - tick,
                    cpu_seconds=time.process_time() - cpu,
                )
            )
        word = job["identity_word"]
        indices = []
        for tokenizer in (pipeline.tokenizer, pipeline.tokenizer_2):
            ids = tokenizer(job["prompt"], truncation=True, max_length=77).input_ids
            word_ids = tokenizer(word, add_special_tokens=False).input_ids
            if len(word_ids) != 1 or ids.count(word_ids[0]) != 1:
                raise ValueError(
                    f"Prompt must contain exactly one single-token {word!r}"
                )
            indices.append(ids.index(word_ids[0]))
        if indices[0] != indices[1]:
            raise ValueError(
                "PhotoMaker class-token positions differ between tokenizers"
            )
        conditioned = embeddings.clone()
        positive = conditioned[:, 1].clone()
        mask = torch.zeros(positive.shape[:2], dtype=torch.bool)
        mask[:, indices[0]] = True
        conditioned[:, 1] = self.encoder.fuse_module(positive, self.cache[key], mask)
        return conditioned
