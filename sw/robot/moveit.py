"""MoveIt 2: the collision authority, and the planner of approach and return.

``MoveGroup`` starts its own planning-only move_group: no robot driver, no
trajectory execution. Its name is unique and is verified in its answers, so a
server left over from another run can never answer for it. It needs a shell with
ROS 2 and the workspace that has ``fairino_description`` sourced.
"""

from __future__ import annotations

import ctypes
import os
import random
import signal
import subprocess
import tempfile
import time
import uuid
import xml.etree.ElementTree as ElementTree
from dataclasses import dataclass
from itertools import combinations
from pathlib import Path
from typing import Any

import numpy as np
import yaml

from sw.robot import curve as curves
from sw.robot.planner_contract import (
    Limits,
    PlanningError,
    Trajectory,
)
from sw.robot.robot_model import (
    BASE,
    CLEARANCE,
    JOINT_NAMES,
    PLATE_CLEARANCE,
    RobotModel,
)
from sw.robot.trajectory_evaluator import SceneReport

GROUP = "arm"
PLANNING_DOMAINS = range(150, 200)  # never the domains used by the executors
IN_FLIGHT = 8  # validity requests waiting at once; a ROS service queue holds 10
MAX_SPEED, MAX_ACCELERATION = 10.0, 60.0  # rad/s, rad/s^2: scaled per request


class MoveItUnavailable(RuntimeError):
    """MoveIt could not be started or did not answer."""


@dataclass(frozen=True, eq=False)
class TransitRequest:
    """Move between two joint positions, e.g. to a shot's start. No camera rules."""

    start_joints: np.ndarray
    goal_joints: np.ndarray
    limits: Limits
    speed_scale: float = 0.25
    sample_period: float = 0.01
    deadline: float = 10.0

    def __post_init__(self) -> None:
        for name in ("start_joints", "goal_joints"):
            joints = np.array(getattr(self, name), dtype=float)
            if joints.shape != (6,) or not np.isfinite(joints).all():
                raise ValueError(f"{name} must be six finite values")
            low, high = self.limits.joint_lower, self.limits.joint_upper
            if (joints < low).any() or (joints > high).any():
                raise ValueError(f"{name} are outside the joint limits")
            joints.setflags(write=False)
            object.__setattr__(self, name, joints)
        if not 0 < self.speed_scale <= 1:
            raise ValueError("speed_scale must be in (0, 1]")


