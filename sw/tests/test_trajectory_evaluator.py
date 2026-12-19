"""Each test breaks one thing in a good plan and expects exactly that check."""

import dataclasses

import numpy as np
import pytest

from sw.robot import curve
from sw.robot.legacy_trajectory import LegacyTrajectory
from sw.robot.planner_contract import (
    Goal,
    Limits,
    PlanRequest,
    PlanResult,
    Reference,
    Trajectory,
)
from sw.robot.robot_model import RobotModel
from sw.robot.trajectory_evaluator import (
    SceneReport,
    evaluate,
    evaluate_playback,
    roll_errors,
)

MODEL = RobotModel.load("fr5_v5")
START = np.radians([-0.387, 43.5289, 5.8935, -137.743, -80.5174, -55.0908])
MOVE = np.radians([8.0, 0, 0, 0, 0, 0])  # J1 turns: the horizon stays level
DURATION = 2.0


class Scene:
    def __init__(self, blocked=None, skip=0):
        self.blocked, self.skip = blocked, skip

    def check_path(self, q, min_clearance):
        hit = None if self.blocked is None else np.flatnonzero(self.blocked(q))
        worst = int(hit[0]) if hit is not None and len(hit) else None
        return SceneReport(worst is None, min_clearance, len(q) - self.skip, worst)


def _trajectory(times, move=MOVE, start=START):
    ends = np.array([0.0, DURATION])
    zero = np.zeros((2, 6))
    path = curve.quintic(ends, np.stack([start, start + move]), zero, zero)
    scaled = times / times[-1] * DURATION
    k = DURATION / times[-1]
    return Trajectory(times, path(scaled), path(scaled, 1) * k, path(scaled, 2) * k**2)


def _limits(**changes):
    values = dict(
        joint_lower=MODEL.lower,
        joint_upper=MODEL.upper,
        joint_speed=np.full(6, 1.0),
        joint_acceleration=np.full(6, 5.0),
        joint_jerk=np.full(6, 100.0),
        camera_speed=1.0,
        workspace=np.array([[-2.0] * 3, [2.0] * 3]),
    )
    return Limits(**(values | changes))


def _goal(t, q, **changes):
    (pos,), (rot,) = MODEL.fk(q)
    return dataclasses.replace(Goal(t, q, pos, rot, False), **changes)


def _request(**changes):
    goals = tuple(_goal(t, START + s * MOVE) for t, s in ((0, 0), (1, 0.5), (2, 1)))
    values = dict(
        robot_urdf=MODEL.urdf(),
        goals=goals,
        limits=_limits(),
        roll=0.0,
        roll_tolerance=np.radians(1.0),
        sample_period=0.01,
    )
    return PlanRequest(**(values | changes))


def _result(times=None, keyframes=(0.0, 1.0, 2.0), **kwargs):
    times = np.linspace(0, DURATION, 201) if times is None else times
    return PlanResult(_trajectory(times, **kwargs), np.array(keyframes))


def _failed(request, result, scene=None, **kwargs):
    report = evaluate(request, result, MODEL, scene_checker=scene or Scene(), **kwargs)
    return {c.name for c in report.problems}


def test_a_good_plan_passes_every_check():
    report = evaluate(_request(), _result(), MODEL, scene_checker=Scene())
    assert report.passed, report.problems
    assert not report.unqualified


def test_each_joint_is_held_to_its_own_limit():
    # J1 is too fast for its own limit although the other joints allow far more.
    slow_j1 = np.array([0.05, 9, 9, 9, 9, 9])
    assert _failed(_request(limits=_limits(joint_speed=slow_j1)), _result()) == {
        "joint speed"
    }
    weak_j1 = np.array([0.05, 9, 9, 9, 9, 9])
    failed = _failed(_request(limits=_limits(joint_acceleration=weak_j1)), _result())
    assert "joint acceleration" in failed


def test_jerk_limit_and_missing_jerk_limit():
    limits = _limits(joint_jerk=np.full(6, 0.1))
    assert _failed(_request(limits=limits), _result()) == {"joint jerk"}
    report = evaluate(
        _request(limits=_limits(joint_jerk=None)),
        _result(),
        MODEL,
        scene_checker=Scene(),
    )
    assert report.passed and report.unqualified == ("joint jerk",)


def test_peaks_between_samples_are_found():
    good = _result(np.linspace(0, DURATION, 5)).trajectory
    v = good.v.copy()
    v[2, 1] = 3.0  # J2 stands still at every sample but is told to be moving
    request = _request(
        limits=_limits(
            joint_speed=np.full(6, 4.0),
            joint_acceleration=np.full(6, 99.0),
            joint_jerk=None,
            camera_speed=99.0,
        )
    )
    bad = PlanResult(Trajectory(good.t, good.q, v, good.a), np.array([0.0, 1, 2]))
    assert "camera roll" not in _failed(request, _result())
    assert {"keyframe position", "stops"}.isdisjoint(_failed(request, bad))
    path = curve.quintic(good.t, good.q, v, good.a)
    assert np.abs(path(np.linspace(0.5, 1.5, 50))[:, 1] - START[1]).max() > 0.1


