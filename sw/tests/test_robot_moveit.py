"""MoveIt's collision check and transit moves; skipped unless ROS is sourced."""

import importlib.util
from pathlib import Path

import numpy as np
import pytest

from sw.robot import robot_model, schema
from sw.robot.robot_model import CLEARANCE, RobotModel
from sw.robot.shot_request import design_limits
from sw.robot.trajectory_evaluator import evaluate_transit

needs_ros = pytest.mark.skipif(
    importlib.util.find_spec("moveit_msgs") is None, reason="ROS 2 is not sourced"
)
MOTION = Path(schema.__file__).parent / "motions/up_down_port/design.yaml"
HOME = np.radians([0.0, -90, 90, -90, -90, 0])
MODEL = RobotModel.load("fr5_v5")


@pytest.fixture(scope="module")
def server():
    from sw.robot.moveit import MoveGroup

    with MoveGroup(MODEL) as server:
        yield server


@needs_ros
def test_whole_arm_and_tool_are_checked(server):
    folded, low = np.radians([[0, -90, 158, -90, -90, 0], [0, 84, 10, 0, 0, 0]])
    free, self_hit, world_hit = server.check(np.array([HOME, folded, low]))
    assert free is None
    assert self_hit and "link" in self_hit
    assert world_hit and "pedestal" in world_hit


@needs_ros
def test_the_covers_mesh_is_loaded(server):
    # A mesh MoveIt cannot read would be left out without an error.
    into_covers = np.radians([[-5.1, 42.4, 138.9, -138.3, 25.8, -64.1]])
    (hit,) = server.check(into_covers)
    assert hit and "camera_body and pedestal_covers" in hit


@needs_ros
def test_the_plate_has_its_own_clearance(server, monkeypatch):
    from sw.robot.moveit import MoveGroup, MoveItSceneChecker

    # The lowest position of up_down_port: the upper arm is 7 mm from the plate.
    low = np.radians([[88.511078, 53.652439, 15.897543, -96.860909, 2.0, -47.121342]])
    report = MoveItSceneChecker(server).check_path(low, CLEARANCE)
    assert report.collision_free and "pedestal_plate at 5 mm" in report.detail
    monkeypatch.setattr(robot_model, "PLATE_CLEARANCE", CLEARANCE)
    with MoveGroup(RobotModel.load("fr5_v5")) as strict:
        assert "pedestal_plate" in strict.check(low)[0]


@needs_ros
def test_transit_goes_around_and_passes_the_evaluator(server):
    from sw.robot.moveit import MoveItSceneChecker, TransitRequest

    limits = design_limits(schema.load_design(MOTION), MODEL)
    # Opposite sides: the straight joint move is allowed to be blocked.
    goal = HOME + np.radians([170, 40, -60, 30, 0, 20])
    request = TransitRequest(HOME, goal, limits)
    path = server.plan_transit(request)
    checker = MoveItSceneChecker(server)
    options = {"scene_checker": checker, "min_clearance": CLEARANCE}
    assert evaluate_transit(path, HOME, goal, limits, **options).passed
    assert not evaluate_transit(path, HOME, HOME, limits, **options).passed


@needs_ros
def test_blocked_goal_and_larger_clearance_are_refused(server):
    from sw.robot.moveit import MoveItSceneChecker, TransitRequest
    from sw.robot.planner_contract import PlanningError

    limits = design_limits(schema.load_design(MOTION), MODEL)
    folded = np.radians([0, -90, 158, -90, -90, 0])
    with pytest.raises(PlanningError):
        server.plan_transit(TransitRequest(HOME, folded, limits))
    with pytest.raises(PlanningError, match="20 mm"):
        MoveItSceneChecker(server).check_path(HOME, CLEARANCE + 0.001)
