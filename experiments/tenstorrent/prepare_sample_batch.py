"""Extract the curated sample frames, respecting FFmpeg rotation metadata."""

import argparse
import json
import shutil
import subprocess
from pathlib import Path

from PIL import Image

parser = argparse.ArgumentParser()
parser.add_argument("root", type=Path)
parser.add_argument(
    "--jobs", type=Path, default=Path(__file__).with_name("sample_jobs.json")
)
args = parser.parse_args()
root = args.root
source_dir = root / "sources"
source_dir.mkdir(parents=True, exist_ok=True)
shutil.copyfile(args.jobs, root / "jobs.json")
seen = set()
for job in json.loads((root / "jobs.json").read_text()):
    case = job["case"]
    if case in seen:
        continue
    seen.add(case)
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            "-ss",
            str(job["start"]),
            "-i",
            job["source"],
            "-frames:v",
            str(job["frames"]),
            *(
                ["-vf", job["extraction_filter"]]
                if job.get("extraction_filter")
                else []
            ),
            str(source_dir / f"{case}-%02d.png"),
        ],
        check=True,
    )
    x, y, w, h = job["crop"]
    for i in range(1, job["frames"] + 1):
        im = Image.open(source_dir / f"{case}-{i:02d}.png").convert("RGB")
        im.crop((x, y, x + w, y + h)).resize(
            (1024, 1024), Image.Resampling.LANCZOS
        ).save(source_dir / f"{case}-crop-{i:02d}.png")
