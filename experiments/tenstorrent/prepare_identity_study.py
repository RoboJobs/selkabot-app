"""Prepare reproducible style/strength comparisons from reviewed local portraits."""

# ruff: noqa: E501 -- Exact prompts and local fixture paths are experiment data.

import argparse
import json
from pathlib import Path

STYLES = {
    "guardian": "cinematic fantasy game character, fitted sapphire and silver engraved armor, intricate craftsmanship, uncovered face, realistic facial proportions",
    "anime": "hand painted anime film character, delicate ink outlines, expressive natural face, restrained cel shading, elegant embroidered adventure costume, mature facial proportions",
    "cyberpunk": "cinematic cyberpunk character, fitted graphite techwear jacket, subtle cyan illuminated seams, brushed titanium details, natural skin texture, uncovered face",
    "vangogh": "oil portrait in the style of Vincent van Gogh, rhythmic impasto brushstrokes, rich cobalt and golden ochre palette, visible canvas texture, expressive painted face",
    "sketch": "fine art charcoal and graphite portrait, precise expressive linework, crosshatched shadows, delicate paper grain, monochrome, carefully drawn facial features",
}
NEGATIVE = (
    "different person, changed face, child, oversized eyes, doll face, plastic skin, "
    "bad anatomy, deformed hands, extra fingers, duplicate person, helmet, face mask, "
    "blurry, low quality, text, watermark"
)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--strengths", nargs="+", type=float, default=[0.35, 0.5, 0.65])
    args = parser.parse_args()
    repo = Path(__file__).resolve().parents[2]
    home = Path.home()
    sources = args.root / "sources"
    sources.mkdir(parents=True, exist_ok=True)
    existing = json.loads((home / "Pictures/tt-background-ab/jobs.json").read_text())
    woman = next(job for job in existing if job["case"] == "GX012523")
    cases = [
        (
            dict(
                case="live",
                crop=[250, 0, 1080, 1080],
                start=2.4,
                source=str(
                    repo
                    / "videos/tt_live_ai/first_take/20261211_012854_fpv_GX012627_original.mp4"
                ),
            ),
            repo / "videos/tt_live_ai/first_take/ai/sources",
            "adult man, curly dark hair, rectangular black glasses, short beard, crouching sideways, open hand",
        ),
        (
            {key: woman[key] for key in ("case", "crop", "start", "source")},
            home / "Pictures/tt-background-ab/sources",
            "adult woman, long dark brown hair, broad joyful smile, rounded face, standing with arms down",
        ),
    ]
    jobs = []
    for case, directory, description in cases:
        for suffix in ("-crop-01.png", "-crop-01-mask.png", "-01.png"):
            target = sources / (case["case"] + suffix)
            if not target.exists():
                target.symlink_to(directory / target.name)
        for style, prompt in STYLES.items():
            for strength in args.strengths:
                jobs.append(
                    dict(
                        **case,
                        id=f"{case['case']}-{style}-{strength:g}",
                        style=style,
                        strength=strength,
                        prompt=f"{description}, {prompt}, same person, same pose",
                        negative=NEGATIVE,
                        seed=42,
                        frames=1,
                        input_background="original",
                    )
                )
    (args.root / "jobs.json").write_text(json.dumps(jobs, indent=2) + "\n")
    print(f"Prepared {len(jobs)} jobs in {args.root}")


if __name__ == "__main__":
    main()
