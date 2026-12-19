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
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import yaml
from scipy.spatial import ConvexHull, HalfspaceIntersection
from scipy.spatial.transform import Rotation

from sw.robot import curve as curves
from sw.robot.collision_model import adjacent_pairs, collision_urdf
from sw.robot.planner_contract import (
    Limits,
    PlanningError,
    SceneSnapshot,
    Trajectory,
)
from sw.robot.robot_model import BASE, JOINT_NAMES, LINK_NAMES, RobotModel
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
    scene: SceneSnapshot
    limits: Limits
    min_clearance: float = 0.0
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
        self._scene_key: tuple[str, float] | None = None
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
            for a, b in adjacent_pairs()
        )
        limits = {
            "has_velocity_limits": True,
            "max_velocity": MAX_SPEED,
            "has_acceleration_limits": True,
            "max_acceleration": MAX_ACCELERATION,
        }
        return {
            "robot_description": collision_urdf(self.model).replace(
                f'<robot name="{self.model.name}">', f'<robot name="{self.identity}">'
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

    # -- scene -----------------------------------------------------------------

    def set_scene(self, scene: SceneSnapshot, min_clearance: float) -> None:
        """Load the scene, with the robot's links grown by ``min_clearance``
        against the world. (Between two robot parts MoveIt checks contact only;
        the tool's own padding covers the mount.) Link padding is the same against
        every object, so it is the smallest clearance of the scene, and the objects
        that need more are grown by the rest."""
        if scene.model_hash != self.model.model_hash:
            raise PlanningError("the scene was made for another arm model")
        if scene.base_frame != BASE:
            raise PlanningError(f"the scene must be in {BASE}")
        key = (scene.revision, min_clearance)
        if key == self._scene_key:
            return
        from moveit_msgs.msg import (
            AllowedCollisionEntry,
            AttachedCollisionObject,
            LinkPadding,
            PlanningScene,
            PlanningSceneComponents,
        )
        from moveit_msgs.srv import ApplyPlanningScene, GetPlanningScene

        self._scene_key = None
        parts = PlanningSceneComponents
        request = GetPlanningScene.Request()
        request.components.components = (
            parts.ALLOWED_COLLISION_MATRIX
            | parts.WORLD_OBJECT_NAMES
            | parts.ROBOT_STATE_ATTACHED_OBJECTS
        )
        now = self._call(GetPlanningScene, request, 10).scene
        if now.world.collision_objects or now.robot_state.attached_collision_objects:
            raise PlanningError("a MoveGroup holds one scene: start another for this")

        message = PlanningScene(is_diff=True)
        message.robot_state.is_diff = True
        grow = min_clearance + scene.padding
        wanted = {
            o.object_id: min_clearance if o.clearance is None else o.clearance
            for o in scene.objects
            if o.link is None
        }
        smallest = min(wanted.values(), default=min_clearance)
        message.link_padding = [
            LinkPadding(link_name=link, padding=smallest + scene.padding)
            for link in (BASE, *LINK_NAMES)
        ]
        touching: dict[str, list[str]] = {}
        for a, b in scene.allowed_collision_pairs:
            touching.setdefault(a, []).append(b)
            touching.setdefault(b, []).append(a)
        for item in scene.objects:
            # Attached shapes get no link padding, so they are grown here.
            extra = grow if item.link else wanted[item.object_id] - smallest
            shape = _collision_message(item, extra)
            if item.link is None:
                message.world.collision_objects.append(shape)
            else:
                message.robot_state.attached_collision_objects.append(
                    AttachedCollisionObject(
                        link_name=item.link,
                        object=shape,
                        touch_links=touching.get(item.object_id, []),
                    )
                )
        # The matrix has to be sent whole: start from the server's own.
        matrix = now.allowed_collision_matrix
        names = list(matrix.entry_names)
        table = {
            (a, b): bool(matrix.entry_values[i].enabled[j])
            for i, a in enumerate(names)
            for j, b in enumerate(names)
        }
        for a, b in scene.allowed_collision_pairs:
            table[a, b] = table[b, a] = True
        every = sorted({name for pair in table for name in pair})
        matrix.entry_names = every
        matrix.entry_values = [
            AllowedCollisionEntry(enabled=[table.get((a, b), False) for b in every])
            for a in every
        ]
        message.allowed_collision_matrix = matrix
        answer = self._call(
            ApplyPlanningScene, ApplyPlanningScene.Request(scene=message), 20
        )
        if not answer.success:
            raise PlanningError("MoveIt refused the scene")
        loaded = self._call(GetPlanningScene, request, 10).scene
        have = {o.id for o in loaded.world.collision_objects}
        have |= {
            o.object.id for o in loaded.robot_state.attached_collision_objects
        }  # fmt: skip
        if have != {item.object_id for item in scene.objects}:
            raise PlanningError(f"MoveIt loaded {sorted(have)} of the scene")
        self._scene_key = key

    def check(self, q: np.ndarray) -> list[str | None]:
        """None for each collision-free position, else what touches what."""
        from moveit_msgs.srv import GetStateValidity

        if self._scene_key is None:
            raise PlanningError("no scene loaded")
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

        self.set_scene(request.scene, request.min_clearance)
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
    """The evaluator's collision check, for one scene."""

    def __init__(self, server: MoveGroup, scene: SceneSnapshot) -> None:
        self._server, self._scene = server, scene

    def check_path(self, q: np.ndarray, min_clearance: float) -> SceneReport:
        self._server.set_scene(self._scene, min_clearance)
        touching = self._server.check(q)
        hits = [i for i, what in enumerate(touching) if what]
        if not hits:
            closer = [
                f"{o.object_id} at {1000 * o.clearance:g} mm"
                for o in self._scene.objects
                if o.clearance is not None and o.clearance < min_clearance
            ]
            return SceneReport(
                True, min_clearance, len(touching), detail=", ".join(closer)
            )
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


def _collision_message(item: Any, grow: float) -> Any:
    from geometry_msgs.msg import Pose
    from moveit_msgs.msg import CollisionObject
    from shape_msgs.msg import SolidPrimitive

    kinds = {
        "box": SolidPrimitive.BOX,
        "sphere": SolidPrimitive.SPHERE,
        "cylinder": SolidPrimitive.CYLINDER,
    }
    if item.shape not in (*kinds, "convex"):
        raise PlanningError(f"{item.object_id}: {item.shape} is not supported")
    size = item.dimensions
    if item.shape == "box":
        size = size + 2 * grow
    elif item.shape == "sphere":
        size = size + grow
    elif item.shape == "cylinder":  # MoveIt wants (length, radius)
        size = np.array([size[1] + 2 * grow, size[0] + grow])
    pose = Pose()
    pose.position.x, pose.position.y, pose.position.z = map(float, item.pose[:3, 3])
    turn = Rotation.from_matrix(item.pose[:3, :3]).as_quat()
    o = pose.orientation
    o.x, o.y, o.z, o.w = map(float, turn)
    message = CollisionObject(id=item.object_id, operation=CollisionObject.ADD)
    message.header.frame_id = item.link or BASE
    if item.shape == "convex":
        message.meshes = [_hull_message(size, grow)]
        message.mesh_poses = [pose]
        return message
    message.primitives = [
        SolidPrimitive(type=kinds[item.shape], dimensions=[float(x) for x in size])
    ]
    message.primitive_poses = [pose]
    return message


def grown_hull(corners: np.ndarray, grow: float) -> tuple[np.ndarray, np.ndarray]:
    """Corners and outward triangles of the convex hull, every face moved out."""
    faces = np.unique(np.round(ConvexHull(corners).equations, 9), axis=0)
    faces[:, 3] -= grow
    moved = HalfspaceIntersection(faces, corners.mean(axis=0)).intersections
    moved = np.unique(np.round(moved, 6), axis=0)
    hull = ConvexHull(moved)
    triangles = hull.simplices.copy()
    a, b, c = (moved[triangles[:, i]] for i in range(3))
    inward = (np.cross(b - a, c - a) * hull.equations[:, :3]).sum(axis=1) < 0
    triangles[inward] = triangles[inward][:, ::-1]
    return moved, triangles


def _hull_message(corners: np.ndarray, grow: float) -> Any:
    """MoveIt checks a mesh's surface only. That is enough for the fixed objects: the
    arm is one connected body that starts outside, so it cannot be inside unseen."""
    from geometry_msgs.msg import Point
    from shape_msgs.msg import Mesh, MeshTriangle

    points, triangles = grown_hull(corners, grow)
    return Mesh(
        vertices=[Point(x=float(x), y=float(y), z=float(z)) for x, y, z in points],
        triangles=[MeshTriangle(vertex_indices=[int(i) for i in t]) for t in triangles],
    )
