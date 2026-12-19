"""Does the picture show what it should? Projection of people into the final frame.

Solver success and a correct aim do not show that heads and bodies fit. Here the
people's landmark regions (a point and a radius for everything unknown about it)
are projected through the calibrated camera, the crop and the portrait rotation,
along the whole path, and compared with a framing policy.

Output coordinates are 0..1 from the top left of the finished picture.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import cv2
import numpy as np
import yaml

from sw.robot.robot_model import MODELS_DIR
from sw.robot.trajectory_evaluator import EvaluationCheck, _worst

# What has to be visible for each coverage, top landmark first.
COVERAGE = {
    "head": ("head_top", "nose"),
    "upper_body": ("head_top", "nose", "shoulders", "hips"),
    "full_body": ("head_top", "nose", "shoulders", "hips", "feet"),
}


@dataclass(frozen=True, eq=False)
class CameraView:
    """One camera mode. ``crop`` is (left, top, right, bottom) of the sensor image
    that is kept, as fractions. ``measured`` is False for datasheet values."""

    mode: str
    width: int
    height: int
    matrix: np.ndarray
    distortion: np.ndarray
    crop: tuple[float, float, float, float] = (0.0, 0.0, 1.0, 1.0)
    measured: bool = False

    def __post_init__(self) -> None:
        matrix = np.array(self.matrix, dtype=float)
        distortion = np.array(self.distortion, dtype=float)
        if matrix.shape != (3, 3) or not np.isfinite(matrix).all():
            raise ValueError("matrix must be 3 x 3 and finite")
        if matrix[0, 0] <= 0 or matrix[1, 1] <= 0:
            raise ValueError("focal lengths must be positive")
        if distortion.shape not in {(4,), (5,), (8,)}:
            raise ValueError("distortion must have 4, 5 or 8 coefficients")
        if self.width <= 0 or self.height <= 0:
            raise ValueError("image size must be positive")
        left, top, right, bottom = self.crop
        if not (0 <= left < right <= 1 and 0 <= top < bottom <= 1):
            raise ValueError("crop must be (left, top, right, bottom) within 0..1")
        matrix.setflags(write=False)
        distortion.setflags(write=False)
        object.__setattr__(self, "matrix", matrix)
        object.__setattr__(self, "distortion", distortion)
        # Beyond the image corners a distortion polynomial folds back and would
        # put far-off points inside the picture.
        w, h = self.width, self.height
        edge = np.array([[0, 0], [w, 0], [0, h], [w, h]], dtype=float)
        rays = self.undistort(edge)
        object.__setattr__(self, "_widest", float(np.hypot(*rays.T).max()) * 1.02)

    def undistort(self, pixels: np.ndarray) -> np.ndarray:
        """Pixels (N, 2) -> (x/z, y/z) in the optical frame."""
        pixels = np.asarray(pixels, dtype=float).reshape(-1, 1, 2)
        return cv2.undistortPoints(pixels, self.matrix, self.distortion).reshape(-1, 2)

    def project(self, points: np.ndarray, roll: float) -> np.ndarray:
        """Optical-frame points (..., 3) -> output coordinates (..., 2); NaN when
        behind the camera or outside the lens. A portrait shot (camera rolled
        90 deg) is turned upright in the finished video."""
        points = np.asarray(points, dtype=float)
        flat = points.reshape(-1, 3)
        z = flat[:, 2]
        with np.errstate(divide="ignore", invalid="ignore"):
            seen = (z > 1e-6) & (np.hypot(flat[:, 0], flat[:, 1]) / z <= self._widest)
        out = np.full((len(flat), 2), np.nan)
        if seen.any():
            zero = np.zeros(3)
            pixels, _ = cv2.projectPoints(
                flat[seen], zero, zero, self.matrix, self.distortion
            )
            uv = pixels.reshape(-1, 2) / [self.width, self.height]
            left, top, right, bottom = self.crop
            uv = (uv - [left, top]) / [right - left, bottom - top]
            out[seen] = uv
        if _is_portrait(roll):
            out = np.stack([1 - out[:, 1], out[:, 0]], axis=1)
        return out.reshape(*points.shape[:-1], 2)


def _is_portrait(roll: float) -> bool:
    if abs(roll) < 1e-6:
        return False
    if abs(roll - math.pi / 2) < 1e-6:
        return True
    raise ValueError("the output is only defined for a roll of 0 or 90 deg")


@dataclass(frozen=True)
class SubjectRegion:
    """One person: landmark -> (base-frame point, radius in metres). The radius
    covers depth, detection and the movement allowed after the observation."""

    person_id: str
    landmarks: Mapping[str, tuple[np.ndarray, float]]

    def __post_init__(self) -> None:
        if not self.person_id or not self.landmarks:
            raise ValueError("a subject needs an id and landmarks")
        checked = {}
        for name, (point, radius) in self.landmarks.items():
            point = np.array(point, dtype=float)
            if point.shape != (3,) or not np.isfinite(point).all():
                raise ValueError(f"{name}: needs a finite point")
            if not np.isfinite(radius) or radius < 0:
                raise ValueError(f"{name}: radius must be nonnegative")
            point.setflags(write=False)
            checked[name] = (point, float(radius))
        object.__setattr__(self, "landmarks", checked)


@dataclass(frozen=True)
class FramingRule:
    """What the picture must show during one part of the shot (fractions 0..1)."""

    coverage: str = "head"
    start: float = 0.0
    end: float = 1.0
    anchor: tuple[float, float] | None = None  # where the group's centre belongs
    anchor_tolerance: float = 0.03
    size: tuple[float, float] | None = None  # top to lowest landmark / picture height

    def __post_init__(self) -> None:
        if self.coverage not in COVERAGE:
            raise ValueError(f"coverage must be one of {tuple(COVERAGE)}")
        if not 0 <= self.start < self.end <= 1:
            raise ValueError("rule times must satisfy 0 <= start < end <= 1")
        if self.size is not None and not 0 < self.size[0] < self.size[1]:
            raise ValueError("size must be (smallest, largest)")


@dataclass(frozen=True)
class FramingPolicy:
    """Version 1 of the optional ``framing`` block."""

    rules: tuple[FramingRule, ...] = (FramingRule(),)
    margin: float = 0.05  # of the picture, kept free at every edge

    def __post_init__(self) -> None:
        if not self.rules:
            raise ValueError("a framing policy needs at least one rule")
        if not 0 <= self.margin < 0.5:
            raise ValueError("margin must be in [0, 0.5)")


def policy_from_dict(raw: Any) -> FramingPolicy:
    if not isinstance(raw, dict) or raw.get("version") != 1:
        raise ValueError("framing: version must be 1")
    unknown = set(raw) - {"version", "margin", "rules"}
    if unknown:
        raise ValueError(f"framing: unknown key(s) {sorted(unknown)}")
    rules = []
    for item in raw.get("rules", [{}]):
        item = dict(item)
        for key in ("anchor", "size"):
            if item.get(key) is not None:
                item[key] = tuple(float(x) for x in item[key])
        try:
            rules.append(FramingRule(**item))
        except TypeError as exc:
            raise ValueError(f"framing: {exc}") from None
    return FramingPolicy(tuple(rules), float(raw.get("margin", 0.05)))


def aim_points(
    subjects: tuple[SubjectRegion, ...], policy: FramingPolicy
) -> np.ndarray:
    """One point per person to aim at: the middle of the widest coverage."""
    widest = max((COVERAGE[r.coverage] for r in policy.rules), key=len)
    points = []
    for person in subjects:
        missing = [name for name in widest if name not in person.landmarks]
        if missing:
            raise ValueError(f"{person.person_id}: {', '.join(missing)} not observed")
        ends = [person.landmarks[name][0] for name in (widest[0], widest[-1])]
        points.append(np.mean(ends, axis=0))
    return np.array(points)


def _extent(view, positions, rotations, roll, point, radius) -> tuple[np.ndarray, ...]:
    """Output box (N, 2), (N, 2) around a sphere, on the safe side: its four
    extremes are taken at its nearest depth."""
    centre = np.einsum("nji,nj->ni", rotations, point - positions)
    offsets = radius * np.array([[1, 0, 0], [-1, 0, 0], [0, 1, 0], [0, -1, 0]], float)
    corners = np.repeat(centre[:, None], 4, axis=1) + offsets
    corners[..., 2] -= radius
    uv = view.project(corners, roll)
    return uv.min(axis=1), uv.max(axis=1)  # NaN when any part is not visible


def evaluate_framing(
    t: np.ndarray,
    positions: np.ndarray,
    rotations: np.ndarray,
    view: CameraView,
    roll: float,
    policy: FramingPolicy,
    subjects: tuple[SubjectRegion, ...],
) -> tuple[EvaluationCheck, ...]:
    """Checks for the evaluator's report, over every given camera pose."""
    if not subjects:
        raise ValueError("no subjects to frame")
    checks = []
    for number, rule in enumerate(policy.rules):
        label = f"framing {number + 1} ({rule.coverage})"
        part = (t >= rule.start * t[-1] - 1e-9) & (t <= rule.end * t[-1] + 1e-9)
        names = COVERAGE[rule.coverage]
        absent = [
            f"{s.person_id}: {name}"
            for s in subjects
            for name in names
            if name not in s.landmarks
        ]
        if absent or not part.any():
            # Never claim a body part fits that nobody measured.
            detail = f"not observed: {', '.join(absent)}" if absent else "no samples"
            checks.append(EvaluationCheck(label, "fail", None, None, None, detail))
            continue
        times, where = t[part], (positions[part], rotations[part])
        lows, highs, owners = [], [], []
        for person in subjects:
            for name in names:
                low, high = _extent(view, *where, roll, *person.landmarks[name])
                lows.append(low)
                highs.append(high)
                owners.append(f"{person.person_id} {name}")
        low, high = np.array(lows), np.array(highs)  # (regions, times, 2)
        outside = np.maximum(policy.margin - low, high - (1 - policy.margin))
        outside = np.where(np.isnan(outside), np.inf, outside).max(axis=2)
        i = int(np.argmax(outside.max(axis=1)))
        over = np.minimum(outside.max(axis=0), 1.0)
        checks.append(
            _worst(label, np.maximum(over, 0), 0.0, times, owners[i], absolute=1e-9)
        )
        group_low, group_high = low.min(axis=0), high.max(axis=0)
        if rule.anchor is not None:
            off = np.abs((group_low + group_high) / 2 - rule.anchor).max(axis=1)
            off = np.where(np.isnan(off), 1.0, off)
            checks.append(_worst(f"{label} anchor", off, rule.anchor_tolerance, times))
        if rule.size is not None:
            size = group_high[:, 1] - group_low[:, 1]
            off = np.maximum(rule.size[0] - size, size - rule.size[1])
            off = np.where(np.isnan(off), 1.0, np.maximum(off, 0))
            checks.append(_worst(f"{label} size", off, 0.0, times, absolute=1e-9))
    return tuple(checks)


