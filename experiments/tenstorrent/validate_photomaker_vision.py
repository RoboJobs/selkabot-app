"""Check the experimental P100a identity encoder against upstream PyTorch."""

import argparse
import importlib.util
import json
import time
from pathlib import Path

import torch
import ttnn
from PIL import Image
from transformers import CLIPImageProcessor
from tt_photomaker_vision import TtPhotoMakerVision


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument(
        "--checkpoint",
        type=Path,
        default=Path.home() / "models/photomaker-v1/photomaker-v1.bin",
    )
    parser.add_argument(
        "--source",
        type=Path,
        default=Path.home() / "repos/PhotoMaker/photomaker/model.py",
    )
    args = parser.parse_args()
    torch.set_num_threads(1)
    spec = importlib.util.spec_from_file_location("photomaker_v1_model", args.source)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    encoder = module.PhotoMakerIDEncoder().eval().requires_grad_(False)
    state = torch.load(
        args.checkpoint, map_location="cpu", mmap=True, weights_only=True
    )
    encoder.load_state_dict(state["id_encoder"])
    processor = CLIPImageProcessor()
    device = ttnn.open_mesh_device(mesh_shape=ttnn.MeshShape(1, 1), l1_small_size=32768)
    reports = []
    try:
        tt_encoder = TtPhotoMakerVision(device, encoder)
        for case, box in {
            "live": [320, 80, 720, 480],
            "GX012523": [250, 0, 650, 400],
        }.items():
            image = (
                Image.open(args.root / "sources" / f"{case}-crop-01.png")
                .convert("RGB")
                .crop(box)
            )
            pixels = processor(images=image, return_tensors="pt").pixel_values
            with torch.inference_mode():
                tick, cpu = time.perf_counter(), time.process_time()
                shared = encoder.vision_model(pixels)[1]
                reference = torch.cat(
                    [
                        encoder.visual_projection(shared),
                        encoder.visual_projection_2(shared),
                    ],
                    dim=-1,
                )
                cpu_wall, cpu_compute = (
                    time.perf_counter() - tick,
                    time.process_time() - cpu,
                )
                tt_encoder(pixels)  # compile
                tick, cpu = time.perf_counter(), time.process_time()
                actual = tt_encoder(pixels).reshape(1, -1)
                tt_wall, tt_cpu = time.perf_counter() - tick, time.process_time() - cpu
            cosine = torch.nn.functional.cosine_similarity(actual, reference).item()
            pcc = torch.corrcoef(torch.stack([actual.flatten(), reference.flatten()]))[
                0, 1
            ].item()
            report = dict(
                case=case,
                cosine=cosine,
                pcc=pcc,
                cpu_wall=cpu_wall,
                cpu_compute=cpu_compute,
                tt_wall=tt_wall,
                tt_cpu=tt_cpu,
                relative_l2=(
                    torch.linalg.vector_norm(actual - reference)
                    / torch.linalg.vector_norm(reference)
                ).item(),
            )
            reports.append(report)
            (args.root / "vision-validation.json").write_text(
                json.dumps(reports, indent=2)
            )
            print(json.dumps(report), flush=True)
            if cosine < 0.995 or pcc < 0.995:
                raise AssertionError(
                    "P100a reference encoder differs excessively from upstream"
                )
            torch.save(actual.reshape(1, 1, 1, 2048), args.root / f"{case}-identity.pt")
        tt_encoder.close()
    finally:
        ttnn.close_mesh_device(device)


if __name__ == "__main__":
    main()
