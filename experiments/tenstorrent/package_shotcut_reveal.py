"""Validate rendered A/B outputs and make a local review gallery."""

import argparse
import html
import json
import subprocess
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw


def probe(path):
    return json.loads(
        subprocess.check_output(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_streams",
                "-show_format",
                "-of",
                "json",
                str(path),
            ]
        )
    )


def audio_hash(path):
    return (
        subprocess.check_output(
            [
                "ffmpeg",
                "-v",
                "error",
                "-i",
                str(path),
                "-map",
                "0:a:0",
                "-f",
                "md5",
                "-",
            ]
        )
        .decode()
        .strip()
    )


def pixels(path):
    raw = subprocess.check_output(
        [
            "ffmpeg",
            "-v",
            "error",
            "-threads",
            "1",
            "-i",
            str(path),
            "-vf",
            "scale=270:480",
            "-an",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "rgb24",
            "-threads",
            "1",
            "-",
        ]
    )
    return np.frombuffer(raw, dtype="uint8").reshape(-1, 480, 270, 3)


def validate(root, baseline, candidate, first, length):
    a, b = root / f"{baseline}.mp4", root / f"{candidate}.mp4"
    pa, pb = probe(a), probe(b)
    va = next(s for s in pa["streams"] if s["codec_type"] == "video")
    vb = next(s for s in pb["streams"] if s["codec_type"] == "video")
    for key in ("width", "height", "r_frame_rate", "nb_frames", "duration"):
        assert va[key] == vb[key], (candidate, key)
    assert audio_hash(a) == audio_hash(b), f"audio differs: {candidate}"
    before, after = pixels(a), pixels(b)
    delta = np.abs(before.astype("float32") - after.astype("float32"))
    active = delta[first : first + length]
    # Far outside the person ROI, with room for scaling and codec ringing.
    background = np.ones((480, 270), dtype=bool)
    background[108:325, 57:270] = False
    outside = np.concatenate((delta[:first], delta[first + length :]))
    result = dict(
        candidate=candidate,
        frames=int(vb["nb_frames"]),
        fps=vb["r_frame_rate"],
        audio_identical=True,
        outside_interval_mae=float(outside.mean()),
        active_background_mae=float(active[:, background].mean()),
        active_crop_mae=float(active[:, 115:315, 65:265].mean()),
        peak_person_mae=float(active[length // 2, 160:300, 110:175].mean()),
    )
    assert result["outside_interval_mae"] < 2, result
    assert result["active_background_mae"] < 2, result
    # The wider crop includes mostly unchanged room pixels. Check the person's
    # torso/face at the fully revealed midpoint for a visible change instead.
    assert result["peak_person_mae"] > 8, result
    return result


def comparison(root, names, labels, output):
    cmd = ["ffmpeg", "-y", "-v", "error"]
    for name in names:
        cmd += ["-i", str(root / f"{name}.mp4")]
    filters = []
    for i, label in enumerate(labels):
        filters.append(
            f"[{i}:v]scale=540:960,drawbox=x=0:y=0:w=iw:h=65:color=black@0.8:t=fill,"
            f"drawtext=text='{label}':fontcolor=white:fontsize=23:x=(w-tw)/2:y=22[v{i}]"
        )
    filters.append(
        "".join(f"[v{i}]" for i in range(len(names))) + f"hstack=inputs={len(names)}[v]"
    )
    subprocess.run(
        cmd
        + [
            "-filter_complex_threads",
            "1",
            "-filter_complex",
            ";".join(filters),
            "-map",
            "[v]",
            "-map",
            "0:a?",
            "-c:v",
            "libx264",
            "-threads",
            "2",
            "-crf",
            "18",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "copy",
            "-movflags",
            "+faststart",
            str(root / output),
        ],
        check=True,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    root = parser.parse_args().root.resolve()
    data = json.loads((root / "experiment.json").read_text())
    sr, dr = data["single_reveals"][0], data["dual_reveals"][0]
    checks = []
    for style in ("guardian", "fantasy"):
        for mode in ("dissolve", "sweep"):
            checks.append(
                validate(
                    root,
                    "single-original",
                    f"single-{style}-{mode}",
                    sr["output_start"],
                    sr["frames"],
                )
            )
        pr = json.loads((root / f"preset-{style}.json").read_text())["reveal"]
        checks.append(
            validate(
                root,
                "preset-original",
                f"preset-{style}",
                pr["output_start"],
                pr["frames"],
            )
        )
    checks.append(
        validate(
            root,
            "dual-original",
            "dual-guardian-dissolve",
            dr["output_start"],
            dr["frames"],
        )
    )
    (root / "validation.json").write_text(json.dumps(checks, indent=2))
    comparison(
        root,
        ["single-original", "single-guardian-dissolve", "single-guardian-sweep"],
        ["Original", "Armor - dissolve 0.6s", "Armor - sweep 0.6s"],
        "compare-armor.mp4",
    )
    comparison(
        root,
        ["preset-original", "preset-guardian", "preset-fantasy"],
        ["Original", "Armor - 9 frames", "Fantasy - 9 frames"],
        "compare-preset.mp4",
    )
    cover = Image.new("RGB", (1536, 550), "#131822")
    draw = ImageDraw.Draw(cover)
    for i, (path, label) in enumerate(
        [
            (root / "sources/GX012554-crop-01.png", "Original"),
            (root / "guardian/crop-01.png", "P100a armor"),
            (root / "fantasy/crop-01.png", "P100a fantasy"),
        ]
    ):
        cover.paste(Image.open(path).convert("RGB").resize((512, 512)), (512 * i, 38))
        draw.text((512 * i + 16, 12), label, fill="white")
    cover.save(root / "characters.jpg", quality=92)
    videos = [
        (
            "compare-preset.mp4",
            "Current motion timing: 0.3s / 9 frames",
            "updownup_port at 70% slowdown. Original, armor and fantasy in sync. "
            "AI appears around 4.3s. The source excerpt re-enacts the preset timing; "
            "it is not a new robot recording.",
        ),
        (
            "compare-armor.mp4",
            "Longer gap: 0.6s / 18 frames",
            "Original, dissolve and upward sweep. AI appears around 2.4s. "
            "Controlled longer gaps show how a longer hold improves readability.",
        ),
        (
            "single-guardian-dissolve.mp4",
            "Armor dissolve — full resolution",
            "One P100a-generated keyframe, source-motion propagation, "
            "original background.",
        ),
        (
            "single-fantasy-sweep.mp4",
            "Fantasy sweep — full resolution",
            "Emerald ranger prince, soft upward reveal, original background.",
        ),
        (
            "dual-guardian-dissolve.mp4",
            "Two-camera integration timing check",
            "The labelled blue TPV placeholder is synthetic. The real shot planner "
            "inserts it; the reveal stays entirely within the FPV shot. "
            "This is not a real synchronized two-camera take.",
        ),
    ]
    cards = "".join(
        f"<section><h2>{html.escape(title)}</h2><p>{html.escape(desc)}</p>"
        f'<video controls loop preload="metadata" src="{name}"></video>'
        f'<p><a href="{name}">Open video</a></p></section>'
        for name, title, desc in videos
    )
    page = (
        '<!doctype html><html><meta charset="utf-8">'
        "<title>P100a character reveals</title>"
    )
    page += (
        "<style>body{background:#111722;color:#e9eef7;font:17px system-ui;"
        "max-width:1500px;margin:32px auto;padding:0 22px}h1{font-size:32px}"
        "p{color:#becada;line-height:1.5}video{width:100%;max-height:760px;"
        "background:#000}section{padding:24px;background:#1c2635;margin:24px 0;"
        "border-radius:14px}img{width:100%}a{color:#7bd5e8}</style>"
    )
    page += (
        "<h1>P100a → Shotcut: a brief character reveal</h1>"
        "<p>Local experiment · 11 December 2026 · 1080 × 1920 at 30 fps. "
        "Each style uses one generated image; the extra video frames follow "
        "the source motion. Audio and timeline length are preserved.</p>"
        '<img src="characters.jpg">' + cards
    )
    page += (
        "<p>Known limits: face/hand identity can change; moving masks are "
        "estimates; fast motion can expose original edges. The app default "
        'is unchanged. <a href="validation.json">Validation</a> · '
        '<a href="experiment.json">Timing and performance</a></p></html>'
    )
    (root / "index.html").write_text(page)
    print(json.dumps(checks, indent=2))


if __name__ == "__main__":
    main()