def test_made_up_velocities_are_rejected():
    good = _result().trajectory
    zeros = Trajectory(good.t, good.q, 0 * good.v, 0 * good.a)
    failed = _failed(_request(), PlanResult(zeros, np.array([0.0, 1, 2])))
    assert "velocity matches positions" in failed


def test_keyframe_timing_and_stretch():
    assert "keyframe timing" in _failed(_request(), _result(keyframes=(0, 0.5, 2)))
    longer = _result(np.linspace(0, 2.1, 211), keyframes=(0, 1.05, 2.1))
    assert _failed(_request(), longer) == {"duration"}
    assert not _failed(_request(max_stretch=0.06), longer)
    shorter = _result(np.linspace(0, 1.9, 191), keyframes=(0, 0.95, 1.9))
    assert _failed(_request(max_stretch=0.06), shorter) == {"duration"}


def test_each_keyframe_is_held_to_its_own_tolerance():
    goals = list(_request().goals)
    goals[1] = dataclasses.replace(goals[1], pos=goals[1].pos + [0.02, 0, 0])
    goals[2] = dataclasses.replace(goals[2], position_tolerance=0.1)
    assert _failed(_request(goals=tuple(goals)), _result()) == {"keyframe position"}


def test_a_missed_stop_fails():
    goals = list(_request().goals)
    goals[1] = dataclasses.replace(goals[1], stop=True)
    assert _failed(_request(goals=tuple(goals)), _result()) == {"stops"}


def test_roll_is_checked_along_the_whole_path_against_the_format():
    assert _failed(_request(roll=np.pi / 2), _result()) == {"camera roll"}
    # Level at all three keyframes, tilted in between.
    good = _result().trajectory
    bump = np.radians(5) * np.sin(np.pi * good.t) ** 2
    # The joint that rolls this camera most (J6 only pans it on this mount).
    nudged = MODEL.fk(START + np.radians(5) * np.eye(6))[1]
    q = good.q.copy()
    q[:, int(np.argmax(roll_errors(nudged, 0.0)))] += bump
    v = np.gradient(q, good.t, axis=0)
    a = np.gradient(v, good.t, axis=0)
    v[[0, -1]] = 0
    limits = _limits(joint_jerk=None, joint_acceleration=np.full(6, 99.0))
    result = PlanResult(Trajectory(good.t, q, v, a), np.array([0.0, 1, 2]))
    assert _failed(_request(limits=limits), result) == {"camera roll"}


def test_subject_aim_is_checked_for_every_position():
    (position,), (rotation,) = MODEL.fk(START)
    ahead = (position + 3 * rotation[:, 2])[None]
    request = _request(subjects=ahead, aim_tolerance=np.radians(1))
    assert _failed(request, _result()) == {"subject aim"}
    assert not _failed(_request(subjects=ahead, aim_tolerance=0.3), _result())


def test_reference_position_and_rotation():
    other = _result(move=MOVE + np.radians([0, 0, 0, 2.0, 0, 0])).trajectory
    same = Reference(_result().trajectory, 1e-6, 1e-6)
    assert not _failed(_request(reference=same), _result())
    near = Reference(other, 1.0, np.radians(0.5))
    assert _failed(_request(reference=near), _result()) == {"reference rotation"}
    far = Reference(other, 0.001, None)
    assert _failed(_request(reference=far), _result()) == {"reference position"}


def test_collision_between_samples_is_found():
    coarse = _result(np.linspace(0, DURATION, 3))  # samples at 0, 1 and 2 s only
    moved = np.radians(6)

    def wall(q):  # only touched on the way from 1 s to 2 s
        return np.abs(q[:, 0] - START[0] - moved) < np.radians(0.4)

    assert not wall(coarse.trajectory.q).any()
    limits = _limits(joint_jerk=None)
    assert "collision and clearance" in _failed(
        _request(limits=limits), coarse, Scene(wall)
    )


def test_unchecked_collisions_never_pass():
    report = evaluate(_request(), _result(), MODEL)
    assert not report.passed
    assert report["collision and clearance"].status == "not_evaluated"
    assert _failed(_request(), _result(), Scene(skip=1)) == {"collision and clearance"}


def test_playback_refuses_but_never_changes_a_published_motion():
    t = np.linspace(0, DURATION, 1001)
    q = _trajectory(t).q
    motion = LegacyTrajectory(t, q, DURATION / 1000, "shot")
    report = evaluate_playback(motion, _limits(), MODEL, scene_checker=Scene())
    assert report.passed, report.problems
    slow = _limits(joint_speed=np.array([0.05, 9, 9, 9, 9, 9]))
    report = evaluate_playback(motion, slow, MODEL, scene_checker=Scene())
    assert {c.name for c in report.problems} == {"joint speed"}
    assert np.array_equal(motion.q, q)
    assert not evaluate_playback(motion, _limits(), MODEL).passed


def test_vertical_camera_has_no_horizon():
    down = np.array([[[1.0, 0, 0], [0, -1, 0], [0, 0, -1]]])
    assert roll_errors(down, 0.0)[0] == pytest.approx(np.pi)
