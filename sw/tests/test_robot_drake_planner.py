"""The whole-shot planner: real solves on the shortest shot, and its failures."""

import dataclasses
import multiprocessing as mp
import os
import threading
import time
from pathlib import Path

import numpy as np
import pytest

from sw.robot import schema
from sw.robot.collision_model import load_studio
from sw.robot.drake_planner import DrakePlanner, PlanningTimeout
from sw.robot.legacy_trajectory import LegacyTrajectory
from sw.robot.planner_contract import PlanningError, UnsupportedRequest
from sw.robot.robot_model import RobotModel
from sw.robot.shot_request import adapt_to_subjects, build_request
from sw.robot.trajectory_evaluator import evaluate

MOTION = Path(schema.__file__).parent / "motions" / "up_down_port"
DESIGN = schema.load_design(MOTION / "design.yaml")
MODEL = RobotModel.load("fr5_v5")
ONE = ({},)  # one variant: the same answer every time


def problems(request, result):
    """Everything but the collision check, which needs MoveIt."""
    report = evaluate(request, result, MODEL)
    return [c.name for c in report.problems if c.name != "collision and clearance"]


@pytest.fixture(scope="module")
def keyframes_only():
    request = build_request(DESIGN, MODEL)
    return request, DrakePlanner(ONE).plan(request)


def test_redesigned_shot_passes_the_independent_checks(keyframes_only):
    request, result = keyframes_only
    assert problems(request, result) == []
    assert result.keyframe_times == pytest.approx([g.t for g in request.goals])


def test_planning_again_gives_the_same_trajectory(keyframes_only):
    request, result = keyframes_only
    again = DrakePlanner(ONE).plan(request)
    np.testing.assert_allclose(again.trajectory.q, result.trajectory.q, atol=1e-9)


def test_a_jerk_limit_is_kept_not_only_preferred(keyframes_only):
    request, free = keyframes_only

    def jerk(result):
        steps = np.diff(result.trajectory.a, axis=0)
        return np.abs(steps).max(axis=0) / result.trajectory.t[1]

    limit = np.full(6, 0.9 * jerk(free).max())
    limited = build_request(DESIGN, MODEL, joint_jerk=limit)
    result = DrakePlanner(ONE).plan(limited)
    assert problems(limited, result) == []
    assert "joint jerk" not in evaluate(limited, result, MODEL).unqualified


def test_reference_and_people_together():
    reference, _ = LegacyTrajectory.load_published(MOTION).to_trajectory()
    before = reference.q.copy()
    face = np.array([[-0.002, -3.163, 0.187]])
    request = adapt_to_subjects(
        DESIGN, MODEL, reference, face, max_position_deviation=0.1
    )
    result = DrakePlanner().plan(request)
    assert problems(request, result) == []
    np.testing.assert_array_equal(reference.q, before)
    assert result.info["options"]["solver"] in ("snopt", "ipopt")


def test_a_scene_is_refused_not_ignored(keyframes_only):
    request, _ = keyframes_only
    scene = load_studio(MODEL).scene
    with pytest.raises(UnsupportedRequest):
        DrakePlanner().plan(dataclasses.replace(request, scene=scene))


def test_an_impossible_request_gives_no_partial_result(keyframes_only):
    request, _ = keyframes_only
    crawl = dataclasses.replace(request.limits, joint_speed=np.full(6, 0.05))
    with pytest.raises(PlanningError):
        DrakePlanner(ONE).plan(dataclasses.replace(request, limits=crawl))
    assert not mp.active_children()


@pytest.mark.parametrize("delay", [0.0, 0.002, 0.01, 0.03, 0.1, 0.5])
def test_cancel_ends_every_solver_also_while_they_start(keyframes_only, delay):
    request, _ = keyframes_only
    planner = DrakePlanner()
    started = threading.Event()

    def cancel():
        started.wait()
        time.sleep(delay)
        planner.close()

    thread = threading.Thread(target=cancel)
    thread.start()
    crawl = dataclasses.replace(request.limits, joint_speed=np.full(6, 0.05))
    began = time.monotonic()
    started.set()
    with pytest.raises(PlanningError):
        planner.plan(dataclasses.replace(request, limits=crawl))
    thread.join()
    assert time.monotonic() - began < 10 and not mp.active_children()


def test_the_deadline_ends_every_solver(keyframes_only):
    request, _ = keyframes_only
    planner = DrakePlanner()
    began = time.monotonic()
    with pytest.raises(PlanningTimeout):
        planner.plan(dataclasses.replace(request, deadline=0.3))
    assert time.monotonic() - began < 3 and not mp.active_children()


def test_the_apps_thread_settings_are_left_alone(keyframes_only):
    assert os.environ.get("OPENBLAS_NUM_THREADS") is None


def test_options_are_checked():
    for wrong in ({"solver": "magic"}, {"margin": 0}, {"speed": 1}):
        with pytest.raises(ValueError):
            DrakePlanner((wrong,))