def contact_sheet(
    positions: np.ndarray,
    rotations: np.ndarray,
    view: CameraView,
    roll: float,
    policy: FramingPolicy,
    subjects: tuple[SubjectRegion, ...],
    *,
    frames: int = 6,
    height: int = 270,
) -> np.ndarray:
    """A BGR image with the predicted picture at several times of the shot."""
    left, top, right, bottom = view.crop
    aspect = view.width * (right - left) / (view.height * (bottom - top))
    width = round(height / aspect if _is_portrait(roll) else height * aspect)
    size = np.array([width, height])
    picks = np.linspace(0, len(positions) - 1, frames).round().astype(int)
    tiles = []
    for i in picks:
        tile = np.full((height, width, 3), 40, np.uint8)
        border = (policy.margin * size).astype(int)
        cv2.rectangle(tile, tuple(border), tuple(size - border - 1), (90, 90, 90), 1)
        for person in subjects:
            for point, radius in person.landmarks.values():
                low, high = _extent(
                    view, positions[[i]], rotations[[i]], roll, point, radius
                )
                if np.isnan(low).any() or np.isnan(high).any():
                    continue
                ok = (low >= policy.margin).all() and (high <= 1 - policy.margin).all()
                box = np.clip(np.concatenate([low[0], high[0]]), -1, 2)
                a, b = (box[:2] * size).astype(int), (box[2:] * size).astype(int)
                color = (120, 220, 120) if ok else (60, 60, 230)
                cv2.rectangle(tile, tuple(map(int, a)), tuple(map(int, b)), color, 2)
        tiles.append(cv2.copyMakeBorder(tile, 2, 2, 2, 2, cv2.BORDER_CONSTANT))
    return np.hstack(tiles)


