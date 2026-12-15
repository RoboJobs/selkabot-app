"""Compare source-only masks against source/generated-person mask intersections."""

import argparse
import json
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw

parser = argparse.ArgumentParser()
parser.add_argument("root", type=Path)
args = parser.parse_args()
root = args.root
cv2.setNumThreads(1)
records = []
for case in ("GX012554", "GX012475", "GX012481"):
    folder = root / f"{case}-lightning-0.65"
    sheet = Image.new("RGB", (1536, 552), "#202633")
    for i in (1, 2):
        source = np.asarray(Image.open(root / "sources" / f"{case}-crop-{i:02d}.png"))
        generated = np.asarray(Image.open(folder / f"raw-{i:02d}.png"))
        original = (
            np.asarray(Image.open(root / "sources" / f"{case}-crop-{i:02d}-mask.png"))
            > 0
        )
        predicted = (
            np.asarray(
                Image.open(
                    root / "generated-mask-inputs" / f"{case}-crop-{i:02d}-mask.png"
                )
            )
            > 0
        )
        intersection = original & predicted
        alpha = np.minimum(
            cv2.distanceTransform(intersection.astype("uint8"), cv2.DIST_L2, 5) / 8, 1
        )[..., None]
        refined = np.rint(source * (1 - alpha) + generated * alpha).astype("uint8")
        assert np.array_equal(refined[~original], source[~original])
        Image.fromarray(refined).save(folder / f"refined-{i:02d}.png")
        records.append(
            dict(
                case=case,
                frame=i,
                retained_mask_fraction=float(intersection.sum() / original.sum()),
            )
        )
        if i == 1:
            for col, (image, label) in enumerate(
                (
                    (Image.fromarray(source), "Source"),
                    (Image.open(folder / "crop-01.png"), "Source mask"),
                    (Image.fromarray(refined), "Mask intersection"),
                )
            ):
                sheet.paste(image.resize((512, 512)), (512 * col, 40))
                ImageDraw.Draw(sheet).text((512 * col + 10, 10), label, fill="white")
    sheet.save(root / f"{case}-matte-comparison.jpg", quality=95)
(root / "matte-refinement-metrics.json").write_text(json.dumps(records, indent=2))
print(json.dumps(records, indent=2))