class MoveGroup:
    """A private move_group for one arm model."""

    def __init__(self, model: RobotModel, *, start_timeout: float = 30.0) -> None:
        os.environ.setdefault("ROS_AUTOMATIC_DISCOVERY_RANGE", "LOCALHOST")
        try:
            import rclpy
            from ament_index_python.packages import get_package_prefix
            from moveit_msgs.srv import (
                ApplyPlanningScene,
                GetMotionPlan,
                GetPlanningScene,
                GetStateValidity,
            )

            get_package_prefix("fairino_description")
            prefix = get_package_prefix("moveit_ros_move_group")
        except Exception as exc:  # noqa: BLE001 - ImportError or PackageNotFoundError
            raise MoveItUnavailable(
                "MoveIt needs a shell with ROS 2 and the frcobot_ros2 workspace "
                f"sourced ({exc})"
            ) from exc
        self.model = model
        self._rclpy = rclpy
        self.identity = f"{model.name}_{model.model_hash[:8]}_{uuid.uuid4().hex[:8]}"
        self._dir = tempfile.TemporaryDirectory(prefix="photobot_move_group_")
        params = Path(self._dir.name) / "params.yaml"
        params.write_text(
            yaml.safe_dump({"/**": {"ros__parameters": self._parameters()}})
        )
        self.log = Path(self._dir.name) / "move_group.log"
        domain = random.choice(PLANNING_DOMAINS)
        namespace = f"/planning_{self.identity}"
        binary = Path(prefix) / "lib/moveit_ros_move_group/move_group"
        command = [str(binary), "--ros-args", "-r", f"__ns:={namespace}"]
        command += ["--params-file", str(params)]
        with self.log.open("w") as log:
            self._server = subprocess.Popen(
                command,
                stdout=log,
                stderr=subprocess.STDOUT,
                env=os.environ | {"ROS_DOMAIN_ID": str(domain)},
                start_new_session=True,
                preexec_fn=die_with_parent,
            )
        self._context = rclpy.Context()
        rclpy.init(context=self._context, domain_id=domain)
        self._node = rclpy.create_node("photobot_planning", context=self._context)
        self._executor = rclpy.executors.SingleThreadedExecutor(context=self._context)
        self._executor.add_node(self._node)
        self._clients = {
            kind: self._node.create_client(kind, f"{namespace}/{name}")
            for kind, name in (
                (GetStateValidity, "check_state_validity"),
                (ApplyPlanningScene, "apply_planning_scene"),
                (GetPlanningScene, "get_planning_scene"),
                (GetMotionPlan, "plan_kinematic_path"),
            )
        }
        try:
            end = time.monotonic() + start_timeout
            for client in self._clients.values():
                while not client.wait_for_service(timeout_sec=0.2):
                    if self._server.poll() is not None or time.monotonic() > end:
                        raise MoveItUnavailable(
                            f"move_group did not start: {self._log_tail()}"
                        )
            self._verify_identity()
        except BaseException:
            self.close()
            raise

    # -- lifecycle -------------------------------------------------------------

    def __enter__(self) -> "MoveGroup":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def close(self) -> None:
        """End this object's own server and ROS context. Idempotent."""
        server, self._server = self._server, None
        if server is None:
            return
        self._executor.shutdown()
        self._node.destroy_node()
        self._rclpy.shutdown(context=self._context)
        # move_group is known to hang when interrupted: ask once, then kill.
        for sig in (signal.SIGTERM, signal.SIGKILL):
            if server.poll() is None:
                os.killpg(server.pid, sig)
                try:
                    server.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    pass
        self._dir.cleanup()

    def _log_tail(self) -> str:
        return " | ".join(self.log.read_text(errors="replace").splitlines()[-4:])

    def _call(self, kind: Any, request: Any, timeout: float) -> Any:
        return self._wait([self._clients[kind].call_async(request)], timeout)[0]

    def _wait(self, futures: list, timeout: float) -> list:
        end = time.monotonic() + timeout
        for future in futures:
            left = max(0.0, end - time.monotonic())
            self._executor.spin_until_future_complete(future, timeout_sec=left)
            if not future.done():
                raise MoveItUnavailable(f"move_group gave no answer in {timeout:g} s")
        return [future.result() for future in futures]

    def _verify_identity(self) -> None:
        from moveit_msgs.msg import PlanningSceneComponents
        from moveit_msgs.srv import GetPlanningScene

        request = GetPlanningScene.Request()
        request.components.components = PlanningSceneComponents.SCENE_SETTINGS
        name = self._call(GetPlanningScene, request, 10).scene.robot_model_name
        if name != self.identity:
            raise MoveItUnavailable(f"another server answered: {name!r}")

    def _parameters(self) -> dict[str, Any]:
        from ament_index_python.packages import get_package_share_directory

        defaults = (
            Path(get_package_share_directory("moveit_configs_utils"))
            / "default_configs"
        )
        ompl = yaml.safe_load((defaults / "ompl_planning.yaml").read_text())
        ompl |= yaml.safe_load((defaults / "ompl_defaults.yaml").read_text())
        ompl[GROUP] = {"planner_configs": ["RRTConnect"]}
        ignored = "".join(
            f'<disable_collisions link1="{a}" link2="{b}" reason="Adjacent"/>'
            for a, b in same_body(self.model.checked_urdf)
        )
        limits = {
            "has_velocity_limits": True,
            "max_velocity": MAX_SPEED,
            "has_acceleration_limits": True,
            "max_acceleration": MAX_ACCELERATION,
        }
        return {
            "robot_description": self.model.checked_urdf.replace(
                'name="photobot"', f'name="{self.identity}"', 1
            ),
            "robot_description_semantic": f'<robot name="{self.identity}">'
            f'<group name="{GROUP}"><chain base_link="{BASE}" tip_link="link6"/>'
            f"</group>{ignored}</robot>",
            "robot_description_planning": {
                "joint_limits": {joint: dict(limits) for joint in JOINT_NAMES}
            },
            "planning_pipelines": {"pipeline_names": ["ompl"]},
            "default_planning_pipeline": "ompl",
            "ompl": ompl,
            "allow_trajectory_execution": False,
            "publish_planning_scene": False,
        }

    def check(self, q: np.ndarray) -> list[str | None]:
        """None for each collision-free position, else what touches what."""
        from moveit_msgs.srv import GetStateValidity

        client, out = self._clients[GetStateValidity], []
        q = np.atleast_2d(q)
        for start in range(0, len(q), IN_FLIGHT):
            futures = []
            for joints in q[start : start + IN_FLIGHT]:
                request = GetStateValidity.Request(group_name="")
                request.robot_state = _robot_state(joints)
                futures.append(client.call_async(request))
            for answer in self._wait(futures, 30):
                if answer.valid:
                    out.append(None)
                    continue
                pairs = {
                    " and ".join(sorted((c.contact_body_1, c.contact_body_2)))
                    for c in answer.contacts
                }
                out.append(", ".join(sorted(pairs)) or "invalid state")
        return out

    # -- approach and return ------------------------------------------------------

    def plan_transit(self, request: TransitRequest) -> Trajectory:
        """A collision-free move at a fraction of the limits. Like every plan it
        must still pass ``evaluate_transit``."""
        from moveit_msgs.msg import Constraints, JointConstraint, MoveItErrorCodes
        from moveit_msgs.srv import GetMotionPlan

        if np.abs(request.goal_joints - request.start_joints).max() < 1e-6:
            raise PlanningError("already there: nothing to plan")
        limits, scale = request.limits, request.speed_scale
        call = GetMotionPlan.Request()
        motion = call.motion_plan_request
        motion.group_name, motion.planner_id = GROUP, "RRTConnect"
        motion.allowed_planning_time = float(request.deadline)
        motion.num_planning_attempts = 4
        motion.max_velocity_scaling_factor = min(
            1.0, scale * float(limits.joint_speed.min()) / MAX_SPEED
        )
        motion.max_acceleration_scaling_factor = min(
            1.0, scale * float(limits.joint_acceleration.min()) / MAX_ACCELERATION
        )
        motion.start_state = _robot_state(request.start_joints)
        motion.goal_constraints = [
            Constraints(
                joint_constraints=[
                    JointConstraint(
                        joint_name=name,
                        position=float(value),
                        tolerance_above=1e-5,
                        tolerance_below=1e-5,
                        weight=1.0,
                    )
                    for name, value in zip(
                        JOINT_NAMES, request.goal_joints, strict=True
                    )
                ]
            )
        ]
        answer = self._call(GetMotionPlan, call, request.deadline * 2 + 10)
        response = answer.motion_plan_response
        if response.error_code.val != MoveItErrorCodes.SUCCESS:
            raise PlanningError(
                f"MoveIt found no transit (code {response.error_code.val})"
            )
        points = response.trajectory.joint_trajectory.points
        names = response.trajectory.joint_trajectory.joint_names
        order = [names.index(name) for name in JOINT_NAMES]
        t = np.array(
            [p.time_from_start.sec + p.time_from_start.nanosec * 1e-9 for p in points]
        )
        q, v, a = (
            np.array([getattr(p, field) for p in points])[:, order]
            for field in ("positions", "velocities", "accelerations")
        )
        keep = np.append(True, np.diff(t) > 1e-6)
        t, q, v, a = t[keep], q[keep], v[keep], a[keep]
        # MoveIt's first sample is already moving and its acceleration steps at
        # both ends. Start and end at rest; the evaluator judges the result.
        v[[0, -1]] = a[[0, -1]] = 0.0
        path = curves.quintic(t, q, v, a)
        count = max(1, int(np.ceil(t[-1] / request.sample_period)))
        times = np.linspace(0.0, t[-1], count + 1)
        return Trajectory(times, path(times), path(times, 1), path(times, 2))


