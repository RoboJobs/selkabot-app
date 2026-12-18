"""Planner-independent acceptance checks for prepared trajectories."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import numpy as np

from sw.robot.planner_contract import PlanRequest, PlanResult, Reference


class Kinematics(Protocol):
    def fk(self, joints: np.ndarray) -> tuple[np.ndarray, np.ndarray]: ...


class SceneChecker(Protocol):
    def check(self, joints: np.ndarray) -> tuple[bool, float | None, str]: ...


@dataclass(frozen=True)
class EvaluationCheck:
    name: str
    status: str
    measured: float | None = None
    limit: float | None = None
    detail: str = ""

    def __post_init__(self) -> None:
        if self.status not in {"pass", "fail", "not_evaluated"}:
            raise ValueError("status must be pass, fail, or not_evaluated")


@dataclass(frozen=True)
class EvaluationReport:
    checks: tuple[EvaluationCheck, ...]
    max_position_error: float
    max_pointing_error: float
    max_reference_position_error: float | None
    min_clearance: float | None

    @property
    def passed(self) -> bool:
        return all(check.status == "pass" for check in self.checks)


def _check(
    name: str, measured: float, limit: float, detail: str = ""
) -> EvaluationCheck:
    return EvaluationCheck(
        name, "pass" if measured <= limit else "fail", measured, limit, detail
    )


def _rotation_angle(first: np.ndarray, second: np.ndarray) -> float:
    cosine = (np.trace(first.T @ second) - 1.0) / 2.0
    return float(np.arccos(np.clip(cosine, -1.0, 1.0)))


def _pointing_angle(
    rotation: np.ndarray, position: np.ndarray, target: np.ndarray
) -> float:
    direction = target - position
    direction /= np.linalg.norm(direction)
    return float(np.arccos(np.clip(rotation[:, 2] @ direction, -1.0, 1.0)))


def _roll_error(actual: np.ndarray, expected: np.ndarray) -> float:
    z = expected[:, 2]
    x_actual = actual[:, 0] - (actual[:, 0] @ z) * z
    x_expected = expected[:, 0] - (expected[:, 0] @ z) * z
    x_actual /= np.linalg.norm(x_actual)
    x_expected /= np.linalg.norm(x_expected)
    sine = z @ np.cross(x_expected, x_actual)
    cosine = np.clip(x_expected @ x_actual, -1.0, 1.0)
    return abs(float(np.arctan2(sine, cosine)))


def _reference_pose(
    reference: Reference, time: float, kin: Kinematics
) -> tuple[np.ndarray, np.ndarray]:
    q = np.column_stack(
        [
            np.interp(time, reference.trajectory.t, reference.trajectory.q[:, joint])
            for joint in range(6)
        ]
    )
    return kin.fk(q[0])


def evaluate(
    request: PlanRequest,
    result: PlanResult,
    kin: Kinematics,
    *,
    scene_checker: SceneChecker | None = None,
) -> EvaluationReport:
    """Evaluate a complete result without contacting a robot or controller."""

    trajectory = result.trajectory
    if len(trajectory.t) < 2:
        raise ValueError("trajectory must contain at least two samples")
    positions: list[np.ndarray] = []
    rotations: list[np.ndarray] = []
    for joints in trajectory.q:
        position, rotation = kin.fk(joints)
        positions.append(np.asarray(position, dtype=float))
        rotations.append(np.asarray(rotation, dtype=float))
    position_array = np.array(positions)
    rotation_array = np.array(rotations)
    checks: list[EvaluationCheck] = []

    lower, upper = request.limits.joint_lower, request.limits.joint_upper
    checks.append(
        _check(
            "joint position limits",
            float(np.maximum(lower - trajectory.q, trajectory.q - upper).max()),
            0.0,
        )
    )
    checks.append(
        _check(
            "joint velocity limits",
            float(np.abs(trajectory.v).max()),
            float(request.limits.joint_speed.max()),
        )
    )
    checks.append(
        _check(
            "joint acceleration limits",
            float(np.abs(trajectory.a).max()),
            float(request.limits.joint_acceleration.max()),
        )
    )
    if request.limits.joint_jerk is None:
        checks.append(
            EvaluationCheck(
                "joint jerk limits", "not_evaluated", detail="no jerk limit supplied"
            )
        )
    else:
        jerk = np.diff(trajectory.a, axis=0) / np.diff(trajectory.t)[:, None]
        checks.append(
            _check(
                "joint jerk limits",
                float(np.abs(jerk).max()),
                float(request.limits.joint_jerk.max()),
            )
        )

    outside = np.maximum(
        request.limits.workspace[0] - position_array,
        position_array - request.limits.workspace[1],
    )
    checks.append(_check("camera workspace", float(np.maximum(outside, 0).max()), 0.0))

    keyframe_positions: list[np.ndarray] = []
    keyframe_rotations: list[np.ndarray] = []
    for time in result.keyframe_times:
        keyframe_q = np.column_stack(
            [
                np.interp(time, trajectory.t, trajectory.q[:, joint])
                for joint in range(6)
            ]
        )[0]
        position, rotation = kin.fk(keyframe_q)
        keyframe_positions.append(np.asarray(position, dtype=float))
        keyframe_rotations.append(np.asarray(rotation, dtype=float))
    position_errors = [
        float(np.linalg.norm(actual - goal.pos))
        for actual, goal in zip(keyframe_positions, request.goals, strict=True)
    ]
    max_position_error = max(position_errors)
    checks.append(
        _check(
            "keyframe position",
            max_position_error,
            max(goal.position_tolerance for goal in request.goals),
        )
    )

    if request.subjects is not None:
        target = np.mean(request.subjects, axis=0)
        pointing_errors = [
            _pointing_angle(rotation, position, target)
            for position, rotation in zip(position_array, rotation_array, strict=True)
        ]
        max_pointing_error = max(pointing_errors)
        checks.append(_check("subject aim", max_pointing_error, request.aim_tolerance))
    else:
        pointing_errors = [
            _pointing_angle(rotation, position, goal.pos + goal.rot[:, 2])
            for position, rotation, goal in zip(
                keyframe_positions, keyframe_rotations, request.goals, strict=True
            )
        ]
        max_pointing_error = max(pointing_errors)
        checks.append(
            _check(
                "keyframe pointing",
                max_pointing_error,
                max(goal.pointing_tolerance for goal in request.goals),
            )
        )

    roll_errors = [
        _roll_error(actual, goal.rot)
        for actual, goal in zip(keyframe_rotations, request.goals, strict=True)
    ]
    checks.append(_check("camera roll", max(roll_errors), request.roll_tolerance))

    reference_error: float | None = None
    if request.reference is not None:
        reference_positions: list[np.ndarray] = []
        for time in trajectory.t:
            position, _rotation = _reference_pose(request.reference, time, kin)
            reference_positions.append(position)
        reference_error = float(
            np.linalg.norm(position_array - np.array(reference_positions), axis=1).max()
        )
        checks.append(
            _check(
                "reference position corridor",
                reference_error,
                request.reference.max_position_deviation,
            )
        )

    if scene_checker is None:
        checks.append(
            EvaluationCheck(
                "collision and clearance",
                "not_evaluated",
                detail="MoveIt scene checker was not supplied",
            )
        )
        min_clearance = None
    else:
        clearances: list[float] = []
        collision_detail = ""
        collision_free = True
        for joints in trajectory.q:
            free, clearance, detail = scene_checker.check(joints)
            collision_free &= free
            collision_detail = detail or collision_detail
            if clearance is not None:
                clearances.append(float(clearance))
        min_clearance = min(clearances) if clearances else None
        status = (
            "pass"
            if collision_free
            and (min_clearance is None or min_clearance >= request.min_clearance)
            else "fail"
        )
        checks.append(
            EvaluationCheck(
                "collision and clearance",
                status,
                min_clearance,
                request.min_clearance,
                collision_detail,
            )
        )

    return EvaluationReport(
        tuple(checks),
        max_position_error,
        max_pointing_error,
        reference_error,
        min_clearance,
    )
