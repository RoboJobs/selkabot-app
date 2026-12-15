"""Prepare a compact cute-character comparison for native SDXL experiments."""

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
    styles = {
        "cute-armor": "premium family animated feature character, charming cute adult hero, warm expressive eyes, gentle smile, appealing rounded stylized facial design, polished 3D animation, elegant sapphire and silver fantasy armor, soft magical rim light",
        "anime-hero": "beautiful anime fantasy adult hero, charming expressive eyes, gentle smile, clean cel shading, refined character design, elegant sapphire and silver armor, soft magical rim light",
        "storybook": "whimsical storybook animation, charming beautiful adult character, warm kind expression, soft rounded shapes, hand painted color, elegant emerald fantasy costume, glowing fairy lights",
    }
    negative = "child, baby, teenager, uncanny, sinister, horror, gritty realism, photorealistic, crossed eyes, asymmetrical eyes, malformed eyes, distorted face, bad anatomy, malformed hands, extra fingers, missing fingers, extra limbs, duplicate person, helmet, face mask, text, watermark"
    jobs = []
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
    for case, (description, word, reference_crop, crop) in subjects.items():
        for style, treatment in styles.items():
            for strength in (0.65, 0.8, 0.9):
                jobs.append(
                    {
                        "case": case,
                        "id": f"{case}-{style}-{strength:g}",
                        "style": style,
                        "strength": strength,
                        "prompt": f"{treatment}, {description}, same recognizable person, solo character portrait",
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
