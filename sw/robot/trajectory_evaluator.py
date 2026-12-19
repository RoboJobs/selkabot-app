"""Planner-independent acceptance checks.

Every check runs on the curve the controller will follow, also between samples,
not only at the samples. A check that could not be made is ``not_evaluated``,
never a pass. Nothing here contacts a robot.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Protocol

import numpy as np
from scipy.interpolate import PPoly
from scipy.spatial.transform import Rotation

from sw.robot import curve as curves
from sw.robot.legacy_trajectory import LegacyTrajectory
from sw.robot.planner_contract import Limits, PlanRequest, PlanResult, Trajectory

PASS, FAIL, NOT_EVALUATED = "pass", "fail", "not_evaluated"
NUMERICAL = 1e-6  # relative rounding allowance, the only slack given
TIME_TOLERANCE = 1e-6  # s
STOP_SPEED = 1e-3  # rad/s at a stop
PARTS = 5  # sub-intervals checked between two samples
COLLISION_STEP = math.radians(0.5)  # joint motion between two collision checks


class Kinematics(Protocol):
    def fk(self, q: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """Camera positions (N, 3) and rotations (N, 3, 3) for joints (N, 6)."""


@dataclass(frozen=True)
class SceneReport:
    """Collision result for a list of joint positions."""

    collision_free: bool
    clearance: float  # m: shapes were grown by this much for the check
    checked: int
    worst_index: int | None = None
    detail: str = ""


class SceneChecker(Protocol):
    def check_path(self, q: np.ndarray, min_clearance: float) -> SceneReport: ...


@dataclass(frozen=True)
class EvaluationCheck:
    name: str
    status: str
    measured: float | None = None
    limit: float | None = None
    at: float | None = None  # s: where the worst value is
    detail: str = ""
    required: bool = True

    def __post_init__(self) -> None:
        if self.status not in {PASS, FAIL, NOT_EVALUATED}:
            raise ValueError("status must be pass, fail, or not_evaluated")


@dataclass(frozen=True)
class EvaluationReport:
    checks: tuple[EvaluationCheck, ...]

    @property
    def passed(self) -> bool:
        """Nothing failed, and every required check was made."""
        return not self.problems

    @property
    def problems(self) -> tuple[EvaluationCheck, ...]:
        return tuple(
            c
            for c in self.checks
            if c.status == FAIL or (c.required and c.status == NOT_EVALUATED)
        )

    @property
    def unqualified(self) -> tuple[str, ...]:
        """Optional checks that were skipped: such a plan is not for production."""
        return tuple(c.name for c in self.checks if c.status == NOT_EVALUATED)

    def __getitem__(self, name: str) -> EvaluationCheck:
        return next(c for c in self.checks if c.name == name)

    def to_dict(self) -> list[dict]:
        return [
            {k: v for k, v in vars(c).items() if v not in (None, "")}
            for c in self.checks
        ]


def _worst(
    name: str, values: np.ndarray, limit: float, t: np.ndarray, detail="", absolute=0.0
) -> EvaluationCheck:
    """Check max(values) <= limit, where values[i] belongs to time t[i]."""
    i = int(np.argmax(values))
    measured = float(values[i])
    ok = measured <= limit * (1 + NUMERICAL) + absolute
    status = PASS if ok else FAIL
    return EvaluationCheck(name, status, measured, float(limit), float(t[i]), detail)


def _per_joint(
    name: str, values: np.ndarray, limits: np.ndarray, t: np.ndarray
) -> EvaluationCheck:
    """|values| against each joint's own limit, reported as a fraction of it."""
    ratio = np.abs(values) / limits
    joint = int(np.argmax(ratio.max(axis=0)))
    peak = float(np.abs(values[:, joint]).max())
    limit = math.degrees(limits[joint])
    detail = f"j{joint + 1}: {math.degrees(peak):.1f} of {limit:.1f} deg"
    return _worst(name, ratio[:, joint], 1.0, t, detail)


