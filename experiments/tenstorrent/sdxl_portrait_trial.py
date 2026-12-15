import time

import torch
import ttnn
from diffusers import StableDiffusionXLImg2ImgPipeline
from models.demos.stable_diffusion_xl_base.tt.tt_sdxl_img2img_pipeline import (
    TtSDXLImg2ImgPipeline,
    TtSDXLImg2ImgPipelineConfig,
)
from PIL import Image

torch.set_num_threads(1)
t = torch.get_num_threads()
print("CPU threads", t, flush=True)
start = time.time()
p = StableDiffusionXLImg2ImgPipeline.from_pretrained(
    "stabilityai/stable-diffusion-xl-refiner-1.0",
    variant="fp16",
    torch_dtype=torch.float32,
    local_files_only=True,
    use_safetensors=True,
)
print("weights loaded", time.time() - start, flush=True)
d = ttnn.open_mesh_device(
    mesh_shape=ttnn.MeshShape(1, 1), l1_small_size=32768, trace_region_size=0
)
try:
    config = TtSDXLImg2ImgPipelineConfig(
        num_inference_steps=12,
        guidance_scale=6.0,
        is_galaxy=False,
        capture_trace=False,
        vae_on_device=True,
        encoders_on_device=True,
        strength=0.65,
    )
    model = TtSDXLImg2ImgPipeline(d, p, config)
    print("TT pipeline created", time.time() - start, flush=True)
    model.compile_text_encoding()
    prompt = [
        "animated fantasy heroine, hand painted anime film character, "
        "expressive eyes, elegant ink outlines, vivid colors, "
        "detailed face, illustration"
    ]
    embeds, pooled = model.encode_prompts(
        prompt, ["photograph, blurry, distorted face, low quality"]
    )
    im = Image.open("/home/juan/Pictures/69-portrait-input.png").resize((1024, 1024))
    pixels = p.image_processor.preprocess(im, height=1024, width=1024).float()
    latents, pe, te = model.generate_input_tensors(
        all_prompt_embeds_torch=embeds,
        torch_add_text_embeds=pooled,
        torch_image=pixels,
        start_latent_seed=42,
    )
    model.compile_image_processing()
    latents, pe, te = model.generate_input_tensors(
        all_prompt_embeds_torch=embeds,
        torch_add_text_embeds=pooled,
        torch_image=pixels,
        start_latent_seed=42,
    )
    model.prepare_input_tensors([latents, pe[0], te[0]])
    images = model.generate_images()
    print(type(images), time.time() - start, flush=True)
    for i, im in enumerate(images):
        p.image_processor.postprocess(im.unsqueeze(0), output_type="pil")[0].save(
            f"/home/juan/Pictures/69-sdxl-anime-{i}.png"
        )
finally:
    ttnn.close_mesh_device(d)
