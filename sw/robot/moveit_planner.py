"""MoveIt 2 planning adapter for the application planner contract.

MoveIt remains the collision-aware geometric planner; this adapter only
translates the application contract to the standard ``GetMotionPlan`` service
and converts the returned timed trajectory back to q/v/a samples.  It never
executes a trajectory.  The independent evaluator is still mandatory.
"""

from __future__ import annotations

import math
from typing import Any, Callable, Sequence

import numpy as np
from scipy.interpolate import BPoly
from scipy.spatial.transform import Rotation

from sw.robot.planner_contract import (
    JOINT_COUNT,
    Goal,
    Planner,
    PlanningError,
    PlanRequest,
    PlanResult,
    SceneSnapshot,
    Trajectory,
    UnsupportedRequest,
)


class MoveItPlanner(Planner):
    """Plan each authored keyframe segment through MoveIt's motion service."""

    def __init__(
        self,
        node: Any,
        *,
        joint_names: Sequence[str],
        group_name: str,
        tip_link: str,
        base_frame: str,
        scene_applier: Callable[[SceneSnapshot], None] | None = None,
        service_name: str = "/plan_kinematic_path",
    ) -> None:
        from moveit_msgs.srv import GetMotionPlan

        self._node = node
        self._joint_names = tuple(joint_names)
        if (
            len(self._joint_names) != JOINT_COUNT
            or len(set(self._joint_names)) != JOINT_COUNT
        ):
            raise ValueError("joint_names must contain six unique names")
        self._group_name = group_name
        self._tip_link = tip_link
        self._base_frame = base_frame
        self._scene_applier = scene_applier
        self._service_type = GetMotionPlan
        self._client = node.create_client(GetMotionPlan, service_name)

    def plan(self, request: PlanRequest) -> PlanResult:
        self._validate_capabilities(request)
        if request.scene is not None:
            if self._scene_applier is None:
                raise UnsupportedRequest("MoveIt planner requires a scene applier")
            self._scene_applier(request.scene)

        if not self._client.wait_for_service(timeout_sec=request.deadline):
            raise PlanningError("MoveIt planning service is unavailable")
        segments: list[tuple[np.ndarray, np.ndarray, np.ndarray]] = []
        for index, (start, goal) in enumerate(
            zip(request.goals, request.goals[1:], strict=True)
        ):
            response = self._plan_segment(request, start, goal)
            from moveit_msgs.msg import MoveItErrorCodes

            if response.error_code.val != MoveItErrorCodes.SUCCESS:
                raise PlanningError(
                    f"MoveIt failed at segment {index}: {response.error_code.val}"
                )
            segments.append(
                self._segment_arrays(
                    response.trajectory.joint_trajectory, request, index
                )
            )
        return self._combine_segments(request, segments)

    def _validate_capabilities(self, request: PlanRequest) -> None:
        if request.reference is not None:
            raise UnsupportedRequest(
                "MoveIt adapter does not implement reference corridors"
            )
        if request.max_stretch > 0:
            raise UnsupportedRequest(
                "MoveIt adapter supports fixed authored timing only"
            )
        if request.limits.joint_jerk is not None:
            raise UnsupportedRequest(
                "MoveIt adapter does not provide a hard jerk bound"
            )
        if request.min_clearance > 0:
            raise UnsupportedRequest(
                "MoveIt collision checking does not provide clearance"
            )

    def _plan_segment(self, request: PlanRequest, start: Goal, goal: Goal) -> Any:
        from moveit_msgs.msg import MotionPlanRequest

        service_request = self._service_type.Request()
        motion: MotionPlanRequest = service_request.motion_plan_request
        motion.group_name = self._group_name
        motion.start_state = self._robot_state(start.joints)
        motion.goal_constraints = [self._pose_goal(goal, request)]
        motion.path_constraints = self._path_constraints(request, start)
        motion.allowed_planning_time = float(request.deadline)
        motion.num_planning_attempts = 1
        motion.max_velocity_scaling_factor = 1.0
        motion.max_acceleration_scaling_factor = 1.0
        future = self._client.call_async(service_request)
        import rclpy

        rclpy.spin_until_future_complete(
            self._node, future, timeout_sec=request.deadline
        )
        if not future.done() or future.result() is None:
            raise PlanningError("MoveIt planning request timed out")
        return future.result().motion_plan_response

    def _robot_state(self, joints: np.ndarray) -> Any:
        from moveit_msgs.msg import RobotState

        state = RobotState()
        state.joint_state.name = list(self._joint_names)
        state.joint_state.position = [float(value) for value in joints]
        return state

    def _pose_goal(self, goal: Goal, request: PlanRequest) -> Any:
        from moveit_msgs.msg import (
            Constraints,
            OrientationConstraint,
            PositionConstraint,
        )
        from shape_msgs.msg import SolidPrimitive

        constraints = Constraints()
        position = PositionConstraint()
        position.header.frame_id = self._base_frame
        position.link_name = self._tip_link
        position.weight = 1.0
        sphere = SolidPrimitive(
            type=SolidPrimitive.SPHERE, dimensions=[goal.position_tolerance]
        )
        position.constraint_region.primitives = [sphere]
        position.constraint_region.primitive_poses = [self._pose(goal.pos, np.eye(3))]
        constraints.position_constraints = [position]

        orientation = OrientationConstraint()
        orientation.header.frame_id = self._base_frame
        orientation.link_name = self._tip_link
        orientation.orientation = self._quaternion(goal.rot)
        orientation.absolute_x_axis_tolerance = goal.pointing_tolerance
        orientation.absolute_y_axis_tolerance = goal.pointing_tolerance
        orientation.absolute_z_axis_tolerance = request.roll_tolerance
        orientation.weight = 1.0
        constraints.orientation_constraints = [orientation]
        return constraints

    def _path_constraints(self, request: PlanRequest, start: Goal) -> Any:
        from moveit_msgs.msg import (
            Constraints,
            OrientationConstraint,
            PositionConstraint,
        )
        from shape_msgs.msg import SolidPrimitive

        constraints = Constraints()
        orientation = OrientationConstraint()
        orientation.header.frame_id = self._base_frame
        orientation.link_name = self._tip_link
        orientation.orientation = self._quaternion(start.rot)
        orientation.absolute_x_axis_tolerance = math.pi
        orientation.absolute_y_axis_tolerance = math.pi
        orientation.absolute_z_axis_tolerance = request.roll_tolerance
        orientation.weight = 1.0
        constraints.orientation_constraints = [orientation]

        low, high = request.limits.workspace
        position = PositionConstraint()
        position.header.frame_id = self._base_frame
        position.link_name = self._tip_link
        position.weight = 1.0
        primitive = SolidPrimitive(
            type=SolidPrimitive.BOX,
            dimensions=(high - low).tolist(),
        )
        position.constraint_region.primitives = [primitive]
        position.constraint_region.primitive_poses = [
            self._pose((low + high) / 2, np.eye(3))
        ]
        constraints.position_constraints = [position]
        if request.subjects is not None:
            from moveit_msgs.msg import VisibilityConstraint

            visibility = VisibilityConstraint()
            visibility.sensor_pose.header.frame_id = self._base_frame
            visibility.sensor_pose.pose.orientation.w = 1.0
            visibility.target_pose.header.frame_id = self._base_frame
            visibility.target_pose.pose.position.x = float(
                np.mean(request.subjects[:, 0])
            )
            visibility.target_pose.pose.position.y = float(
                np.mean(request.subjects[:, 1])
            )
            visibility.target_pose.pose.position.z = float(
                np.mean(request.subjects[:, 2])
            )
            visibility.max_range_angle = request.aim_tolerance
            visibility.target_radius = request.aim_tolerance
            constraints.visibility_constraints = [visibility]
        return constraints

    @staticmethod
    def _pose(position: np.ndarray, rotation: np.ndarray) -> Any:
        from geometry_msgs.msg import Pose

        pose = Pose()
        pose.position.x, pose.position.y, pose.position.z = [
            float(value) for value in position
        ]
        pose.orientation = MoveItPlanner._quaternion(rotation)
        return pose

    @staticmethod
    def _quaternion(rotation: np.ndarray) -> Any:
        from geometry_msgs.msg import Quaternion

        x, y, z, w = Rotation.from_matrix(rotation).as_quat()
        return Quaternion(x=float(x), y=float(y), z=float(z), w=float(w))

    def _segment_arrays(
        self, trajectory: Any, request: PlanRequest, index: int
    ) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        order = [trajectory.joint_names.index(name) for name in self._joint_names]
        points = trajectory.points
        if len(points) < 2:
            raise PlanningError(f"MoveIt returned too few points at segment {index}")
        if any(not point.velocities or not point.accelerations for point in points):
            raise UnsupportedRequest(
                "MoveIt must return positions, velocities, and accelerations"
            )
        native_t = np.array(
            [
                point.time_from_start.sec + point.time_from_start.nanosec * 1e-9
                for point in points
            ]
        )
        keep = np.r_[True, np.diff(native_t) > 1e-9]
        native_t = native_t[keep]
        if native_t[-1] <= 0:
            raise PlanningError(f"MoveIt returned zero duration at segment {index}")
        q = np.array([point.positions for point in points], dtype=float)[keep][:, order]
        v = np.array([point.velocities for point in points], dtype=float)[keep][
            :, order
        ]
        a = np.array([point.accelerations for point in points], dtype=float)[keep][
            :, order
        ]
        duration = request.goals[index + 1].t - request.goals[index].t
        if native_t[-1] > duration + 1e-6:
            raise PlanningError(
                f"MoveIt segment {index} needs {native_t[-1]:.3f}s, "
                f"authored duration is {duration:.3f}s"
            )
        scale = duration / native_t[-1]
        return native_t * scale, q, np.stack((v / scale, a / scale**2), axis=1)

    def _combine_segments(
        self,
        request: PlanRequest,
        segments: list[tuple[np.ndarray, np.ndarray, np.ndarray]],
    ) -> PlanResult:
        sample_times: list[float] = []
        samples_q: list[np.ndarray] = []
        samples_v: list[np.ndarray] = []
        samples_a: list[np.ndarray] = []
        offset = 0.0
        for index, (times, q, derivatives) in enumerate(segments):
            values = np.stack((q, derivatives[:, 0], derivatives[:, 1]), axis=1)
            curve = BPoly.from_derivatives(times, values)
            duration = request.goals[index + 1].t - request.goals[index].t
            count = max(1, math.ceil(duration / request.sample_period))
            local_t = np.linspace(0.0, duration, count + 1)
            local_q = np.asarray(curve(local_t), dtype=float)
            local_v = np.asarray(curve(local_t, 1), dtype=float)
            local_a = np.asarray(curve(local_t, 2), dtype=float)
            if index:
                local_t, local_q, local_v, local_a = (
                    values[1:] for values in (local_t, local_q, local_v, local_a)
                )
            sample_times.extend((offset + local_t).tolist())
            samples_q.extend(local_q)
            samples_v.extend(local_v)
            samples_a.extend(local_a)
            offset += duration
        trajectory = Trajectory(
            np.array(sample_times),
            np.array(samples_q),
            np.array(samples_v),
            np.array(samples_a),
        )
        return PlanResult(trajectory, np.array([goal.t for goal in request.goals]))

    def close(self) -> None:
        """No process ownership; the caller owns the ROS node and context."""
