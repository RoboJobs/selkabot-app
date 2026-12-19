"""Planner contracts shared by shot planners and the acceptance evaluator.

This module deliberately has no ROS, MoveIt, Drake, or robot connection
dependency.  It defines the immutable, SI-unit boundary described in
``docs/design/feature/camera-shot-planner-contract.md``.  Planner adapters must
return a complete :class:`PlanResult` or raise :class:`PlanningError`.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

import numpy as np

JOINT_COUNT = 6
ROTATION_SHAPE = (3, 3)


class PlanningError(RuntimeError):
    """No trajectory satisfies a planning request."""


class UnsupportedRequest(PlanningError):
    """A planner cannot honor a populated request field."""


def _array(value: Any, shape: tuple[int, ...], name: str) -> np.ndarray:
    array = np.array(value, dtype=float, copy=True)
    if array.shape != shape:
        raise ValueError(f"{name} must have shape {shape}, got {array.shape}")
    if not np.isfinite(array).all():
        raise ValueError(f"{name} must contain only finite values")
    array.setflags(write=False)
    return array


def _positive(value: float, name: str) -> float:
    value = float(value)
    if not np.isfinite(value) or value <= 0:
        raise ValueError(f"{name} must be positive")
    return value


def _nonnegative(value: float, name: str) -> float:
    value = float(value)
    if not np.isfinite(value) or value < 0:
        raise ValueError(f"{name} must be nonnegative")
    return value


def _rotation(value: Any, name: str) -> np.ndarray:
    rotation = _array(value, ROTATION_SHAPE, name)
    if not np.allclose(rotation.T @ rotation, np.eye(3), atol=1e-6):
        raise ValueError(f"{name} must be an orthonormal rotation matrix")
    if not np.isclose(np.linalg.det(rotation), 1.0, atol=1e-6):
        raise ValueError(f"{name} must have determinant +1")
    return rotation


def _transform(value: Any, name: str) -> np.ndarray:
    transform = _array(value, (4, 4), name)
    if not np.allclose(transform[3], [0.0, 0.0, 0.0, 1.0], atol=1e-8):
        raise ValueError(f"{name} must be a homogeneous transform")
    if not np.allclose(transform[:3, :3].T @ transform[:3, :3], np.eye(3), atol=1e-6):
        raise ValueError(f"{name} rotation must be orthonormal")
    if not np.isclose(np.linalg.det(transform[:3, :3]), 1.0, atol=1e-6):
        raise ValueError(f"{name} rotation must have determinant +1")
    return transform


@dataclass(frozen=True)
class Goal:
    """A camera keyframe and a reachable joint witness, in SI units."""

    t: float
    joints: np.ndarray
    pos: np.ndarray
    rot: np.ndarray
    stop: bool
    position_tolerance: float = 0.005
    pointing_tolerance: float = 0.0087

    def __post_init__(self) -> None:
        object.__setattr__(self, "t", _nonnegative(self.t, "goal.t"))
        object.__setattr__(
            self, "joints", _array(self.joints, (JOINT_COUNT,), "goal.joints")
        )
        object.__setattr__(self, "pos", _array(self.pos, (3,), "goal.pos"))
        object.__setattr__(self, "rot", _rotation(self.rot, "goal.rot"))
        if not isinstance(self.stop, (bool, np.bool_)):
            raise ValueError("goal.stop must be boolean")
        object.__setattr__(
            self,
            "position_tolerance",
            _nonnegative(self.position_tolerance, "goal.position_tolerance"),
        )
        object.__setattr__(
            self,
            "pointing_tolerance",
            _nonnegative(self.pointing_tolerance, "goal.pointing_tolerance"),
        )


@dataclass(frozen=True)
class Trajectory:
    """Uniformly sampled joint trajectory with explicit derivatives."""

    t: np.ndarray
    q: np.ndarray
    v: np.ndarray
    a: np.ndarray

    def __post_init__(self) -> None:
        times = np.array(self.t, dtype=float, copy=True)
        if times.ndim != 1 or len(times) < 2:
            raise ValueError("trajectory.t must contain at least two samples")
        if not np.isfinite(times).all() or not np.isclose(times[0], 0.0):
            raise ValueError("trajectory.t must be finite and start at zero")
        steps = np.diff(times)
        if (steps <= 0).any() or not np.allclose(steps, steps[0], rtol=1e-6, atol=1e-9):
            raise ValueError("trajectory.t must be strictly increasing and uniform")
        for name, value in (
            ("trajectory.t", times),
            ("trajectory.q", self.q),
            ("trajectory.v", self.v),
            ("trajectory.a", self.a),
        ):
            shape = times.shape if name.endswith(".t") else (len(times), JOINT_COUNT)
            checked = _array(value, shape, name)
            object.__setattr__(self, name.rsplit(".", 1)[1], checked)


@dataclass(frozen=True)
class Limits:
    """Hard motion limits in the robot base frame and SI units."""

    joint_lower: np.ndarray
    joint_upper: np.ndarray
    joint_speed: np.ndarray
    joint_acceleration: np.ndarray
    joint_jerk: np.ndarray | None
    camera_speed: float
    workspace: np.ndarray

    def __post_init__(self) -> None:
        for name in ("joint_lower", "joint_upper", "joint_speed", "joint_acceleration"):
            object.__setattr__(
                self,
                name,
                _array(getattr(self, name), (JOINT_COUNT,), f"limits.{name}"),
            )
        if self.joint_jerk is not None:
            object.__setattr__(
                self,
                "joint_jerk",
                _array(self.joint_jerk, (JOINT_COUNT,), "limits.joint_jerk"),
            )
        object.__setattr__(
            self, "camera_speed", _positive(self.camera_speed, "limits.camera_speed")
        )
        object.__setattr__(
            self, "workspace", _array(self.workspace, (2, 3), "limits.workspace")
        )
        if (self.joint_lower >= self.joint_upper).any():
            raise ValueError("limits.joint_lower must be below joint_upper")
        for name in ("joint_speed", "joint_acceleration"):
            if (getattr(self, name) <= 0).any():
                raise ValueError(f"limits.{name} must be positive")
        if self.joint_jerk is not None and (self.joint_jerk <= 0).any():
            raise ValueError("limits.joint_jerk must be positive")
        if (self.workspace[0] >= self.workspace[1]).any():
            raise ValueError("limits.workspace lower bounds must be below upper bounds")


@dataclass(frozen=True)
class Reference:
    """An existing trajectory and its permitted camera-space deviation."""

    trajectory: Trajectory
    max_position_deviation: float
    max_rotation_deviation: float | None

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "max_position_deviation",
            _nonnegative(
                self.max_position_deviation, "reference.max_position_deviation"
            ),
        )
        if self.max_rotation_deviation is not None:
            object.__setattr__(
                self,
                "max_rotation_deviation",
                _nonnegative(
                    self.max_rotation_deviation, "reference.max_rotation_deviation"
                ),
            )


@dataclass(frozen=True)
class CollisionObject:
    """One immutable collision shape: in the base frame, or on a robot link.

    ``dimensions`` in metres: box (x, y, z), sphere (radius), cylinder (radius,
    length along z), mesh (scale x, y, z), convex (its corners, N x 3).
    ``clearance`` replaces the general clearance for this one object."""

    object_id: str
    shape: str
    pose: np.ndarray
    dimensions: np.ndarray
    mesh_uri: str | None = None
    link: str | None = None  # attached to this robot link; pose is then in its frame
    clearance: float | None = None

    def __post_init__(self) -> None:
        if not self.object_id:
            raise ValueError("collision object_id must be nonempty")
        if self.shape not in {"box", "sphere", "cylinder", "mesh", "convex"}:
            raise ValueError(
                "collision shape must be box, sphere, cylinder, mesh, or convex"
            )
        if self.clearance is not None:
            _nonnegative(self.clearance, "collision.clearance")
        object.__setattr__(self, "pose", _transform(self.pose, "collision.pose"))
        dimensions = np.array(self.dimensions, dtype=float, copy=True)
        if self.shape == "convex":
            if (
                dimensions.ndim != 2
                or dimensions.shape[1] != 3
                or len(dimensions) < 4
                or not np.isfinite(dimensions).all()
            ):
                raise ValueError("a convex shape needs at least four finite corners")
            dimensions.setflags(write=False)
            object.__setattr__(self, "dimensions", dimensions)
            return
        if (
            dimensions.ndim != 1
            or len(dimensions) == 0
            or not np.isfinite(dimensions).all()
        ):
            raise ValueError("collision dimensions must be a finite nonempty vector")
        if (dimensions <= 0).any():
            raise ValueError("collision dimensions must be positive")
        expected = {"box": 3, "sphere": 1, "cylinder": 2, "mesh": 3}[self.shape]
        if len(dimensions) != expected:
            raise ValueError(f"a {self.shape} needs {expected} dimension(s)")
        dimensions.setflags(write=False)
        object.__setattr__(self, "dimensions", dimensions)
        if self.shape == "mesh" and not self.mesh_uri:
            raise ValueError("mesh collision objects require mesh_uri")


@dataclass(frozen=True)
class SceneSnapshot:
    """Versioned collision inputs shared by planner and independent checker."""

    model_hash: str
    base_frame: str
    revision: str
    objects: tuple[CollisionObject, ...]
    allowed_collision_pairs: tuple[tuple[str, str], ...] = ()
    padding: float = 0.0

    def __post_init__(self) -> None:
        if not self.model_hash or not self.base_frame or not self.revision:
            raise ValueError("scene requires model_hash, base_frame, and revision")
        if any(not isinstance(item, CollisionObject) for item in self.objects):
            raise TypeError("scene.objects must contain CollisionObject instances")
        if self.padding < 0 or not np.isfinite(self.padding):
            raise ValueError("scene.padding must be nonnegative")
        object_ids = [item.object_id for item in self.objects]
        if len(set(object_ids)) != len(object_ids):
            raise ValueError("scene object ids must be unique")
        for pair in self.allowed_collision_pairs:
            # The other name may be a robot link, e.g. the base on its pedestal.
            if len(pair) != 2 or not set(pair) & set(object_ids):
                raise ValueError("allowed collision pairs must name a scene object")


@dataclass(frozen=True)
class PlanRequest:
    """A complete planner request; geometry is expressed in the robot base frame."""

    robot_urdf: str
    goals: tuple[Goal, ...]
    limits: Limits
    roll: float
    roll_tolerance: float
    sample_period: float
    reference: Reference | None = None
    subjects: np.ndarray | None = None
    aim_tolerance: float = 0.0175
    max_stretch: float = 0.0
    scene: SceneSnapshot | None = None
    min_clearance: float = 0.0
    deadline: float = 30.0

    def __post_init__(self) -> None:
        if not isinstance(self.robot_urdf, str) or not self.robot_urdf:
            raise ValueError("robot_urdf must be a nonempty string")
        if len(self.goals) < 2:
            raise ValueError("at least two goals are required")
        if any(not isinstance(goal, Goal) for goal in self.goals):
            raise TypeError("goals must contain Goal instances")
        if any(a.t >= b.t for a, b in zip(self.goals, self.goals[1:])):
            raise ValueError("goal times must be strictly increasing")
        if self.goals[0].t != 0:
            raise ValueError("the first goal must be at t = 0")
        for index, goal in enumerate(self.goals):
            low, high = self.limits.joint_lower, self.limits.joint_upper
            if (goal.joints < low).any() or (goal.joints > high).any():
                raise ValueError(f"goal {index} joints are outside the joint limits")
        if self.reference is not None and not isinstance(self.reference, Reference):
            raise TypeError("reference must be a Reference")
        if self.scene is not None and not isinstance(self.scene, SceneSnapshot):
            raise TypeError("scene must be a SceneSnapshot")
        object.__setattr__(self, "roll", float(self.roll))
        object.__setattr__(
            self, "roll_tolerance", _nonnegative(self.roll_tolerance, "roll_tolerance")
        )
        object.__setattr__(
            self, "sample_period", _positive(self.sample_period, "sample_period")
        )
        object.__setattr__(
            self, "aim_tolerance", _nonnegative(self.aim_tolerance, "aim_tolerance")
        )
        object.__setattr__(
            self, "max_stretch", _nonnegative(self.max_stretch, "max_stretch")
        )
        object.__setattr__(
            self, "min_clearance", _nonnegative(self.min_clearance, "min_clearance")
        )
        object.__setattr__(self, "deadline", _positive(self.deadline, "deadline"))
        if self.subjects is not None:
            subjects = np.array(self.subjects, dtype=float, copy=True)
            if subjects.ndim != 2 or subjects.shape[1] != 3 or len(subjects) == 0:
                raise ValueError("subjects must have shape (M, 3) with M > 0")
            if not np.isfinite(subjects).all():
                raise ValueError("subjects must contain only finite values")
            subjects.setflags(write=False)
            object.__setattr__(self, "subjects", subjects)
        if self.min_clearance > 0 and self.scene is None:
            raise ValueError("min_clearance requires a scene")


@dataclass(frozen=True)
class PlanResult:
    """A complete trajectory and the times at which goals are reached."""

    trajectory: Trajectory
    keyframe_times: np.ndarray
    info: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        times = _array(
            self.keyframe_times, (len(self.keyframe_times),), "keyframe_times"
        )
        if len(times) < 2 or not np.isclose(times[0], 0.0):
            raise ValueError(
                "keyframe_times must contain at least two entries and start at zero"
            )
        if (np.diff(times) <= 0).any():
            raise ValueError("keyframe_times must be strictly increasing")
        if times[-1] > self.trajectory.t[-1] + 1e-9:
            raise ValueError("keyframe_times cannot exceed trajectory duration")
        object.__setattr__(self, "keyframe_times", times)


class Planner(ABC):
    """Planning-only adapter interface."""

    @abstractmethod
    def plan(self, request: PlanRequest) -> PlanResult:
        """Return a complete result or raise a PlanningError."""

    def close(self) -> None:
        """Release planner-owned resources."""

    def __enter__(self) -> "Planner":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()
