"""Carry one generated character through a short source interval at output FPS."""

import json
import subprocess
import time
from pathlib import Path

import cv2
import numpy as np
from PIL import Image


def envelope(index: int, frames: int) -> float:
    """Fast reveal, readable hold, gentler return; exact original at both ends."""
    attack = min(3, max(1, round(frames * 0.17)))
    release = min(5, max(1, round(frames * 0.28)))
    value = min(index / attack, (frames - 1 - index) / release, 1.0)
    value = max(0.0, value)
    return value * value * (3 - 2 * value)


def make_insert(
    source: Path,
    first: int,
    frames: int,
    anchor_frame: int,
    fps: int,
    crop_box: list[int],
    art_path: Path,
    mask_path: Path,
    output: Path,
    mode: str = "dissolve",
) -> dict:
    """Extract source frames and propagate from the middle in both directions.

    Flow is CPU DIS at 384 square, one thread; diffusion/segmentation are separate
    P100a jobs. Zero-confidence areas revert to the live frame. A transported mask
    is an estimate, not a fresh segmentation of each moving frame.
    """
    if mode not in ("dissolve", "sweep") or not first <= anchor_frame < first + frames:
        raise ValueError("invalid mode or anchor")
    cv2.setNumThreads(1)
    output.mkdir(parents=True, exist_ok=True)
    started, cpu_started = time.perf_counter(), time.process_time()
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            "-threads",
            "1",
            "-i",
            str(source),
            "-vf",
            f"select='between(n,{first},{first + frames - 1})'",
            "-fps_mode",
            "passthrough",
            "-frames:v",
            str(frames),
            "-threads",
            "1",
            str(output / "source-%02d.png"),
        ],
        check=True,
    )
    x0, y0, width, height = crop_box
    size, flow_size = 1024, 384

    def read(index):
        full = np.asarray(
            Image.open(output / f"source-{index + 1:02d}.png").convert("RGB")
        )
        if min(x0, y0) < 0 or x0 + width > full.shape[1] or y0 + height > full.shape[0]:
            raise ValueError("crop outside normalized source")
        crop = cv2.resize(full[y0 : y0 + height, x0 : x0 + width], (size, size))
        gray = cv2.resize(
            cv2.cvtColor(crop, cv2.COLOR_RGB2GRAY), (flow_size, flow_size)
        )
        return full, gray

    _, ref = read(anchor_frame - first)
    art = np.asarray(Image.open(art_path).convert("RGB").resize((size, size)))
    mask = np.asarray(Image.open(mask_path).convert("L").resize((size, size))) > 0
    alpha = np.minimum(
        cv2.distanceTransform(mask.astype("uint8"), cv2.DIST_L2, 5) / 8, 1
    )
    flow = cv2.DISOpticalFlow_create(cv2.DISOPTICAL_FLOW_PRESET_FAST)
    sy, sx = np.mgrid[:flow_size, :flow_size].astype("float32")
    yy, xx = np.mgrid[:size, :size].astype("float32")
    records = []
    for index in range(frames):
        full, gray = read(index)
        tick, cpu = time.perf_counter(), time.process_time()
        backward = flow.calc(gray, ref, None)
        forward = flow.calc(ref, gray, None)
        mx, my = sx + backward[..., 0], sy + backward[..., 1]
        mapped = cv2.remap(forward, mx, my, cv2.INTER_LINEAR)
        valid = (mx >= 0) & (mx < flow_size - 1) & (my >= 0) & (my < flow_size - 1)
        confidence = cv2.resize(
            np.clip(1 - np.linalg.norm(backward + mapped, axis=2) / 3, 0, 1) * valid,
            (size, size),
        )
        displacement = cv2.resize(backward, (size, size)) * (size / flow_size)
        map_x, map_y = xx + displacement[..., 0], yy + displacement[..., 1]
        warped = cv2.remap(
            art, map_x, map_y, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT
        )
        moved_alpha = cv2.remap(alpha, map_x, map_y, cv2.INTER_LINEAR)
        strength = envelope(index, frames)
        matte = moved_alpha * confidence * strength
        if mode == "sweep" and index < 4:
            # A broad upward reveal; the narrow warm rim is confined to the person.
            threshold = 1.2 - 1.5 * index / 3
            reveal = np.clip((yy / size - threshold) / 0.18 + 0.5, 0, 1)
            matte = moved_alpha * confidence * reveal * min(index, 1)
            rim = np.exp(-(((yy / size - threshold) / 0.035) ** 2))[..., None]
            warped = np.clip(
                warped.astype("float32") + rim * np.array([24, 18, 6]), 0, 255
            )
        bigalpha = cv2.resize(matte, (width, height))[..., None]
        bigart = cv2.resize(warped, (width, height), interpolation=cv2.INTER_CUBIC)
        result = full.copy()
        result[y0 : y0 + height, x0 : x0 + width] = np.rint(
            full[y0 : y0 + height, x0 : x0 + width] * (1 - bigalpha) + bigart * bigalpha
        ).astype("uint8")
        # Exact before encoding: every zero-alpha pixel keeps this frame's source.
        unchanged = bigalpha[..., 0] == 0
        assert np.array_equal(
            result[y0 : y0 + height, x0 : x0 + width][unchanged],
            full[y0 : y0 + height, x0 : x0 + width][unchanged],
        )
        if index in (0, frames - 1):
            assert np.array_equal(result, full)
        records.append(
            dict(
                frame=index,
                opacity=strength,
                flow_blend_s=time.perf_counter() - tick,
                cpu_s=time.process_time() - cpu,
                confidence=float(confidence[moved_alpha > 0.5].mean()),
            )
        )
        Image.fromarray(result).save(output / f"frame-{index + 1:02d}.png")
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            "-framerate",
            str(fps),
            "-i",
            str(output / "frame-%02d.png"),
            "-frames:v",
            str(frames),
            "-c:v",
            "libx264",
            "-threads",
            "2",
            "-crf",
            "14",
            "-pix_fmt",
            "yuv420p",
            "-vf",
            "scale=out_color_matrix=bt709:out_range=tv",
            "-colorspace",
            "bt709",
            "-color_primaries",
            "bt709",
            "-color_trc",
            "bt709",
            "-movflags",
            "+faststart",
            str(output / "insert.mp4"),
        ],
        check=True,
    )
    result = dict(
        source=str(source),
        first=first,
        anchor=anchor_frame,
        frames=frames,
        fps=fps,
        mode=mode,
        art=str(art_path),
        mask=str(mask_path),
        crop=crop_box,
        elapsed_s=time.perf_counter() - started,
        python_cpu_s=time.process_time() - cpu_started,
        records=records,
    )
    (output / "metrics.json").write_text(json.dumps(result, indent=2))
    return result
