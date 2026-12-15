"""Prepare full-body cute armor prompts that preserve the source composition."""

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
    common = (
        "premium family animated feature, charming cute adult fantasy hero, "
        "warm expressive eyes, gentle confident smile, appealing rounded stylized "
        "facial design, polished 3D animation, full body visible, same camera "
        "framing and same pose as the reference, balanced character poster composition"
    )
    negative = (
        "child, baby, teenager, close-up, portrait crop, cropped head, cropped body, "
        "different pose, different person, uncanny, crossed eyes, asymmetrical eyes, "
        "malformed eyes, distorted face, bad anatomy, malformed hands, extra fingers, "
        "missing fingers, extra limbs, duplicate person, helmet, face mask, text, watermark"
    )
    subjects = {
        "live": (
            "adult man, curly dark hair, rectangular black glasses, short beard",
            "man",
            [320, 80, 720, 480],
            [250, 0, 1080, 1080],
        ),
        "GX012523": (
            "adult woman, long dark brown hair, rounded face, broad joyful smile",
            "woman",
            [250, 0, 650, 400],
            [0, 614, 1080, 1080],
        ),
    }
    jobs = []
    for case, (description, word, reference_crop, crop) in subjects.items():
        for strength in (0.65, 0.8, 0.9):
            jobs.append(
                {
                    "case": case,
                    "id": f"{case}-fullbody-cute-armor-{strength:g}",
                    "style": "fullbody-cute-armor",
                    "strength": strength,
                    "prompt": f"{common}, {description}, fitted sapphire and silver armor, small elegant shoulder guards, visible hands and feet, solo",
                    "negative": negative,
                    "seed": 42,
                    "frames": 1,
                    "input_background": "original",
                    "identity_word": word,
                    "reference_crop": reference_crop,
                    "crop": crop,
                }
            )
    (args.root / "jobs.json").write_text(json.dumps(jobs, indent=2) + "\n")
    print(f"Prepared {len(jobs)} jobs in {args.root}")


if __name__ == "__main__":
    main()
