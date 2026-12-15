"""Package paired original/neutral-background diffusion experiments."""

import argparse
import html
import json
import subprocess
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

parser = argparse.ArgumentParser()
parser.add_argument("root", type=Path)
args = parser.parse_args()
root = args.root
jobs = json.loads((root / "jobs.json").read_text())
font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 18)
page = [
    '<!doctype html><meta charset="utf-8"><title>Background A/B</title>',
    "<style>body{background:#161b23;color:white;font:18px sans-serif;"
    "max-width:1600px;margin:25px auto}img{width:100%}a{color:#8cf}"
    "video{max-width:800px;width:100%}</style>",
    "<h1>Fantasy and bold armor: background A/B</h1>",
    "<p>Original = original background supplied to diffusion. Removed = "
    "source person on neutral gray supplied to diffusion. Within each pair, "
    "prompt, seed, strength and source frame match. Both outputs are composited "
    "onto original footage. Checkerboards show exported transparent PNGs, "
    "using the source-person mask, not a new generated-person matte.</p>",
    "<p>Two consecutive frames per condition. Reviews play at 2 fps. "
    "Raw model outputs and full-resolution composites are linked below.</p>",
    "<p>GX012486 replaces the mistyped GX012386. "
    "GX012554 replaces the empty-room GX012463; "
    "all six requested/corrected clip IDs are included.</p>",
]
checks = []
for case in dict.fromkeys(j["case"] for j in jobs):
    sheet = Image.new("RGB", (1600, 1320), "#202633")
    draw = ImageDraw.Draw(sheet)
    first = root / f"{case}-fantasy-original"
    neutral = root / f"{case}-fantasy-neutral"
    cells = [
        (first / "input-01.png", "Input: original background"),
        (neutral / "input-01.png", "Input: removed / neutral gray"),
    ]
    for style in ("fantasy", "bold"):
        for kind in ("crop", "cutout"):
            for mode in ("original", "neutral"):
                label = f"{style}: {mode} input / {kind}"
                cells.append(
                    (root / f"{case}-{style}-{mode}" / f"{kind}-01.png", label)
                )
    for n, (p, label) in enumerate(cells):
        slot = n if n < 2 else n + 2
        x, y = (slot % 4) * 400, (slot // 4) * 440
        im = Image.open(p).resize((400, 400), Image.Resampling.LANCZOS)
        if im.mode == "RGBA":
            yy, xx = np.indices((400, 400))
            v = np.where((xx // 20 + yy // 20) % 2, 175, 220).astype("uint8")
            check = Image.fromarray(np.stack([v] * 3, axis=-1))
            check.paste(im, (0, 0), im)
            im = check
        sheet.paste(im, (x, y + 40))
        draw.text((x + 8, y + 10), label, font=font, fill="white")
    sheet.save(root / f"{case}-comparison.jpg", quality=95)
    page.append(f'<h2>{case}</h2><img src="{case}-comparison.jpg">')
    if case == "GX012486":
        page.append(
            "<p>Diagnostic only: sideways footage corrected; dark doorway person "
            "required a manual polygon mask because segmentation selected a poster. "
            "Face detail is insufficient for reliable identity preservation.</p>"
        )
    if case == "GX012481":
        page.append(
            "<p>Difficult mask: manually constrained segmentation in a dark scene; "
            "background remnants and silhouette mismatch can remain.</p>"
        )
    for style in ("fantasy", "bold"):
        page.append(f"<h3>{style}</h3>")
        pair = []
        for mode in ("original", "neutral"):
            folder = root / f"{case}-{style}-{mode}"
            page.append(
                f"<p>{mode} input: "
                f'<a href="{folder.name}/raw-01.png">raw generation</a> | '
                f'<a href="{folder.name}/frame-01.png">full frame</a> | '
                f'<a href="{folder.name}/cutout-01.png">transparent PNG</a></p>'
            )
            pair.append(folder)
            for i in (1, 2):
                source = np.asarray(
                    Image.open(root / "sources" / f"{case}-crop-{i:02d}.png")
                )
                mask = (
                    np.asarray(
                        Image.open(root / "sources" / f"{case}-crop-{i:02d}-mask.png")
                    )
                    > 0
                )
                result = np.asarray(Image.open(folder / f"crop-{i:02d}.png"))
                assert np.array_equal(source[~mask], result[~mask])
                checks.append(
                    {"job": folder.name, "frame": i, "outside_mask_equal": True}
                )
        for i in (1, 2):
            review = Image.new("RGB", (1024, 552), "#202633")
            d = ImageDraw.Draw(review)
            for col, folder in enumerate(pair):
                review.paste(
                    Image.open(folder / f"crop-{i:02d}.png").resize((512, 512)),
                    (512 * col, 40),
                )
                d.text(
                    (512 * col + 10, 10),
                    ("Original background input", "Removed background input")[col],
                    font=font,
                )
            review.save(root / f"{case}-{style}-review-{i:02d}.png")
        video = f"{case}-{style}-review.mp4"
        subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-v",
                "error",
                "-framerate",
                "2",
                "-i",
                str(root / f"{case}-{style}-review-%02d.png"),
                "-frames:v",
                "2",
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
                str(root / video),
            ],
            check=True,
        )
        page.append(f'<video controls loop muted src="{video}"></video>')
    prompt = next(
        j["prompt"] for j in jobs if j["case"] == case and j["style"] == "fantasy"
    )
    page.append(
        "<details><summary>Fantasy positive prompt</summary>"
        f"<p>{html.escape(prompt)}</p></details>"
    )
(root / "index.html").write_text("\n".join(page))
(root / "validation.json").write_text(json.dumps(checks, indent=2))
print(f"Validated {len(checks)} background-preserving PNG composites")
