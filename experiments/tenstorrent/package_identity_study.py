"""Build an offline, identity-focused review gallery for P100a style trials."""

# ruff: noqa: E501 -- Embedded offline HTML/CSS/JavaScript template.

import argparse
import base64
import html
import json
from pathlib import Path

from PIL import Image, ImageDraw


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    args = parser.parse_args()
    records = []
    for manifest in sorted(args.root.glob("*/jobs.json")):
        family = manifest.parent.name
        metrics_path = manifest.parent / "metrics.json"
        metrics = (
            {m["job"]: m for m in json.loads(metrics_path.read_text())}
            if metrics_path.exists()
            else {}
        )
        for job in json.loads(manifest.read_text()):
            generated = manifest.parent / job["id"] / "crop-01.png"
            if not generated.exists():
                continue
            source = manifest.parent / "sources" / f"{job['case']}-crop-01.png"
            records.append(
                dict(
                    **job,
                    family=family,
                    metrics=metrics.get(job["id"], {}),
                    original=str(source.relative_to(args.root)),
                    generated=str(generated.relative_to(args.root)),
                )
            )
    (args.root / "gallery-data.json").write_text(json.dumps(records, indent=2))
    for family in sorted({r["family"] for r in records}):
        for case in sorted({r["case"] for r in records}):
            subset = [r for r in records if r["family"] == family and r["case"] == case]
            if not subset:
                continue
            styles = list(dict.fromkeys(r["style"] for r in subset))
            strengths = sorted({r["strength"] for r in subset})
            w, h = 300, 330
            canvas = Image.new(
                "RGB", ((len(strengths) + 1) * w, len(styles) * h), "#171c24"
            )
            draw = ImageDraw.Draw(canvas)
            for row, style in enumerate(styles):
                images = [("Source / " + style, subset[0]["original"])]
                images.extend(
                    (
                        f"{style} / {strength:g}",
                        next(
                            (
                                r["generated"]
                                for r in subset
                                if r["style"] == style and r["strength"] == strength
                            ),
                            None,
                        ),
                    )
                    for strength in strengths
                )
                for col, (label, path) in enumerate(images):
                    if path:
                        im = (
                            Image.open(args.root / path)
                            .convert("RGB")
                            .resize((w, w), Image.Resampling.LANCZOS)
                        )
                        canvas.paste(im, (col * w, row * h + 30))
                    draw.text((col * w + 8, row * h + 8), label, fill="white")
            canvas.save(args.root / f"{family}-{case}.jpg", quality=94)
    sheets = " ".join(
        f'<a href="{html.escape(p.name)}">{html.escape(p.stem)}</a>'
        for p in sorted(args.root.glob("*.jpg"))
    )
    page = r"""<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>P100a character studio — identity review</title><style>
body{background:#10141b;color:#edf0f5;font:16px system-ui;margin:24px auto;max-width:1250px;padding:0 20px}h1{font-size:32px}p{color:#b8c2d3;line-height:1.5}a{color:#87bdff;margin-right:12px}select,button{background:#253044;color:white;border:1px solid #4b5a72;padding:10px;border-radius:8px;margin:4px}label{display:inline-block;margin-right:15px}.views{display:grid;grid-template-columns:2fr 1fr;gap:20px;margin-top:20px}.compare{position:relative;aspect-ratio:1}.compare img{width:100%;height:100%;position:absolute;inset:0}.compare #after{clip-path:inset(0 0 0 50%)}.faces{display:flex;gap:8px}.faces canvas{width:49%;height:auto;background:#222}input{width:100%}pre{white-space:pre-wrap;color:#bdc9dc;background:#19212e;padding:16px;font:14px system-ui}.tag{font-size:13px;color:#82cba9}@media(max-width:700px){.views{grid-template-columns:1fr}}details{margin:16px 0}
</style><h1>Character studio · P100a</h1><p>Compare transformation against the same person. Drag the divider to inspect likeness and edges. Face views use the same source coordinates. All outputs are local accelerator experiments; attractiveness and identity still need human review.</p>
<div id="controls"></div><div class="views"><section><div class="compare"><img id="before" alt="Original"><img id="after" alt="P100a character"></div><input id="split" type="range" min="0" max="100" value="50" aria-label="Comparison divider"><p>Original ← · → Generated</p></section><section><h2>Identity check</h2><div class="faces"><canvas id="face0" width="400" height="400"></canvas><canvas id="face1" width="400" height="400"></canvas></div><p>Original · Generated</p><p id="timing" class="tag"></p><a id="full" target="_blank">Open full resolution</a><pre id="settings"></pre></section></div>
<details><summary>Contact sheets</summary>SHEETS</details>
<script>const records=DATA;const controls=document.getElementById('controls');const selects={};
for(const key of ['family','case','style','strength']){const label=document.createElement('label');label.textContent=key+' ';const select=document.createElement('select');for(const v of [...new Set(records.map(r=>r[key]))]){const o=document.createElement('option');o.value=v;o.textContent=v;select.appendChild(o)}select.onchange=show;label.appendChild(select);controls.appendChild(label);selects[key]=select}
const boxes={live:[320,80,720,480],GX012523:[250,0,650,400]};
function show(){let r=records.find(r=>Object.keys(selects).every(k=>String(r[k])===selects[k].value));if(!r){document.getElementById('timing').textContent='This combination has not been rendered.';return}for(const [i,key]of ['original','generated'].entries()){const img=document.getElementById(i?'after':'before');img.onload=()=>{let box=boxes[r.case]||[256,0,768,512];document.getElementById('face'+i).getContext('2d').drawImage(img,...[box[0],box[1],box[2]-box[0],box[3]-box[1]],0,0,400,400)};img.src=r[key]}document.getElementById('full').href=r.generated;const m=r.metrics;document.getElementById('timing').textContent=(m.seconds?.toFixed(2)||'?')+' s model call · '+(m.cpu_seconds?.toFixed(2)||'?')+' CPU-seconds. First call may include compilation; excludes loading and compositing.';document.getElementById('settings').textContent='Prompt\n'+r.prompt+'\n\nNegative\n'+r.negative+'\n\nSeed '+r.seed+' · strength '+r.strength+' · '+r.family}
document.getElementById('split').oninput=e=>document.getElementById('after').style.clipPath='inset(0 0 0 '+e.target.value+'%)';if(records.length)show();</script></html>"""
    page = page.replace("SHEETS", sheets).replace(
        "DATA", json.dumps(records).replace("<", "\\u003c")
    )
    (args.root / "index.html").write_text(page)
    embedded = {}
    for record in records:
        for key in ("original", "generated"):
            path = record[key]
            if path not in embedded:
                embedded[path] = "data:image/png;base64," + base64.b64encode(
                    (args.root / path).read_bytes()
                ).decode("ascii")
    portable = page
    for path, uri in embedded.items():
        portable = portable.replace(json.dumps(path), json.dumps(uri))
    for sheet in args.root.glob("*.jpg"):
        uri = "data:image/jpeg;base64," + base64.b64encode(sheet.read_bytes()).decode(
            "ascii"
        )
        portable = portable.replace(
            'href="' + html.escape(sheet.name) + '"', 'href="' + uri + '"'
        )
    (args.root / "standalone.html").write_text(portable)
    print(f"Packaged {len(records)} outputs: {args.root / 'index.html'}")


if __name__ == "__main__":
    main()
