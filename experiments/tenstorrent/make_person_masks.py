"""Generate cached person masks on P100a for the sample batch."""

import argparse
import time
from pathlib import Path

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

parser = argparse.ArgumentParser()
parser.add_argument("folder", type=Path)
args = parser.parse_args()
torch.set_num_threads(1)
cv2.setNumThreads(1)
infra.is_wormhole_b0 = lambda: True
original = runner_module.create_test_infra


def inference_infra(*a, **kw):
    obj = original(*a, **kw)
    obj.validate = lambda: None
    return obj


runner_module.create_test_infra = inference_infra
cfg = AutoConfig.from_pretrained("nvidia/segformer-b0-finetuned-ade-512-512")
person = next(int(k) for k, v in cfg.id2label.items() if v.lower() == "person")
device = ttnn.open_device(
    device_id=0, l1_small_size=79104, trace_region_size=6434816, num_command_queues=2
)
runner = SegformerTrace2CQ()
try:
    runner.initialize_segformer_trace_2cqs_inference(
        device, model_location_generator=None, device_batch_size=1
    )
    for p in sorted(args.folder.glob("*-crop-*.png")):
        if "mask" in p.stem:
            continue
        tick = time.perf_counter()
        rgb = cv2.cvtColor(cv2.imread(str(p)), cv2.COLOR_BGR2RGB)
        small = cv2.resize(rgb, (512, 512)).astype("float32") / 255
        pixels = (small - np.array([0.485, 0.456, 0.406], dtype="float32")) / np.array(
            [0.229, 0.224, 0.225], dtype="float32"
        )
        logits = runner.run(
            torch.from_numpy(np.ascontiguousarray(pixels.transpose(2, 0, 1)[None]))
        )
        logits = ttnn.to_torch(
            logits, mesh_composer=runner.test_infra.output_mesh_composer
        )
        logits = torch.permute(logits, (0, 3, 1, 2))
        side = int(np.sqrt(logits.shape[-1]))
        labels = logits.reshape(logits.shape[0], logits.shape[1], side, side)[0].argmax(
            0
        )
        mask = (labels.numpy() == person).astype("uint8") * 255
        mask = cv2.resize(mask, (1024, 1024), interpolation=cv2.INTER_NEAREST)
        mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))
        cv2.imwrite(str(p.with_name(p.stem + "-mask.png")), mask)
        print(
            p.name,
            "person coverage",
            np.mean(mask > 0),
            "seconds",
            time.perf_counter() - tick,
            flush=True,
        )
finally:
    runner.release_segformer_trace_2cqs_inference()
    ttnn.close_device(device)
