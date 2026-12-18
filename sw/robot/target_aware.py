"""Target observation and pre-take camera re-aiming primitives.

The module intentionally stops at metric observations and a planning request.
It does not run a neural network or track a person during execution.  A pose
runtime supplies pixel landmarks; this module turns those landmarks into a
frozen base-frame snapshot using calibrated camera geometry, then prepares a
request for the selected shot before the take.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol, Sequence

import numpy as np

from sw.robot.planner_contract import Goal, PlanningError, PlanRequest


def _readonly(value: Any, shape: tuple[int, ...], name: str) -> np.ndarray:
    array = np.array(value, dtype=float, copy=True)
    if array.shape != shape:
        raise ValueError(f"{name} must have shape {shape}, got {array.shape}")
    if not np.isfinite(array).all():
        raise ValueError(f"{name} must contain only finite values")
    array.setflags(write=False)
    return array


@dataclass(frozen=True)
class CameraCalibration:
    """Pinhole intrinsics and camera-to-robot-base transform."""

    intrinsics: np.ndarray
    camera_to_base: np.ndarray

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "intrinsics", _readonly(self.intrinsics, (3, 3), "intrinsics")
        )
        object.__setattr__(
            self,
            "camera_to_base",
            _readonly(self.camera_to_base, (4, 4), "camera_to_base"),
        )
        if not np.isclose(self.camera_to_base[3], [0, 0, 0, 1]).all():
            raise ValueError("camera_to_base must be a homogeneous transform")
        if not np.isclose(
            self.camera_to_base[:3, :3].T @ self.camera_to_base[:3, :3],
            np.eye(3),
            atol=1e-6,
        ).all():
            raise ValueError("camera_to_base rotation must be orthonormal")

    def ray_in_base(self, pixel: Sequence[float]) -> tuple[np.ndarray, np.ndarray]:
        """Return camera origin and a unit ray for an undistorted pixel."""

        uv = _readonly(pixel, (2,), "pixel")
        ray_camera = np.linalg.solve(self.intrinsics, [uv[0], uv[1], 1.0])
        ray_camera /= np.linalg.norm(ray_camera)
        rotation = self.camera_to_base[:3, :3]
        ray_base = rotation @ ray_camera
        return self.camera_to_base[:3, 3].copy(), ray_base / np.linalg.norm(ray_base)


@dataclass(frozen=True)
class StandingPlane:
    """Plane used by the MVP metric reconstruction workflow."""

    point: np.ndarray
    normal: np.ndarray

    def __post_init__(self) -> None:
        object.__setattr__(self, "point", _readonly(self.point, (3,), "plane.point"))
        normal = np.asarray(self.normal, dtype=float)
        if normal.shape != (3,) or not np.isfinite(normal).all():
            raise ValueError("plane.normal must have shape (3,) and be finite")
        length = np.linalg.norm(normal)
        if length <= 1e-9:
            raise ValueError("plane.normal must be nonzero")
        object.__setattr__(
            self, "normal", _readonly(normal / length, (3,), "plane.normal")
        )

    def intersect(self, origin: np.ndarray, ray: np.ndarray) -> np.ndarray:
        denominator = float(self.normal @ ray)
        if abs(denominator) <= 1e-8:
            raise ValueError("pixel ray is parallel to standing plane")
        distance = float(self.normal @ (self.point - origin)) / denominator
        if distance <= 0:
            raise ValueError("standing plane is behind the camera ray")
        return origin + distance * ray


@dataclass(frozen=True)
class LandmarkObservation:
    name: str
    pixel: np.ndarray
    confidence: float

    def __post_init__(self) -> None:
        if not self.name:
            raise ValueError("landmark name must be nonempty")
        object.__setattr__(self, "pixel", _readonly(self.pixel, (2,), "landmark.pixel"))
        confidence = float(self.confidence)
        if not 0 <= confidence <= 1:
            raise ValueError("landmark confidence must be in [0, 1]")
        object.__setattr__(self, "confidence", confidence)


@dataclass(frozen=True)
class PersonObservation:
    person_id: str
    landmarks: tuple[LandmarkObservation, ...]
    timestamp: float

    def __post_init__(self) -> None:
        if not self.person_id or not self.landmarks:
            raise ValueError("person observations require an id and landmarks")
        if any(not isinstance(item, LandmarkObservation) for item in self.landmarks):
            raise TypeError("landmarks must contain LandmarkObservation values")
        if not np.isfinite(self.timestamp):
            raise ValueError("observation timestamp must be finite")


@dataclass(frozen=True)
class SubjectPoint:
    person_id: str
    head: np.ndarray
    body: np.ndarray | None
    uncertainty: float

    def __post_init__(self) -> None:
        if not self.person_id:
            raise ValueError("subject person_id must be nonempty")
        object.__setattr__(self, "head", _readonly(self.head, (3,), "subject.head"))
        if self.body is not None:
            object.__setattr__(self, "body", _readonly(self.body, (3,), "subject.body"))
        if not np.isfinite(self.uncertainty) or self.uncertainty < 0:
            raise ValueError("subject uncertainty must be nonnegative")


@dataclass(frozen=True)
class SubjectSnapshot:
    timestamp: float
    subjects: tuple[SubjectPoint, ...]
    source: str

    def __post_init__(self) -> None:
        if not self.subjects or not self.source:
            raise ValueError("subject snapshot requires subjects and source")
        if not np.isfinite(self.timestamp):
            raise ValueError("snapshot timestamp must be finite")

    @property
    def head_points(self) -> np.ndarray:
        points = np.array([subject.head for subject in self.subjects], dtype=float)
        points.setflags(write=False)
        return points

    @property
    def centroid(self) -> np.ndarray:
        point = np.mean(self.head_points, axis=0)
        point.setflags(write=False)
        return point


def aggregate_observations(
    observations: Sequence[PersonObservation],
) -> tuple[PersonObservation, ...]:
    """Robustly aggregate a short inference burst by tracker/person id."""

    grouped: dict[str, list[PersonObservation]] = {}
    for observation in observations:
        grouped.setdefault(observation.person_id, []).append(observation)
    aggregated: list[PersonObservation] = []
    for person_id, items in grouped.items():
        by_name: dict[str, list[LandmarkObservation]] = {}
        for item in items:
            for landmark in item.landmarks:
                by_name.setdefault(landmark.name, []).append(landmark)
        landmarks = tuple(
            LandmarkObservation(
                name,
                np.median(np.array([item.pixel for item in values]), axis=0),
                float(np.median([item.confidence for item in values])),
            )
            for name, values in by_name.items()
        )
        aggregated.append(
            PersonObservation(
                person_id, landmarks, max(item.timestamp for item in items)
            )
        )
    return tuple(aggregated)


def _landmark(person: PersonObservation, names: set[str]) -> LandmarkObservation | None:
    candidates = [item for item in person.landmarks if item.name in names]
    return max(candidates, key=lambda item: item.confidence, default=None)


def build_snapshot(
    observations: Sequence[PersonObservation],
    calibration: CameraCalibration,
    plane: StandingPlane,
    *,
    source: str,
    uncertainty: float,
    min_confidence: float = 0.5,
) -> SubjectSnapshot:
    """Project detected head/body landmarks onto the configured subject plane."""

    if uncertainty < 0 or not np.isfinite(uncertainty):
        raise ValueError("uncertainty must be nonnegative")
    subjects: list[SubjectPoint] = []
    for person in aggregate_observations(observations):
        head = _landmark(person, {"nose", "head", "left_eye", "right_eye"})
        if head is None or head.confidence < min_confidence:
            continue
        origin, ray = calibration.ray_in_base(head.pixel)
        head_base = plane.intersect(origin, ray)
        body = _landmark(person, {"chest", "shoulders", "hips", "body"})
        body_base = None
        if body is not None and body.confidence >= min_confidence:
            origin, ray = calibration.ray_in_base(body.pixel)
            body_base = plane.intersect(origin, ray)
        subjects.append(
            SubjectPoint(person.person_id, head_base, body_base, uncertainty)
        )
    if not subjects:
        raise PlanningError("no confident subject head could be reconstructed")
    timestamp = max(item.timestamp for item in observations)
    return SubjectSnapshot(timestamp, tuple(subjects), source)


class IKProvider(Protocol):
    def solve(
        self, position: np.ndarray, rotation: np.ndarray, seed: np.ndarray
    ) -> np.ndarray: ...


def look_at_rotation(
    position: np.ndarray,
    target: np.ndarray,
    roll: float,
    *,
    world_up: np.ndarray = np.array([0.0, 0.0, 1.0]),
) -> np.ndarray:
    """Construct a camera-to-base rotation with optical z aimed at target."""

    forward = np.asarray(target, dtype=float) - np.asarray(position, dtype=float)
    forward /= np.linalg.norm(forward)
    up = np.asarray(world_up, dtype=float)
    right = np.cross(forward, up)
    if np.linalg.norm(right) <= 1e-8:
        raise PlanningError("look-at target is parallel to the horizon reference")
    right /= np.linalg.norm(right)
    down = np.cross(forward, right)
    down /= np.linalg.norm(down)
    cosine, sine = np.cos(roll), np.sin(roll)
    rolled_right = cosine * right + sine * down
    rolled_down = -sine * right + cosine * down
    return np.column_stack((rolled_right, rolled_down, forward))


def reaim_request(
    request: PlanRequest, snapshot: SubjectSnapshot, ik: IKProvider
) -> PlanRequest:
    """Adapt a selected shot to the snapshot before execution.

    This changes the target orientation and re-solves each keyframe only for a
    seed/witness.  The selected planner still owns the whole-curve solution,
    timing, limits and collision validation; no target update occurs while the
    returned trajectory is executing.
    """

    target = snapshot.centroid
    goals: list[Goal] = []
    for index, goal in enumerate(request.goals):
        rotation = look_at_rotation(goal.pos, target, request.roll)
        try:
            joints = ik.solve(goal.pos, rotation, goal.joints)
        except Exception as exc:  # noqa: BLE001 - normalized at the planner boundary
            raise PlanningError(
                f"target adaptation IK failed at keyframe {index}"
            ) from exc
        goals.append(
            Goal(
                goal.t,
                joints,
                goal.pos,
                rotation,
                goal.stop,
                goal.position_tolerance,
                request.aim_tolerance,
            )
        )
    return PlanRequest(
        request.robot_urdf,
        tuple(goals),
        request.limits,
        request.roll,
        request.roll_tolerance,
        request.sample_period,
        reference=request.reference,
        subjects=snapshot.head_points,
        aim_tolerance=request.aim_tolerance,
        max_stretch=request.max_stretch,
        scene=request.scene,
        min_clearance=request.min_clearance,
        deadline=request.deadline,
    )