@dataclass(frozen=True)
class CameraSetup:
    """The robot camera's views and where people stand (models/fpv_camera.yaml)."""

    preview: CameraView
    recording: CameraView
    region: Any  # target_aware.StandingRegion
    revision: str

    @property
    def measured(self) -> bool:
        parts = (self.preview, self.recording, self.region)
        return all(part.measured for part in parts)


def load_camera_setup(path: Path = MODELS_DIR / "fpv_camera.yaml") -> CameraSetup:
    import hashlib

    from sw.robot.target_aware import StandingRegion

    text = Path(path).read_text(encoding="utf-8")
    raw = yaml.safe_load(text)
    views = [
        CameraView(
            mode=item["mode"],
            width=int(item["width"]),
            height=int(item["height"]),
            matrix=np.array(
                [[item["fx"], 0, item["cx"]], [0, item["fy"], item["cy"]], [0, 0, 1]]
            ),
            distortion=np.array(item["distortion"]),
            crop=tuple(item.get("crop", (0, 0, 1, 1))),
            measured=bool(item["measured"]),
        )
        for item in (raw["preview"], raw["recording"])
    ]
    digest = hashlib.sha256(text.encode()).hexdigest()[:12]
    return CameraSetup(*views, StandingRegion(**raw["region"]), digest)