class MoveItSceneChecker:
    """The evaluator's collision check. The clearance is part of the model."""

    def __init__(self, server: MoveGroup) -> None:
        self._server = server

    def check_path(self, q: np.ndarray, min_clearance: float) -> SceneReport:
        if min_clearance > CLEARANCE:
            raise PlanningError(f"the model is made for {1000 * CLEARANCE:g} mm")
        touching = self._server.check(q)
        hits = [i for i, what in enumerate(touching) if what]
        if not hits:
            closer = ""
            if PLATE_CLEARANCE < min_clearance:
                closer = f"pedestal_plate at {1000 * PLATE_CLEARANCE:g} mm"
            return SceneReport(True, min_clearance, len(touching), detail=closer)
        return SceneReport(
            False,
            min_clearance,
            len(touching),
            hits[0],
            f"{touching[hits[0]]} ({len(hits)} of {len(touching)} positions)",
        )


def die_with_parent() -> None:
    """Linux: end move_group if this process dies, so none is left running."""
    ctypes.CDLL(None).prctl(1, signal.SIGKILL)  # PR_SET_PDEATHSIG


def _robot_state(joints: np.ndarray) -> Any:
    from moveit_msgs.msg import RobotState

    state = RobotState(is_diff=True)  # keep the attached tool
    state.joint_state.name = list(JOINT_NAMES)
    state.joint_state.position = [float(x) for x in joints]
    return state


def same_body(urdf: str) -> list[tuple[str, str]]:
    """Pairs that are not checked against each other: links without a joint between
    them, which never move relative to each other, and links joined by a joint, which
    always touch. Every other pair is checked."""
    joints = ElementTree.fromstring(urdf).findall("joint")
    ends = [
        (joint.find("parent").get("link"), joint.find("child").get("link"), joint)
        for joint in joints
    ]
    body: dict[str, str] = {BASE: BASE}  # link -> first link of its rigid body
    for parent, child, joint in ends:  # xacro writes a parent before its children
        body[child] = body[parent] if joint.get("type") == "fixed" else child
    pairs = [(a, b) for a, b in combinations(body, 2) if body[a] == body[b]]
    moving = [(a, b) for a, b, joint in ends if joint.get("type") != "fixed"]
    return pairs + moving
