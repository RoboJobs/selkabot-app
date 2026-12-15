"""Apply the reviewed component and polygon constraints for background A/B scenes."""

import argparse
import json
from pathlib import Path

import cv2
import numpy as np

parser = argparse.ArgumentParser()
parser.add_argument("folder", type=Path)
args = parser.parse_args()
cfg = json.loads(
    Path(__file__).with_name("background_ab_mask_cleanup.json").read_text()
)
for case, count in cfg["components"].items():
    for p in args.folder.glob(f"{case}-crop-*-mask.png"):
        mask = cv2.imread(str(p), 0)
        n, labels, stats, _ = cv2.connectedComponentsWithStats(
            (mask > 0).astype("uint8")
        )
        keep = sorted(
            range(1, n), key=lambda i: stats[i, cv2.CC_STAT_AREA], reverse=True
        )[:count]
        mask = np.isin(labels, keep).astype("uint8") * 255
        if case == "GX012481":
            polygon = (
                np.array(cfg["GX012481_polygon"])
                * mask.shape[0]
                / cfg["GX012481_polygon_reference_size"]
            ).astype("int32")
            roi = np.zeros_like(mask)
            cv2.fillPoly(roi, [polygon], 255)
            mask = cv2.bitwise_and(mask, roi)
            excluded = (
                np.array(cfg["GX012481_exclude_polygon"])
                * mask.shape[0]
                / cfg["GX012481_polygon_reference_size"]
            ).astype("int32")
            cv2.fillPoly(mask, [excluded], 0)
        if case == "GX012486":
            # The dark doorway person was missed; SegFormer selected a poster.
            # Explicit manual fallback for this curated diagnostic case only.
            mask = np.zeros_like(mask)
            cv2.fillPoly(
                mask, [np.array(cfg["GX012486_manual_polygon"], dtype="int32")], 255
            )
        cv2.imwrite(str(p), mask)
