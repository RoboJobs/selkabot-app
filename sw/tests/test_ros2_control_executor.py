"""Offline parts of the executor, and a run on ros2_control's mock joints when ROS
is sourced (see docs/runbooks/ros-motion.md). Never contacts a controller."""

import importlib.util
import math
import threading
import time
from pathlib import Path

import numpy as np
import pytest

from sw.robot import curve as curves
from sw.robot import schema
from sw.robot.deployment import MOCK_PROFILE
from sw.robot.legacy_trajectory import LegacyTrajectory
from sw.robot.planner_contract import Trajectory
from sw.robot.robot_model import RobotModel
from sw.robot.ros2_control_executor import (
    Alarms,
    ExecutionCancelled,
    ExecutionError,
    ExecutionRecord,
    RosControlSession,
    path_tolerance,
    stopping_trajectory,
    to_ros_message,
)
from sw.robot.shot_request import design_limits

MOTIONS = Path(schema.__file__).parent / "motions"
HAS_ROS = importlib.util.find_spec("trajectory_msgs") is not None
needs_ros = pytest.mark.skipif(not HAS_ROS, reason="ROS 2 is not sourced")


def move(a, b, duration, period=0.01):
    knots, rest = np.array([0.0, duration]), np.zeros((2, 6))
    path = curves.quintic(knots, np.array([a, b], float), rest, rest)
    t = np.linspace(0, duration, round(duration / period) + 1)
    return Trajectory(t, path(t), path(t, 1), path(t, 2))


@pytest.mark.parametrize("name", sorted(p.name for p in MOTIONS.iterdir()))
def test_stopping_stays_on_the_path_and_within_the_limits(name):
    design = schema.load_design(MOTIONS / name / "design.yaml")
    limits = design_limits(design, RobotModel.load("fr5_v5"))
    played = LegacyTrajectory.load_published(MOTIONS / name)
    smooth, _ = played.to_trajectory(0.004)
    for elapsed in np.linspace(0.05, smooth.t[-1] - 0.01, 25):
        stop = stopping_trajectory(smooth, elapsed, limits.joint_acceleration)
        n = int(elapsed / 0.004)
        np.testing.assert_array_equal(stop.q[:n], smooth.q[:n])
        assert np.abs(stop.v[-1]).max() == 0
        assert (np.abs(stop.a) <= limits.joint_acceleration * 1.001).all()
        # No larger step of the command than in the shot itself.
        step, normal = (np.abs(np.diff(x.q, axis=0)) for x in (stop, smooth))
        assert (step <= 1.001 * normal.max(axis=0) + 1e-9).all()


def test_tolerance_grows_with_speed_only():
    still, fast = np.zeros(6), np.array([1.0, 0, 0, 0, 0, 0])
    tolerance = path_tolerance(move(still, fast, 1.0))
    assert tolerance[0] > tolerance[1] == pytest.approx(math.radians(1.5))


def test_tracking_separates_the_delay_from_the_error():
    t = np.arange(0, 2, 0.01)
    wanted = np.sin(t)[:, None] * np.ones(6)
    actual = np.sin(t - 0.04)[:, None] * np.ones(6)
    result = ExecutionRecord(rows=list(zip(t, wanted, actual))).tracking()
    assert result["lag_s"] == pytest.approx(0.04, abs=0.002)
    assert result["rms_error_without_lag_deg"] < 0.1 < result["rms_error_deg"]


def test_without_ros_the_session_says_what_is_missing():
    if HAS_ROS:
        pytest.skip("ROS 2 is sourced")
    session = RosControlSession(MOCK_PROFILE, RobotModel.load("fr5_v6_sim"))
    with pytest.raises(ExecutionError, match="sourced"):
        session.start()
    session.close()


@needs_ros
def test_published_rows_are_sent_as_they_are():
    played = LegacyTrajectory.load_published(MOTIONS / "up_down_port")
    message = to_ros_message(played)
    assert message.joint_names == ["j1", "j2", "j3", "j4", "j5", "j6"]
    for i in (0, 1, 333, len(played.t) - 1):
        point = message.points[i]
        assert list(point.positions) == played.q[i].tolist()
        assert not point.velocities and not point.accelerations
        at = point.time_from_start
        assert at.sec + at.nanosec / 1e9 == pytest.approx(played.t[i], abs=1e-9)


@needs_ros
def test_session_on_mock_joints(tmp_path):
    model = RobotModel.load("fr5_v6_sim")
    design = schema.load_design(MOTIONS / "up_down_port" / "design.yaml")
    limits = design_limits(design, model)
    session = RosControlSession(MOCK_PROFILE, model, log_dir=tmp_path)
    try:
        session.start()
        # Nothing measures alarms here, and that must not look like "no alarm".
        assert session.alarms() is Alarms.UNKNOWN
        here = session.joints()
        there = here + np.radians([20, -30, 10, 0, 5, 0])
        record = session.execute(move(here, there, 1.0), limits)
        assert record.error_code == 0 and record.tracking()["max_error_deg"] < 0.1
        with pytest.raises(ExecutionError, match="from the start"):
            session.execute(move(here, there, 1.0), limits)

        result = []

        def play():
            try:
                session.execute(move(there, here, 3.0), limits)
            except ExecutionError as exc:
                result.append(exc)

        thread = threading.Thread(target=play)
        thread.start()
        while np.abs(session.joints() - there).max() < np.radians(5):
            time.sleep(0.005)
        assert session.cancel()
        thread.join(timeout=10)
        assert isinstance(result[0], ExecutionCancelled)
        assert session.standing_still() and session.alive
    finally:
        session.close()
    assert session.standing_still() is None or not session.alive
    with pytest.raises(ExecutionError):
        time.sleep(0.3)
        session.joints()
