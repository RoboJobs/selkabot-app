"""Prepare a PhotoMaker test using the whole source crop as identity reference."""

# ruff: noqa: E501 -- Experiment prompts are intentionally kept as exact strings.

import argparse
import json
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    args = parser.parse_args()
    source_root = Path("/home/juan/Pictures/tt-product-identity/storybook-photomaker")
    args.root.mkdir(parents=True, exist_ok=True)
    if not (args.root / "sources").exists():
        (args.root / "sources").symlink_to(
            source_root / "sources", target_is_directory=True
        )
    subjects = {
        "live": (
            "adult man, curly dark hair, rectangular black glasses, short beard",
            "man",
            [250, 0, 1080, 1080],
        ),
        "GX012523": (
            "adult woman, long dark brown hair, rounded face, broad joyful smile",
            "woman",
            [0, 614, 1080, 1080],
        ),
    }
    jobs = []
    for case, (description, word, crop) in subjects.items():
        for strength in (0.65, 0.8, 0.9):
            jobs.append(
                {
                    "case": case,
                    "id": f"{case}-full-reference-{strength:g}",
                    "style": "full-reference-cute-armor",
                    "strength": strength,
                    "prompt": f"premium family animated feature, charming beautiful adult fantasy hero, warm expressive eyes, gentle smile, polished 3D animation, fitted sapphire and silver armor, same recognizable person, same pose and camera framing, {description}, solo",
                    "negative": "child, baby, teenager, different person, close-up, cropped body, crossed eyes, asymmetrical eyes, malformed face, bad anatomy, malformed hands, extra fingers, duplicate person, text, watermark",
                    "seed": 42,
                    "frames": 1,
                    "input_background": "original",
                    "identity_word": word,
                    "reference_crop": None,
                    "crop": crop,
                }
            )
    (args.root / "jobs.json").write_text(json.dumps(jobs, indent=2) + "\n")
    print(f"Prepared {len(jobs)} jobs in {args.root}")


if __name__ == "__main__":
    main()
