"""Check a live AI render against the same Shotcut project's unmodified baseline."""

import argparse
import json
import shutil
import subprocess
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw


def probe(path):
    data = json.loads(
        subprocess.check_output(
            ["ffprobe", "-v", "error", "-show_streams", "-of", "json", str(path)]
        )
    )
    return next(s for s in data["streams"] if s["codec_type"] == "video")


def audio(path):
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
    data = subprocess.check_output(
        [
            "ffmpeg",
            "-v",
            "error",
            "-threads",
            "1",
            "-i",
            str(path),
            "-vf",
            "scale=480:270",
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
    return np.frombuffer(data, dtype="uint8").reshape(-1, 270, 480, 3)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    args = parser.parse_args()
    root = args.root.resolve()
    capture = json.loads((root / "capture.json").read_text())
    integration = json.loads((root / "ai/integration.json").read_text())
    output = Path(capture["output"])
    baseline = root / "baseline.mp4"
    a, b = probe(baseline), probe(output)
    for key in ("width", "height", "r_frame_rate", "nb_frames", "duration"):
        assert a[key] == b[key], key
    assert audio(baseline) == audio(output), "audio changed"
    before, after = pixels(baseline), pixels(output)
    difference = np.abs(before.astype("float32") - after.astype("float32"))
    reveal = integration["reveal"]
    first, length = reveal["output_start"], reveal["frames"]
    outside = np.concatenate((difference[:first], difference[first + length :]))
    x, y, w, h = integration["crop"]
    scale = 480 / b["width"]
    x, y, w, h = [round(v * scale) for v in (x, y, w, h)]
    background = np.ones((270, 480), dtype=bool)
    background[
        max(0, y - 4) : min(270, y + h + 4), max(0, x - 4) : min(480, x + w + 4)
    ] = False
    mask = np.asarray(
        Image.open(root / "ai/sources/live-crop-01-mask.png").convert("L")
    )
    mask = cv2.resize(mask, (w, h), interpolation=cv2.INTER_NEAREST) > 0
    peak = difference[first + length // 2, y : y + h, x : x + w][mask]
    result = dict(
        output=str(output),
        frames=int(b["nb_frames"]),
        fps=b["r_frame_rate"],
        duration_s=float(b["duration"]),
        two_camera=integration["two_camera"],
        audio_identical=True,
        ai_start_s=first / 30,
        ai_end_s=(first + length) / 30,
        outside_interval_mae=float(outside.mean()),
        background_mae=float(difference[first : first + length, background].mean()),
        peak_person_mae=float(peak.mean()),
    )
    assert result["outside_interval_mae"] < 2, result
    assert result["background_mae"] < 2, result
    assert result["peak_person_mae"] > 8, result
    assert result["two_camera"] and capture["sync"] == "timecode"
    (root / "verification.json").write_text(json.dumps(result, indent=2))
    canvas = Image.new("RGB", (1440, 590), "#151a24")
    draw = ImageDraw.Draw(canvas)
    for i, n in enumerate((first, first + length // 2, first + length - 1)):
        canvas.paste(Image.fromarray(before[n]), (480 * i, 25))
        canvas.paste(Image.fromarray(after[n]), (480 * i, 320))
        draw.text((480 * i + 12, 7), f"Original - {n / 30:.2f}s", fill="white")
        draw.text((480 * i + 12, 302), f"P100a armor - {n / 30:.2f}s", fill="white")
    canvas.save(root / "comparison.jpg", quality=94)
    stamp = Path(capture["manifest"]).stem.removesuffix("_take")
    destination = Path.home() / "Videos" / f"tt-live-updownup-land-ai-{stamp}.mp4"
    destination.parent.mkdir(exist_ok=True)
    shutil.copyfile(output, destination)
    result["review_copy"] = str(destination)
    (root / "verification.json").write_text(json.dumps(result, indent=2))
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
