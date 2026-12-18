import numpy as np
import pytest

from sw.robot.legacy_trajectory import LegacyTrajectory
from sw.robot.planner_contract import Trajectory
from sw.robot.ros2_control_executor import to_joint_trajectory_command

JOINTS = ("j1", "j2", "j3", "j4", "j5", "j6")


def test_legacy_trajectory_serializes_positions_without_fabricating_derivatives():
    legacy = LegacyTrajectory(np.array([0.0, 0.1]), np.zeros((2, 6)), 0.1, "shot")
    command = to_joint_trajectory_command(legacy, JOINTS)

    assert command.joint_names == JOINTS
    assert command.points[0].velocities is None
    assert command.points[1].time_from_start == pytest.approx(0.1)


def test_planned_trajectory_serializes_explicit_derivatives():
    t = np.array([0.0, 0.1])
    trajectory = Trajectory(
        t,
        np.zeros((2, 6)),
        np.ones((2, 6)),
        np.full((2, 6), 2.0),
    )
    command = to_joint_trajectory_command(trajectory, JOINTS)

    assert command.points[0].velocities == (1.0,) * 6
    assert command.points[0].accelerations == (2.0,) * 6


def test_executor_serialization_rejects_wrong_joint_order_shape():
    legacy = LegacyTrajectory(np.array([0.0, 0.1]), np.zeros((2, 6)), 0.1, "shot")
    with pytest.raises(ValueError, match="six unique"):
        to_joint_trajectory_command(legacy, ("j1", "j2"))
