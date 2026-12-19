"""Turn a motion's design.yaml into a planner request (SI units, base frame).

The design file and its meaning do not change. What a whole-shot planner cannot
keep is refused here (keyframe velocities, a rotated workspace box) or listed in
``notes`` (cruise profile, wrist leveling), never dropped silently.
"""

from __future__ import annotations

import math

import numpy as np

from sw.robot import schema
from sw.robot.frames import design_to_base
from sw.robot.planner_contract import (
    Goal,
    Limits,
    PlanningError,
    PlanRequest,
    Reference,
    Trajectory,
    UnsupportedRequest,
)
from sw.robot.pose import level_rotation, look_at_angles
from sw.robot.robot_model import RobotModel, UnreachablePose


class GoalUnreachable(PlanningError):
    """A keyframe has no joint solution near its seed; no planner was run."""


def design_limits(
    design: schema.Design, model: RobotModel, joint_jerk: np.ndarray | None = None
) -> Limits:
    """The design's limits. A design has no jerk limit, so it is given apart."""
    if design.anchor.yaw_deg:
        raise UnsupportedRequest(
            "the design's anchor is rotated: its workspace box is not a box in the "
            "robot base frame"
        )
    box = np.array([design.workspace_min, design.workspace_max]) + design.anchor.pos
    limits = design.limits
    return Limits(
        model.lower,
        model.upper,
        np.full(6, math.radians(limits.max_joint_speed_deg_s)),
        np.full(6, math.radians(limits.max_joint_acc_deg_s2)),
        joint_jerk,
        limits.max_tcp_speed_mm_s / 1000,
        box / 1000,
    )


def notes(design: schema.Design) -> tuple[str, ...]:
    """What a replanned version of this design does not reproduce."""
    out = []
    if design.ramp_fraction is not None:
        out.append("ramp_fraction: the planner chooses the speed between keyframes")
    if not design.level_wrist:
        out.append("level_wrist: the planner keeps the whole path within max_roll_deg")
    return tuple(out)


def build_request(
    design: schema.Design,
    model: RobotModel,
    *,
    duration: float | None = None,
    subjects: np.ndarray | None = None,
    reference: Reference | None = None,
    position_tolerance: float | tuple[float, ...] = 0.005,
    pointing_tolerance: float = math.radians(0.5),
    aim_tolerance: float = math.radians(1.0),
    joint_jerk: np.ndarray | None = None,
    sample_period: float = 0.01,
    max_stretch: float = 0.0,
    deadline: float = 30.0,
) -> PlanRequest:
    """The request for a design.

    ``duration``: play the keyframes over this time instead of the design's (a
    motion published at 90% takes longer). ``subjects`` replaces the design's aim:
    the keyframe positions stay and the camera turns to the people.
    """
    base = design_to_base(design)
    scale = 1.0 if duration is None else duration / base.keyframes[-1].t
    if subjects is None and base.orientation.target is not None:
        subjects = np.array([base.orientation.target], dtype=float) / 1000
    target = None if subjects is None else np.mean(np.atleast_2d(subjects), axis=0)
    roll = math.radians(design.camera_roll_deg)
    roll_tolerance = math.radians(design.limits.max_roll_deg)
    tolerances = np.broadcast_to(position_tolerance, (len(base.keyframes),))

    goals = []
    for i, frame in enumerate(base.keyframes):
        if frame.vel:
            raise UnsupportedRequest(f"keyframe {i}: vel is not supported")
        seed = np.radians(frame.joints or frame.seed or base.seed_joints)
        (position,), (rotation,) = model.fk(seed)
        aim = target
        if aim is None and frame.target is not None:
            aim = np.array(frame.target, dtype=float) / 1000
        joints = seed
        if frame.joints is None or aim is not None:
            if frame.pos is not None:
                position = np.array(frame.pos, dtype=float) / 1000
            pan, tilt = (
                (frame.pan, frame.tilt)
                if aim is None
                else look_at_angles(position, aim)
            )
            if pan is None or tilt is None:
                raise UnsupportedRequest(f"keyframe {i}: no aim")
            rotation = level_rotation(pan, tilt, design.camera_roll_deg)
            allowed = pointing_tolerance if target is None else aim_tolerance
            try:
                # Half the tolerance: the path through the keyframe needs the rest.
                joints = model.ik(
                    position,
                    rotation,
                    seed,
                    float(tolerances[i]) / 2,
                    min(allowed, roll_tolerance) / 2,
                )
            except UnreachablePose as exc:
                raise GoalUnreachable(f"keyframe {i}: {exc}") from exc
        goals.append(
            Goal(
                frame.t * scale,
                joints,
                position,
                rotation,
                frame.stop,
                float(tolerances[i]),
                pointing_tolerance,
            )
        )
    return PlanRequest(
        model.urdf(),
        tuple(goals),
        design_limits(design, model, joint_jerk),
        roll,
        roll_tolerance,
        sample_period,
        reference=reference,
        subjects=subjects,
        aim_tolerance=aim_tolerance,
        max_stretch=max_stretch,
        deadline=deadline,
    )


def adapt_to_subjects(
    design: schema.Design,
    model: RobotModel,
    published: Trajectory,
    subjects: np.ndarray,
    *,
    max_position_deviation: float,
    **options,
) -> PlanRequest:
    """Keep the published camera path (within a corridor) and aim at the people."""
    reference = Reference(published, max_position_deviation, None)
    return build_request(
        design,
        model,
        duration=float(published.t[-1]),
        subjects=subjects,
        reference=reference,
        position_tolerance=max_position_deviation,
        **options,
    )
