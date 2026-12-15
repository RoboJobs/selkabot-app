"""Create comparison sheets and H.264 previews from the sample batch."""

import argparse
import json
import subprocess
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

parser = argparse.ArgumentParser()
parser.add_argument("root", type=Path)
args = parser.parse_args()
root = args.root
jobs = json.loads((root / "jobs.json").read_text())
font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 24)
rows = []
for case in dict.fromkeys(j["case"] for j in jobs):
    bold = root / "bold" / f"{case}-armor" / "crop-01.png"
    columns = 4 if bold.exists() else 3
    sheet = Image.new("RGB", (512 * columns, 560), "#181c25")
    draw = ImageDraw.Draw(sheet)
    paths = [root / "sources" / f"{case}-crop-01.png"] + [
        root / f"{case}-{s}" / "crop-01.png" for s in ("anime", "armor")
    ]
    labels = ["Original", "Anime", "Fantasy"]
    if bold.exists():
        paths.append(bold)
        labels.append("Bold armor")
    for col, (p, label) in enumerate(zip(paths, labels)):
        sheet.paste(
            Image.open(p).resize((512, 512), Image.Resampling.LANCZOS), (col * 512, 48)
        )
        draw.text((col * 512 + 12, 10), f"{case}: {label}", font=font, fill="white")
    sheet.save(root / f"{case}-comparison.jpg", quality=95)
    rows.append(sheet.resize((1536, 420)))
for job in jobs:
    folder = root / job["id"]
    for kind, fps, name in [("frame", 12, "transition"), ("crop", 2, "slow-review")]:
        subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-v",
                "error",
                "-threads",
                "1",
                "-framerate",
                str(fps),
                "-i",
                str(folder / f"{kind}-%02d.png"),
                "-frames:v",
                "3",
                "-c:v",
                "libx264",
                "-threads",
                "2",
                "-crf",
                "16",
                "-pix_fmt",
                "yuv420p",
                "-movflags",
                "+faststart",
                str(folder / f"{name}.mp4"),
            ],
            check=True,
        )
overview = Image.new("RGB", (1536, 420 * len(rows)))
for i, row in enumerate(rows):
    overview.paste(row, (0, 420 * i))
overview.save(root / "all-comparisons.jpg", quality=94)
html = [
    '<!doctype html><meta charset="utf-8"><title>P100a character samples</title><style>body{background:#151923;color:#fff;font:18px sans-serif;max-width:1500px;margin:30px auto}img{width:100%}video{width:45%;margin:1%}a{color:#8de}</style><h1>P100a anime and armor samples</h1><p>Three consecutive source frames per style. Original background retained outside person masks. Slow reviews play at 2 fps; transition clips play at 12 fps. Neural inference: local P100a.</p>'  # noqa: E501
]
for case in dict.fromkeys(j["case"] for j in jobs):
    html.append(f'<h2>{case}</h2><img src="{case}-comparison.jpg">')
    if case == "GX012211":
        html.append(
            "<p>Quality warning: eye details disappear in some sequence frames; "
            "the bold pass changes pose and leaves hand artifacts.</p>"
        )
    if (root / "bold" / f"{case}-armor" / "frame-01.png").exists():
        html.append(
            f'<p><a href="bold/{case}-armor/frame-01.png">'
            "Stronger armor: full-resolution keyframe</a></p>"
        )
    for style in ("anime", "armor"):
        folder = f"{case}-{style}"
        html.append(
            f'<p>{style}: <a href="{folder}/transition.mp4">full-frame transition</a> | <a href="{folder}/frame-01.png">full-resolution still</a></p><video controls loop muted src="{folder}/slow-review.mp4"></video>'  # noqa: E501
        )
(root / "index.html").write_text("\n".join(html))
