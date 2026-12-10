"""Compare measured model trials with the saved Animagine 3.1 baseline."""

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

base = Path("/home/juan/Pictures/tt-background-ab")
light = Path("/home/juan/Pictures/tt-quality-lightning")
anim = Path("/home/juan/Pictures/tt-quality-anim4")
out = Path("/home/juan/Pictures/tt-quality-comparison")
out.mkdir(exist_ok=True)
font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 18)
page = [
    '<!doctype html><meta charset="utf-8"><title>P100a quality trials</title><style>body{background:#151923;color:white;font:18px sans-serif;max-width:1800px;margin:25px auto}img{width:100%}a{color:#8de}video{max-width:900px;width:100%}</style><h1>P100a quality and consistency trials</h1><p>Compare source, previous Animagine 3.1, DreamShaper XL Lightning, and Animagine XL 4.0. Every generation uses the local P100a. Parameters/prompts differ between model families: these are pipeline comparisons, not an isolated checkpoint-only benchmark.</p>'  # noqa: E501
]
for case in ("GX012554", "GX012475", "GX012481"):
    paths = [
        base / "sources" / f"{case}-crop-01.png",
        base / f"{case}-bold-neutral/crop-01.png",
        light / f"{case}-lightning-0.65/crop-01.png",
        light / f"{case}-lightning-0.82/crop-01.png",
        anim / f"{case}-anim4-0.65/crop-01.png",
        anim / f"{case}-anim4-0.82/crop-01.png",
    ]
    labels = [
        "Source",
        "Animagine 3.1 / .82",
        "Lightning / .65",
        "Lightning / .82",
        "Animagine 4 / .65",
        "Animagine 4 / .82",
    ]
    sheet = Image.new("RGB", (1800, 340), "#202633")
    draw = ImageDraw.Draw(sheet)
    for i, (p, label) in enumerate(zip(paths, labels)):
        sheet.paste(
            Image.open(p).resize((300, 300), Image.Resampling.LANCZOS), (i * 300, 40)
        )
        draw.text((i * 300 + 6, 10), label, font=font, fill="white")
    sheet.save(out / f"{case}.jpg", quality=96)
    page.append(f'<h2>{case}</h2><img src="{case}.jpg">')
    for p, label in zip(paths, labels):
        page.append(f'<a href="{p}">{label} full crop</a> | ')
page.append(
    "<h2>Eight-frame motion propagation</h2><p>One P100a-generated keyframe, carried by source optical flow. No new neural generation for subsequent frames. Confidence-weighted fallback can reveal original image details. Not equivalent to a temporal diffusion model.</p>"  # noqa: E501
)
for root, job in (
    (base, "GX012554-bold-original"),
    (light, "GX012554-lightning-0.65"),
    (light, "GX012475-lightning-0.82"),
    (anim, "GX012554-anim4-0.65"),
):
    clip = root / "temporal" / job / "transition.mp4"
    if clip.exists():
        page.append(f'<h3>{job}</h3><video controls loop muted src="{clip}"></video>')
page.append(
    "<h2>Optional generated-matte intersection</h2>"
    "<p>Small boundary cleanup only; this does not repair anatomy "
    "or guarantee accurate masks.</p>"
)
for case in ("GX012554", "GX012475", "GX012481"):
    comparison = light / f"{case}-matte-comparison.jpg"
    if comparison.exists():
        page.append(f'<h3>{case}</h3><img src="{comparison}">')
(out / "index.html").write_text("\n".join(page))
