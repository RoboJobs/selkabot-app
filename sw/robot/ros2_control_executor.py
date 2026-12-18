"""ros2_control execution boundary for validated Photobot trajectories.

This module owns no robot driver and implements no controller.  It converts a
validated application artifact into the standard
``FollowJointTrajectory`` action used by the configured
``joint_trajectory_controller``.  ROS imports are lazy so offline planning and
the existing Lua runner remain usable on machines without ROS 2.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol, Sequence

import numpy as np

from sw.robot.legacy_trajectory import LegacyTrajectory
from sw.robot.planner_contract import Trajectory


class ExecutionError(RuntimeError):
    """A trajectory could not be accepted or completed by ros2_control."""


@dataclass(frozen=True)
class JointTrajectoryPointCommand:
    """ROS-independent representation used to test command serialization."""

    positions: tuple[float, ...]
    velocities: tuple[float, ...] | None
    accelerations: tuple[float, ...] | None
    time_from_start: float


@dataclass(frozen=True)
class JointTrajectoryCommand:
    joint_names: tuple[str, ...]
    points: tuple[JointTrajectoryPointCommand, ...]


def to_joint_trajectory_command(
    trajectory: Trajectory | LegacyTrajectory, joint_names: Sequence[str]
) -> JointTrajectoryCommand:
    """Serialize either legacy q(t) or planned q/v/a into standard JTC data."""

    names = tuple(joint_names)
    if len(names) != 6 or len(set(names)) != len(names):
        raise ValueError("joint_names must contain six unique names")
    points: list[JointTrajectoryPointCommand] = []
    for i, timestamp in enumerate(trajectory.t):
        q = tuple(float(value) for value in trajectory.q[i])
        if isinstance(trajectory, Trajectory):
            v = tuple(float(value) for value in trajectory.v[i])
            a = tuple(float(value) for value in trajectory.a[i])
        else:
            v = a = None
        points.append(
            JointTrajectoryPointCommand(
                q,
                v,
                a,
                float(timestamp),
            )
        )
    return JointTrajectoryCommand(names, tuple(points))


def _duration(seconds: float) -> Any:
    from builtin_interfaces.msg import Duration

    whole = int(seconds)
    return Duration(sec=whole, nanosec=int(round((seconds - whole) * 1e9)))


def to_ros_message(
    trajectory: Trajectory | LegacyTrajectory, joint_names: Sequence[str]
) -> Any:
    """Create a ``trajectory_msgs/JointTrajectory`` without changing samples."""

    from trajectory_msgs.msg import JointTrajectory, JointTrajectoryPoint

    command = to_joint_trajectory_command(trajectory, joint_names)
    message = JointTrajectory()
    message.joint_names = list(command.joint_names)
    for command_point in command.points:
        point = JointTrajectoryPoint()
        point.positions = list(command_point.positions)
        if command_point.velocities is not None:
            point.velocities = list(command_point.velocities)
            point.accelerations = list(command_point.accelerations or ())
        point.time_from_start = _duration(command_point.time_from_start)
        message.points.append(point)
    return message


class ActionClientLike(Protocol):
    def wait_for_server(self, timeout_sec: float | None = None) -> bool: ...


class Ros2ControlExecutor:
    """Small adapter around the standard FollowJointTrajectory action.

    The caller supplies a ROS node so node ownership and executor threading
    remain with Photobot.  This class only sends a complete trajectory and
    reports the action result; it never connects to the FAIRINO SDK directly.
    """

    def __init__(
        self,
        node: Any,
        joint_names: Sequence[str],
        *,
        action_name: str = "/joint_trajectory_controller/follow_joint_trajectory",
    ) -> None:
        from control_msgs.action import FollowJointTrajectory
        from rclpy.action import ActionClient

        self._node = node
        self._action_type = FollowJointTrajectory
        self._client = ActionClient(node, FollowJointTrajectory, action_name)
        self._goal_handle: Any | None = None

        self._joint_names = tuple(joint_names)
        to_joint_trajectory_command(
            LegacyTrajectory(
                np.array([0.0, 1.0]),
                np.zeros((2, 6)),
                1.0,
                "validation",
            ),
            self._joint_names,
        )

    def execute(
        self,
        trajectory: Trajectory | LegacyTrajectory,
        *,
        timeout: float | None = None,
        goal_time_tolerance: float = 0.25,
    ) -> Any:
        """Send one trajectory and wait for its action result."""

        import rclpy

        if not self._client.wait_for_server(timeout_sec=timeout):
            raise ExecutionError("joint trajectory action server is unavailable")
        goal = self._action_type.Goal()
        goal.trajectory = to_ros_message(trajectory, self._joint_names)
        goal.goal_time_tolerance = _duration(goal_time_tolerance)
        send_future = self._client.send_goal_async(goal)
        rclpy.spin_until_future_complete(self._node, send_future, timeout_sec=timeout)
        if not send_future.done():
            raise ExecutionError("timed out while submitting trajectory")
        self._goal_handle = send_future.result()
        if self._goal_handle is None or not self._goal_handle.accepted:
            raise ExecutionError("joint trajectory controller rejected trajectory")
        result_future = self._goal_handle.get_result_async()
        rclpy.spin_until_future_complete(self._node, result_future, timeout_sec=timeout)
        if not result_future.done():
            raise ExecutionError("timed out while executing trajectory")
        result = result_future.result().result
        if result.error_code != 0:
            raise ExecutionError(
                f"joint trajectory controller failed with code {result.error_code}: "
                f"{result.error_string}"
            )
        return result

    def cancel(self, *, timeout: float | None = None) -> None:
        """Request cancellation of the currently active action goal."""

        import rclpy

        if self._goal_handle is None:
            return
        future = self._goal_handle.cancel_goal_async()
        rclpy.spin_until_future_complete(self._node, future, timeout_sec=timeout)
        if not future.done():
            raise ExecutionError("timed out while cancelling trajectory")
        self._goal_handle = None
