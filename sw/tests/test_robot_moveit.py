"""MoveIt's collision check and transit moves; skipped unless ROS is sourced."""

import dataclasses
import importlib.util
from pathlib import Path

import numpy as np
import pytest

from sw.robot import schema
from sw.robot.collision_model import load_studio
from sw.robot.robot_model import RobotModel
from sw.robot.shot_request import design_limits
from sw.robot.trajectory_evaluator import evaluate_transit

needs_ros = pytest.mark.skipif(
    importlib.util.find_spec("moveit_msgs") is None, reason="ROS 2 is not sourced"
)
MOTION = Path(schema.__file__).parent / "motions/up_down_port/design.yaml"
HOME = np.radians([0.0, -90, 90, -90, -90, 0])
MODEL = RobotModel.load("fr5_v5")
STUDIO = load_studio(MODEL)


@pytest.fixture(scope="module")
def server():
    from sw.robot.moveit import MoveGroup

    with MoveGroup(MODEL) as server:
        server.set_scene(STUDIO.scene, STUDIO.min_clearance)
        yield server


@needs_ros
def test_whole_arm_and_tool_are_checked(server):
    folded, low = np.radians([[0, -90, 158, -90, -90, 0], [0, 84, 10, 0, 0, 0]])
    free, self_hit, world_hit = server.check(np.array([HOME, folded, low]))
    assert free is None
    assert self_hit and "link" in self_hit
    assert world_hit and ("pedestal" in world_hit or "floor" in world_hit)


@needs_ros
def test_transit_goes_around_and_passes_the_evaluator(server):
    from sw.robot.moveit import MoveItSceneChecker, TransitRequest

    limits = design_limits(schema.load_design(MOTION), MODEL)
    # Opposite sides: the straight joint move is allowed to be blocked.
    goal = HOME + np.radians([170, 40, -60, 30, 0, 20])
    request = TransitRequest(HOME, goal, STUDIO.scene, limits, STUDIO.min_clearance)
    path = server.plan_transit(request)
    checker = MoveItSceneChecker(server, STUDIO.scene)
    options = {"scene_checker": checker, "min_clearance": STUDIO.min_clearance}
    assert evaluate_transit(path, HOME, goal, limits, **options).passed
    assert not evaluate_transit(path, HOME, HOME, limits, **options).passed


@needs_ros
def test_blocked_goal_and_foreign_scene_are_refused(server):
    from sw.robot.moveit import TransitRequest
    from sw.robot.planner_contract import PlanningError

    limits = design_limits(schema.load_design(MOTION), MODEL)
    folded = np.radians([0, -90, 158, -90, -90, 0])
    with pytest.raises(PlanningError):
        server.plan_transit(
            TransitRequest(HOME, folded, STUDIO.scene, limits, STUDIO.min_clearance)
        )
    other = dataclasses.replace(STUDIO.scene, model_hash="another arm")
    with pytest.raises(PlanningError, match="another arm"):
        server.set_scene(other, 0.0)


def test_a_convex_shape_grows_on_every_side():
    from sw.robot.moveit import grown_hull

    cube = np.array([[x, y, z] for x in (0, 1) for y in (0, 1) for z in (0, 1)], float)
    points, triangles = grown_hull(cube, 0.1)
    assert np.allclose(points.min(axis=0), -0.1) and np.allclose(points.max(0), 1.1)
    a, b, c = (points[triangles[:, i]] for i in range(3))
    volume = np.einsum("ij,ij->i", a, np.cross(b, c)).sum() / 6
    assert volume == pytest.approx(1.2**3)  # closed, all triangles facing outward
