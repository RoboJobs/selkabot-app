"""Package raw P100a outputs with exact prompts beside each generation."""

# ruff: noqa: E501 -- Embedded HTML styles and explanatory copy.
import argparse
import base64
import html
import io
import json
from pathlib import Path

from PIL import Image

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("root", type=Path)
args = parser.parse_args()
jobs = json.loads((args.root / "jobs.json").read_text())
parts = [
    '<!doctype html><meta charset="utf-8"><title>P100a style review</title>',
    "<style>body{background:#151b24;color:white;font:16px system-ui;margin:24px}section{display:flex;gap:16px;overflow:auto;margin-bottom:36px}article{flex:0 0 360px}img{width:360px}p{font-size:14px;line-height:1.5}h2{margin-top:40px}</style>",
    "<h1>P100a style review</h1><p>Raw generated backgrounds. Exact prompts and settings accompany every output.</p>",
]


def embedded(path):
    buffer = io.BytesIO()
    Image.open(path).convert("RGB").save(buffer, format="JPEG", quality=94)
    return "data:image/jpeg;base64," + base64.b64encode(buffer.getvalue()).decode()


for case, style in dict.fromkeys((j["case"], j["style"]) for j in jobs):
    parts.append("<h2>" + html.escape(case + " / " + style) + "</h2><section>")
    source = args.root / "sources" / f"{case}-crop-01.png"
    parts.append(
        '<article><h3>Original</h3><img src="' + embedded(source) + '"></article>'
    )
    for job in jobs:
        if (job["case"], job["style"]) != (case, style):
            continue
        path = args.root / job["id"] / "raw-01.png"
        if not path.exists():
            continue
        parts.append(
            "<article><h3>Strength "
            + str(job["strength"])
            + '</h3><img src="'
            + embedded(path)
            + '"><p><b>Positive:</b> '
            + html.escape(job["prompt"])
            + "</p><p><b>Negative:</b> "
            + html.escape(job["negative"])
            + "</p><p>Seed "
            + str(job["seed"])
            + "</p></article>"
        )
    parts.append("</section>")
config = args.root / "run-config.json"
if config.exists():
    parts.append(
        "<h2>Model settings</h2><pre>" + html.escape(config.read_text()) + "</pre>"
    )
(args.root / "results.html").write_text("\n".join(parts))
print(args.root / "results.html")
