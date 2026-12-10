"""Apply manually reviewed sample-specific mask constraints; not general tracking."""

import argparse
from pathlib import Path

import cv2
import numpy as np

parser = argparse.ArgumentParser()
parser.add_argument("folder", type=Path)
args = parser.parse_args()
r = args.folder
for p in r.glob("*-mask.png"):
    m = cv2.imread(str(p), 0)
    if p.name.startswith("82-"):
        poly = np.array(
            [
                [480, 70],
                [720, 70],
                [800, 340],
                [770, 600],
                [800, 1023],
                [300, 1023],
                [285, 760],
                [160, 710],
                [170, 530],
                [340, 330],
            ]
        )
        roi = np.zeros_like(m)
        cv2.fillPoly(roi, [poly], 255)
        m = cv2.bitwise_and(m, roi)
    n, labels, stats, _ = cv2.connectedComponentsWithStats((m > 0).astype("uint8"))
    keep = sorted(range(1, n), key=lambda i: stats[i, cv2.CC_STAT_AREA], reverse=True)[
        : 2 if p.name.startswith("GX012206") else 1
    ]
    cv2.imwrite(str(p), np.isin(labels, keep).astype("uint8") * 255)