def angle_between(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    cross = np.linalg.norm(np.cross(a, b), axis=-1)
    return np.arctan2(cross, np.sum(a * b, axis=-1))


def roll_errors(rotations: np.ndarray, roll: float) -> np.ndarray:
    """|roll about the optical axis - roll| against the true horizon. A vertical
    optical axis has no horizon and counts as the largest possible error."""
    forward = rotations[:, :, 2]
    right = np.cross(forward, [0.0, 0.0, 1.0])
    down = np.cross(forward, right)
    x = rotations[:, :, 0]
    angle = np.arctan2(np.sum(x * down, axis=1), np.sum(x * right, axis=1)) - roll
    wrapped = np.abs((angle + np.pi) % (2 * np.pi) - np.pi)
    return np.where(np.linalg.norm(right, axis=1) < 1e-6, np.pi, wrapped)


def _limit_checks(
    limits: Limits, path: PPoly, t: np.ndarray, kin: Kinematics
) -> tuple[list[EvaluationCheck], np.ndarray, np.ndarray]:
    """Joint range and speed, workspace and camera speed, for any curve."""
    q = path(t)
    positions, rotations = kin.fk(q)
    outside = np.maximum(limits.joint_lower - q, q - limits.joint_upper).max(axis=1)
    box = np.maximum(
        limits.workspace[0] - positions, positions - limits.workspace[1]
    ).max(axis=1)
    speed = np.linalg.norm(np.diff(positions, axis=0), axis=1) / np.diff(t)
    checks = [
        _worst("joint position limits", np.maximum(outside, 0), 0.0, t, absolute=1e-9),
        _per_joint("joint speed", path(t, 1), limits.joint_speed, t),
        _worst("camera workspace", np.maximum(box, 0), 0.0, t, absolute=1e-6),
        _worst("camera speed", speed, limits.camera_speed, t[1:]),
    ]
    return checks, positions, rotations


def _scene_check(
    path: PPoly, checker: SceneChecker | None, min_clearance: float
) -> EvaluationCheck:
    name = "collision and clearance"
    if checker is None:
        return EvaluationCheck(name, NOT_EVALUATED, detail="no scene checker")
    t = curves.max_step_times(path, COLLISION_STEP)
    report = checker.check_path(path(t), min_clearance)
    if report.checked != len(t) or report.clearance < min_clearance:
        return EvaluationCheck(
            name,
            NOT_EVALUATED,
            detail=f"checked {report.checked} of {len(t)} positions with "
            f"{report.clearance} m clearance",
        )
    at = None if report.worst_index is None else float(t[report.worst_index])
    detail = report.detail
    if report.collision_free:
        sampled = f"{len(t)} positions, sampled"
        detail = f"{sampled}; {detail}" if detail else sampled
    status = PASS if report.collision_free else FAIL
    return EvaluationCheck(name, status, report.clearance, min_clearance, at, detail)


def evaluate(
    request: PlanRequest,
    result: PlanResult,
    kin: Kinematics,
    *,
    scene_checker: SceneChecker | None = None,
    min_clearance: float | None = None,
) -> EvaluationReport:
    """Judge a planned trajectory. ``min_clearance`` is for plans made without a
    scene, which are still checked against the real one."""
    trajectory, limits, goals = result.trajectory, request.limits, request.goals
    clearance = request.min_clearance if min_clearance is None else min_clearance
    path = curves.quintic(trajectory.t, trajectory.q, trajectory.v, trajectory.a)
    t = curves.subdivide(trajectory.t, PARTS)
    checks, positions, rotations = _limit_checks(limits, path, t, kin)
    checks.append(
        _per_joint("joint acceleration", path(t, 2), limits.joint_acceleration, t)
    )

    jerk = path(t, 3)
    if limits.joint_jerk is None:
        peak = math.degrees(float(np.abs(jerk).max()))
        checks.append(
            EvaluationCheck(
                "joint jerk",
                NOT_EVALUATED,
                detail=f"no limit given; peak {peak:.0f} deg/s3",
                required=False,
            )
        )
    else:
        checks.append(_per_joint("joint jerk", jerk, limits.joint_jerk, t))

    # Samples whose v does not belong to q make the controller wiggle between them.
    step = trajectory.t[1] - trajectory.t[0]
    if len(trajectory.t) > 2:
        slope = (trajectory.q[2:] - trajectory.q[:-2]) / (2 * step)
        checks.append(
            _per_joint(
                "velocity matches positions",
                trajectory.v[1:-1] - slope,
                limits.joint_acceleration * step,
                trajectory.t[1:-1],
            )
        )

    # Timing: one uniform stretch, the same for every keyframe and the end.
    times = np.array([g.t for g in goals])
    if len(result.keyframe_times) != len(goals):
        raise ValueError("keyframe_times must have one entry per goal")
    stretch = float(trajectory.t[-1] / times[-1])
    late = np.abs(result.keyframe_times - stretch * times)
    checks.append(_worst("keyframe timing", late, 0.0, times, absolute=TIME_TOLERANCE))
    off = max(1.0 - stretch, stretch - 1.0 - request.max_stretch, 0.0)
    ok = off * times[-1] <= TIME_TOLERANCE
    checks.append(
        EvaluationCheck(
            "duration",
            PASS if ok else FAIL,
            float(trajectory.t[-1]),
            float(times[-1] * (1 + request.max_stretch)),
        )
    )

    at = np.clip(stretch * times, 0.0, trajectory.t[-1])
    goal_positions, goal_rotations = kin.fk(path(at))
    errors = np.linalg.norm(goal_positions - [g.pos for g in goals], axis=1)
    allowed = np.array([g.position_tolerance for g in goals])
    i = int(np.argmax(errors - allowed))
    checks.append(
        _worst(
            "keyframe position",
            errors[i : i + 1],
            allowed[i],
            at[i : i + 1],
            f"keyframe {i}",
            absolute=1e-9,
        )
    )
    resting = [k for k, g in enumerate(goals) if g.stop or k in (0, len(goals) - 1)]
    speeds = np.abs(path(at[resting], 1)).max(axis=1)
    checks.append(_worst("stops", speeds, STOP_SPEED, at[resting]))

    if request.subjects is None:
        errors = angle_between(
            goal_rotations[:, :, 2], np.array([g.rot[:, 2] for g in goals])
        )
        allowed = np.array([g.pointing_tolerance for g in goals])
        i = int(np.argmax(errors - allowed))
        checks.append(
            _worst(
                "keyframe pointing",
                errors[i : i + 1],
                allowed[i],
                at[i : i + 1],
                f"keyframe {i}",
                absolute=1e-9,
            )
        )
    else:
        target = request.subjects.mean(axis=0)
        errors = angle_between(rotations[:, :, 2], target - positions)
        checks.append(_worst("subject aim", errors, request.aim_tolerance, t))
    checks.append(
        _worst(
            "camera roll",
            roll_errors(rotations, request.roll),
            request.roll_tolerance,
            t,
            absolute=1e-9,
        )
    )

    if request.reference is not None:
        reference = request.reference
        r = reference.trajectory
        # Same progress through the shot, so a reversal cannot be skipped.
        same = np.clip(t / trajectory.t[-1] * r.t[-1], 0.0, r.t[-1])
        ref_positions, ref_rotations = kin.fk(curves.quintic(r.t, r.q, r.v, r.a)(same))
        away = np.linalg.norm(positions - ref_positions, axis=1)
        checks.append(
            _worst("reference position", away, reference.max_position_deviation, t)
        )
        if reference.max_rotation_deviation is not None:
            turn = Rotation.from_matrix(
                np.swapaxes(ref_rotations, 1, 2) @ rotations
            ).magnitude()
            checks.append(
                _worst("reference rotation", turn, reference.max_rotation_deviation, t)
            )

    checks.append(_scene_check(path, scene_checker, clearance))
    return EvaluationReport(tuple(checks))


def evaluate_playback(
    trajectory: LegacyTrajectory,
    limits: Limits,
    kin: Kinematics,
    *,
    scene_checker: SceneChecker | None = None,
    min_clearance: float = 0.0,
) -> EvaluationReport:
    """Judge an unchanged published trajectory, joined by straight lines as the
    controller plays it. It is never altered: an unsafe one is refused."""
    path = curves.linear(trajectory.t, trajectory.q)
    t = trajectory.t
    checks, _, _ = _limit_checks(limits, path, t, kin)
    acceleration = np.diff(trajectory.q, 2, axis=0) / trajectory.sample_period**2
    checks.append(
        _per_joint(
            "joint acceleration", acceleration, limits.joint_acceleration, t[1:-1]
        )
    )
    checks.append(_scene_check(path, scene_checker, min_clearance))
    return EvaluationReport(tuple(checks))


def evaluate_transit(
    trajectory: Trajectory,
    start: np.ndarray,
    goal: np.ndarray,
    limits: Limits,
    *,
    scene_checker: SceneChecker | None = None,
    min_clearance: float = 0.0,
) -> EvaluationReport:
    """Judge an approach or return move: no camera rules, but it must start and end
    at rest where it was asked to."""
    path = curves.quintic(trajectory.t, trajectory.q, trajectory.v, trajectory.a)
    t = curves.subdivide(trajectory.t, PARTS)
    q = path(t)
    outside = np.maximum(limits.joint_lower - q, q - limits.joint_upper).max(axis=1)
    ends = np.array([0.0, trajectory.t[-1]])
    missed = np.abs(path(ends) - np.stack([start, goal])).max(axis=1)
    checks = (
        _worst("joint position limits", np.maximum(outside, 0), 0.0, t, absolute=1e-9),
        _per_joint("joint speed", path(t, 1), limits.joint_speed, t),
        _per_joint("joint acceleration", path(t, 2), limits.joint_acceleration, t),
        _worst("start and goal", missed, 1e-3, ends),
        _worst("stops", np.abs(path(ends, 1)).max(axis=1), STOP_SPEED, ends),
        _scene_check(path, scene_checker, min_clearance),
    )
    return EvaluationReport(checks)
