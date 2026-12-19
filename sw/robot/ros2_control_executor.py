"""Play trajectories through ros2_control's joint_trajectory_controller.

``RosControlSession`` owns everything that touches the robot for the life of the
app: one ros2_control_node with the Fairino driver, and so one controller
connection. It is never reopened by itself: after a fault the operator closes it.
It needs a shell with ROS 2, ros2_control and the fixed driver sourced.
"""

from __future__ import annotations

import collections
import enum
import math
import os
import signal
import subprocess
import tempfile
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
import yaml

from sw.robot import curve as curves
from sw.robot.deployment import DeploymentProfile
from sw.robot.legacy_trajectory import LegacyTrajectory
from sw.robot.moveit import die_with_parent
from sw.robot.planner_contract import Limits, Trajectory
from sw.robot.robot_model import JOINT_NAMES, RobotModel

CONTROLLER = "arm_controller"
START_TOLERANCE = math.radians(0.5)  # rad: arm against the trajectory's first row
STATE_TIMEOUT = 0.25  # s without joint states: the state is unknown
STILL_WINDOW = 0.2  # s without movement that counts as stopped
STILL_RANGE = math.radians(0.02)  # rad within that window
# The arm follows ServoJ with a constant delay (36 ms on the simulator, within 0.2 deg
# once that is removed), so the error grows with speed. To be measured on the real arm.
LAG_ALLOWANCE = 0.05  # s
PATH_MARGIN = math.radians(1.5)  # rad on top of it: beyond this the motion aborts
GOAL_TOLERANCE = math.radians(0.2)  # rad, at the end
START_DELAY = 0.1  # s from sending to the first row, so that its time is known
STOP_LATENCY = 0.05  # s a stop needs to reach the controller; still on the path
STOP_TIMES = np.arange(0.1, 1.55, 0.05)  # s, the shortest within the limits is used
GOAL_TIME = 1.0  # s allowed to settle within it


def path_tolerance(trajectory: Trajectory | LegacyTrajectory) -> np.ndarray:
    """Largest allowed joint error (rad) while this trajectory plays."""
    speed = np.abs(np.diff(trajectory.q, axis=0)) / np.diff(trajectory.t)[:, None]
    return PATH_MARGIN + LAG_ALLOWANCE * speed.max(axis=0)


def stopping_trajectory(
    trajectory: Trajectory, elapsed: float, acceleration: np.ndarray
) -> Trajectory:
    """The same path from its start, but slowing to rest after ``elapsed``.

    It shares the original's clock and samples until then, so switching to it does
    not move the commanded position. (The controller's own cancel commands the
    measured position, a step of several degrees at speed that ServoJ rejects.)
    """
    path = curves.quintic(trajectory.t, trajectory.q, trajectory.v, trajectory.a)
    period, end = trajectory.t[1], trajectory.t[-1]
    first = min(max(1, math.ceil(elapsed / period)), len(trajectory.t) - 1)
    before = trajectory.t[: first + 1]
    for duration in STOP_TIMES:
        count = math.ceil(duration / period)
        duration = count * period
        x = np.arange(1, count + 1) / count
        # Path speed 1 -> 0 as a smoothstep, its integral and its derivative.
        speed = 1 - x * x * (3 - 2 * x)
        s = before[-1] + duration * (x - x**3 + x**4 / 2)
        slowing = -6 * x * (1 - x) / duration
        s, speed, slowing = (
            np.minimum(s, end),
            np.where(s < end, speed, 0.0),
            np.where(s < end, slowing, 0.0),
        )
        v = path(s, 1) * speed[:, None]
        a = path(s, 2) * speed[:, None] ** 2 + path(s, 1) * slowing[:, None]
        if (np.abs(a) <= acceleration).all():
            break
    v[-1] = a[-1] = 0.0
    n = len(before)
    return Trajectory(
        np.arange(n + count) * period,
        np.concatenate([trajectory.q[:n], path(s)]),
        np.concatenate([trajectory.v[:n], v]),
        np.concatenate([trajectory.a[:n], a]),
    )


class Alarms(enum.Enum):
    CLEAR = "clear"  # the controller reports no fault in current data
    ACTIVE = "active"
    UNKNOWN = "unknown"  # not measured, or not current: never read as clear


class ExecutionError(RuntimeError):
    """A trajectory was refused, or did not end as it should."""


class ExecutionCancelled(ExecutionError):
    """The trajectory was cancelled and the arm is known to stand still."""


@dataclass
class ExecutionRecord:
    """What happened, in time.monotonic() seconds. ``rows`` hold (time, commanded
    and measured joints) as the controller reported them."""

    sent: float = 0.0
    accepted: float = 0.0
    start: float = 0.0  # when the first row was due
    moving: float | None = None
    ended: float = 0.0
    error_code: int | None = None
    message: str = ""
    rows: list[tuple[float, np.ndarray, np.ndarray]] = field(default_factory=list)

    def tracking(self) -> dict[str, float]:
        """Largest and RMS error (deg), report rate and the lag that explains most."""
        if len(self.rows) < 10:
            return {}
        t = np.array([r[0] for r in self.rows])
        wanted, actual = (np.array([r[k] for r in self.rows]) for k in (1, 2))
        error = np.degrees(wanted - actual)
        lags = np.arange(0, 0.2, 0.002)
        inside = t >= t[0] + lags[-1]
        rms = [
            np.sqrt(
                np.mean(
                    [
                        (
                            np.interp(t[inside] - lag, t, wanted[:, j])
                            - actual[inside, j]
                        )
                        ** 2
                        for j in range(6)
                    ]
                )
            )
            for lag in lags
        ]
        gaps = np.diff(t)
        return {
            "max_error_deg": float(np.abs(error).max()),
            "rms_error_deg": float(np.sqrt((error**2).mean())),
            "lag_s": float(lags[int(np.argmin(rms))]),
            "rms_error_without_lag_deg": float(np.degrees(min(rms))),
            "reports": len(t),
            "median_gap_ms": float(1000 * np.median(gaps)),
            "max_gap_ms": float(1000 * gaps.max()),
        }


def to_ros_message(trajectory: Trajectory | LegacyTrajectory) -> Any:
    """The same samples as a JointTrajectory. A published motion has positions only,
    which the controller joins with straight lines; nothing is made up for it."""
    from trajectory_msgs.msg import JointTrajectory, JointTrajectoryPoint

    message = JointTrajectory(joint_names=list(JOINT_NAMES))
    planned = isinstance(trajectory, Trajectory)
    for i, t in enumerate(trajectory.t):
        point = JointTrajectoryPoint(positions=trajectory.q[i].tolist())
        if planned:
            point.velocities = trajectory.v[i].tolist()
            point.accelerations = trajectory.a[i].tolist()
        point.time_from_start = _duration(float(t))
        message.points.append(point)
    return message


def _duration(seconds: float) -> Any:
    from builtin_interfaces.msg import Duration

    nanoseconds = round(seconds * 1e9)
    return Duration(sec=nanoseconds // 10**9, nanosec=nanoseconds % 10**9)


class RosControlSession:
    def __init__(
        self,
        profile: DeploymentProfile,
        model: RobotModel,
        *,
        log_dir: Path | None = None,
    ) -> None:
        self.profile, self.model = profile, model
        self._temporary = None
        if log_dir is None:
            self._temporary = tempfile.TemporaryDirectory(prefix="photobot_control_")
            log_dir = Path(self._temporary.name)
        self.log_dir = Path(log_dir)
        self._node_process: subprocess.Popen | None = None
        self._lock = threading.Lock()
        self._stop_lock = threading.Lock()
        self._states: collections.deque = collections.deque(maxlen=400)
        self._record: ExecutionRecord | None = None
        self._goal: Any = None
        self._cancelling = False
        self._stopping: Any = None
        self._playing: tuple[Trajectory, np.ndarray, Any, float] | None = None
        self._thread: threading.Thread | None = None
        self._node: Any = None

    # -- lifecycle -------------------------------------------------------------

    def start(self, timeout: float = 40.0) -> None:
        """Connect and activate. The arm is held where it is."""
        os.environ.setdefault("ROS_AUTOMATIC_DISCOVERY_RANGE", "LOCALHOST")
        try:
            import rclpy
            from ament_index_python.packages import get_package_prefix
            from control_msgs.action import FollowJointTrajectory
            from control_msgs.msg import JointTrajectoryControllerState
            from rclpy.action import ActionClient
            from rclpy.qos import DurabilityPolicy, QoSProfile
            from sensor_msgs.msg import JointState
            from std_msgs.msg import String

            control = get_package_prefix("controller_manager")
            if not self.profile.mock:
                get_package_prefix(self.profile.driver_package)
        except Exception as exc:  # noqa: BLE001 - ImportError or PackageNotFoundError
            raise ExecutionError(
                "the ROS backend needs a shell with ROS 2, ros2_control and the "
                f"Fairino driver sourced ({exc})"
            ) from exc
        self._rclpy, self._action = rclpy, FollowJointTrajectory
        self.log_dir.mkdir(parents=True, exist_ok=True)
        name = self.profile.target.value + ("_mock" if self.profile.mock else "")
        namespace = f"/photobot_{name}_{uuid.uuid4().hex[:8]}"
        params = self.log_dir / "controllers.yaml"
        params.write_text(yaml.safe_dump(self._parameters()))
        env = os.environ | {
            "ROS_DOMAIN_ID": str(self.profile.ros_domain),
            "ROS_HOME": str(self.log_dir / "ros_home"),
        }
        deadline = time.monotonic() + timeout
        self._control_log = self.log_dir / "ros2_control.log"
        node = f"{control}/lib/controller_manager/ros2_control_node"
        ros = ["--ros-args", "-r", f"__ns:={namespace}", "--params-file", str(params)]
        with self._control_log.open("w") as log:
            self._node_process = subprocess.Popen(
                [node, *ros],
                stdout=log,
                stderr=subprocess.STDOUT,
                env=env,
                start_new_session=True,
                preexec_fn=die_with_parent,
            )
        try:
            self._context = rclpy.Context()
            rclpy.init(context=self._context, domain_id=self.profile.ros_domain)
            self._node = rclpy.create_node(
                "photobot_executor", context=self._context, namespace=namespace
            )
            latched = QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL)
            publisher = self._node.create_publisher(
                String, "robot_description", latched
            )
            publisher.publish(String(data=self._urdf()))
            self._node.create_subscription(
                JointState, "joint_states", self._on_state, 50
            )
            self._node.create_subscription(
                JointTrajectoryControllerState,
                f"{CONTROLLER}/controller_state",
                self._on_controller_state,
                50,
            )
            self._client = ActionClient(
                self._node,
                FollowJointTrajectory,
                f"{CONTROLLER}/follow_joint_trajectory",
            )
            self._executor = rclpy.executors.SingleThreadedExecutor(
                context=self._context
            )
            self._executor.add_node(self._node)
            self._thread = threading.Thread(
                target=self._spin, name="ros-control", daemon=True
            )
            self._thread.start()
            spawner = f"{control}/lib/controller_manager/spawner"
            command = [spawner, "joint_state_broadcaster", CONTROLLER]
            command += ["-c", f"{namespace}/controller_manager"]
            command += ["--param-file", str(params)]
            (self.log_dir / "ros_home" / "locks").mkdir(parents=True, exist_ok=True)
            with (self.log_dir / "spawner.log").open("w") as log:
                spawn = subprocess.Popen(
                    command,
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    env=env,
                    preexec_fn=die_with_parent,
                )
            try:
                while spawn.poll() is None:
                    if self._node_process.poll() is not None:
                        raise ExecutionError(f"the driver stopped: {self._log_tail()}")
                    if time.monotonic() > deadline:
                        raise ExecutionError(f"no start: {self._log_tail()}")
                    time.sleep(0.05)
            finally:
                if spawn.poll() is None:
                    spawn.kill()
                    spawn.wait()
            if spawn.returncode:
                raise ExecutionError(f"controllers not started: {self._log_tail()}")
            if not self.profile.mock:
                self._verify_robot()
            while not self.fresh or not self._client.server_is_ready():
                if time.monotonic() > deadline:
                    raise ExecutionError("no joint states from the driver")
                time.sleep(0.02)
        except BaseException:
            self.close()
            raise

    def _verify_robot(self) -> None:
        """The driver checked the model before enabling motion. A driver without
        that check also lacks the fault handling, so it is refused."""
        log = self._control_log.read_text(errors="replace")
        if f"Controller IP: {self.profile.endpoint}" not in log:
            raise ExecutionError("the driver connected to another address")
        line = next((x for x in log.splitlines() if "Robot: " in x), "")
        if self.profile.expected_robot not in line:
            raise ExecutionError(
                "the driver did not confirm the robot model: build the driver with "
                "the fault handling fixes (see docs/runbooks/ros-motion.md)"
            )

    def _log_tail(self) -> str:
        lines = self._control_log.read_text(errors="replace").splitlines()
        errors = [x for x in lines if "ERROR" in x or "what()" in x]
        return " | ".join((errors or lines)[-3:])

    def _parameters(self) -> dict[str, Any]:
        joint = {"trajectory": PATH_MARGIN, "goal": GOAL_TOLERANCE}
        constraints: dict[str, Any] = {name: dict(joint) for name in JOINT_NAMES}
        # Only positions are measured, so a stopped velocity cannot be checked here.
        constraints |= {"goal_time": GOAL_TIME, "stopped_velocity_tolerance": 0.0}
        controllers = {
            "joint_state_broadcaster": "joint_state_broadcaster/JointStateBroadcaster",
            CONTROLLER: "joint_trajectory_controller/JointTrajectoryController",
        }
        manager: dict[str, Any] = {"update_rate": self.profile.update_rate}
        manager |= {name: {"type": kind} for name, kind in controllers.items()}
        return {
            "/**/controller_manager": {"ros__parameters": manager},
            f"/**/{CONTROLLER}": {
                "ros__parameters": {
                    "joints": list(JOINT_NAMES),
                    "command_interfaces": ["position"],
                    "state_interfaces": ["position"],
                    "allow_partial_joints_goal": False,
                    "action_monitor_rate": 50.0,
                    "constraints": constraints,
                }
            },
        }

    def _urdf(self) -> str:
        if self.profile.mock:
            hardware = "<plugin>mock_components/GenericSystem</plugin>"
        else:
            hardware = (
                f"<plugin>{self.profile.driver_package}/FairinoHardwareInterface"
                "</plugin>"
                f'<param name="controller_ip">{self.profile.endpoint}</param>'
                f'<param name="expected_robot">{self.profile.expected_robot}</param>'
            )
        joints = "".join(
            f'<joint name="{name}"><command_interface name="position"/>'
            '<state_interface name="position"><param name="initial_value">0.0</param>'
            "</state_interface></joint>"
            for name in JOINT_NAMES
        )
        control = (
            f'<ros2_control name="fairino" type="system"><hardware>{hardware}'
            f"</hardware>{joints}</ros2_control>"
        )
        return self.model.urdf().replace("</robot>", control + "</robot>")

    def close(self) -> None:
        """Stop the arm, then end the connection. Idempotent."""
        process, self._node_process = self._node_process, None
        if self._thread is not None:
            self.cancel()
        if process is not None and process.poll() is None:
            # SIGINT lets the driver leave servo mode, stop the arm and disconnect.
            os.killpg(process.pid, signal.SIGINT)
            try:
                process.wait(timeout=15)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait()
        thread, self._thread = self._thread, None
        if thread is not None:
            self._executor.shutdown()
            thread.join(timeout=5)
        if self._node is not None:
            self._node.destroy_node()
            self._node = None
            self._rclpy.shutdown(context=self._context)
        if self._temporary is not None:
            self._temporary.cleanup()

    def _spin(self) -> None:
        from rclpy.executors import ExternalShutdownException

        try:
            self._executor.spin()
        except ExternalShutdownException:
            pass

    # -- state -------------------------------------------------------------------

    def _on_state(self, message: Any) -> None:
        order = [message.name.index(name) for name in JOINT_NAMES]
        joints = np.array(message.position)[order]
        with self._lock:
            self._states.append((time.monotonic(), joints))

    def _on_controller_state(self, message: Any) -> None:
        now = time.monotonic()
        record = self._record
        if record is None or len(message.feedback.positions) != 6:
            return
        order = [message.joint_names.index(name) for name in JOINT_NAMES]
        wanted = np.array(message.reference.positions)[order]
        record.rows.append((now, wanted, np.array(message.feedback.positions)[order]))

    @property
    def fresh(self) -> bool:
        """Joint states keep arriving. The driver stops them when the controller's
        own packets stop, so this is not only about ROS messages."""
        with self._lock:
            last = self._states[-1][0] if self._states else -math.inf
        return time.monotonic() - last < STATE_TIMEOUT

    def joints(self) -> np.ndarray:
        """Measured joints (rad). Raises when they are not current."""
        if not self.fresh:
            raise ExecutionError("the arm's position is unknown (no fresh state)")
        with self._lock:
            return self._states[-1][1].copy()

    def standing_still(self) -> bool | None:
        """True or False from measured joints; None when that cannot be told."""
        now = time.monotonic()
        if not self.fresh:
            return None
        with self._lock:
            recent = [q for t, q in self._states if now - t <= STILL_WINDOW]
            covered = bool(self._states) and now - self._states[0][0] >= STILL_WINDOW
        if not covered or len(recent) < 5:
            return None
        return bool(np.ptp(np.array(recent), axis=0).max() <= STILL_RANGE)

    def wait_until_still(self, timeout: float = 3.0) -> bool:
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if self.standing_still():
                return True
            time.sleep(0.02)
        return False

    def alarms(self) -> Alarms:
        """The driver checks the controller's fault code in every packet and stops
        passing on joint states after a fault, so fresh states mean no fault."""
        if self.profile.mock:
            return Alarms.UNKNOWN  # there is no controller to ask
        if self._node_process is None:
            return Alarms.UNKNOWN
        if "Controller fault" in self._control_log.read_text(errors="replace"):
            return Alarms.ACTIVE
        return Alarms.CLEAR if self.alive and self.fresh else Alarms.UNKNOWN

    @property
    def alive(self) -> bool:
        return self._node_process is not None and self._node_process.poll() is None

    # -- motion --------------------------------------------------------------------

    def execute(
        self,
        trajectory: Trajectory | LegacyTrajectory,
        limits: Limits,
        *,
        margin: float = 3.0,
    ) -> ExecutionRecord:
        """Play one trajectory and return when it has ended. The caller has already
        had it evaluated. Raises ExecutionError unless it really reached its end."""
        error = np.abs(self.joints() - trajectory.q[0]).max()
        if error > START_TOLERANCE:
            raise ExecutionError(
                f"the arm is {math.degrees(error):.2f} deg from the start"
            )
        if self._record is not None:
            raise ExecutionError("another trajectory is being played")
        goal = self._goal_message(trajectory, path_tolerance(trajectory))
        smooth = (
            trajectory
            if isinstance(trajectory, Trajectory)
            else trajectory.to_trajectory(trajectory.sample_period)[0]
        )
        record = ExecutionRecord()
        self._cancelling, self._stopping = False, None
        self._record = record
        duration = float(trajectory.t[-1])
        try:
            record.sent = time.monotonic()
            record.start = record.sent + START_DELAY
            stamp = self._node.get_clock().now().nanoseconds + round(START_DELAY * 1e9)
            goal.trajectory.header.stamp = _time(stamp)
            self._playing = smooth, limits.joint_acceleration, stamp, record.start
            handle = self._result(self._client.send_goal_async(goal), 5.0)
            record.accepted = time.monotonic()
            if not handle.accepted:
                raise ExecutionError("the controller refused the trajectory")
            self._goal = handle
            if self._cancelling:  # stop() came while it was being accepted
                self._request_stop()
            future = handle.get_result_async()
            end = record.start + duration + GOAL_TIME + margin
            start = trajectory.q[0]
            while not future.done():
                if not self.alive or not self.fresh:
                    self._request_stop()
                    raise ExecutionError(
                        f"the driver stopped during the motion: {self._log_tail()}"
                    )
                if time.monotonic() > end:
                    self.cancel()
                    raise ExecutionError("the motion did not end in time")
                if record.moving is None:
                    with self._lock:
                        now, q = self._states[-1]
                    if np.abs(q - start).max() > math.radians(0.05):
                        record.moving = now
                time.sleep(0.005)
            record.ended = time.monotonic()
            result = future.result().result
            record.error_code = result.error_code
            record.message = result.error_string
            if self._cancelling:
                if not self._stopped():
                    raise ExecutionError(
                        "cancelled, but the arm is not known to stand still"
                    )
                raise ExecutionCancelled("stopped")
            if result.error_code != 0:
                raise ExecutionError(
                    f"the controller aborted the motion ({result.error_code}): "
                    f"{result.error_string}"
                )
            if not self.wait_until_still():
                raise ExecutionError("the motion ended but the arm is still moving")
            off = math.degrees(np.abs(self.joints() - trajectory.q[-1]).max())
            if off > math.degrees(GOAL_TOLERANCE):
                raise ExecutionError(f"the motion ended {off:.2f} deg from its end")
            return record
        finally:
            self._goal = self._record = self._playing = None
            self.last_record = record

    last_record: ExecutionRecord | None = None

    def _result(self, future: Any, timeout: float) -> Any:
        done = threading.Event()
        future.add_done_callback(lambda _: done.set())
        if not done.wait(timeout):
            raise ExecutionError("the controller did not answer")
        return future.result()

    def _goal_message(
        self, trajectory: Trajectory | LegacyTrajectory, tolerance: np.ndarray
    ) -> Any:
        from control_msgs.msg import JointTolerance

        goal = self._action.Goal(trajectory=to_ros_message(trajectory))
        goal.path_tolerance = [
            JointTolerance(name=name, position=float(value))
            for name, value in zip(JOINT_NAMES, tolerance, strict=True)
        ]
        return goal

    def _request_stop(self) -> None:
        with self._stop_lock:
            self._cancelling = True
            handle, playing = self._goal, self._playing
            if handle is None or playing is None or self._stopping is not None:
                return
            trajectory, acceleration, stamp, start = playing
            elapsed = max(0.0, time.monotonic() - start) + STOP_LATENCY
            if elapsed >= trajectory.t[-1]:
                return  # it is ending by itself
            slower = stopping_trajectory(trajectory, elapsed, acceleration)
            goal = self._goal_message(slower, path_tolerance(trajectory))
            goal.trajectory.header.stamp = _time(stamp)
            self._stopping = self._client.send_goal_async(goal)

    def _stopped(self, timeout: float = 5.0) -> bool:
        """Wait for the stop to end, then for the measured joints to stand still."""
        if self._stopping is not None:
            try:
                handle = self._result(self._stopping, 0.5)
                if not handle.accepted:
                    raise ExecutionError("the controller refused to slow down")
                self._result(handle.get_result_async(), timeout)
            except ExecutionError:
                if self._goal is not None:
                    self._goal.cancel_goal_async()  # abrupt, but it stops
        return self.wait_until_still()

    def cancel(self) -> bool:
        """Slow the arm to rest along its path. True only once the measured joints
        show it standing still; an accepted request does not prove that."""
        self._request_stop()
        return self._stopped()


def _time(nanoseconds: int) -> Any:
    from builtin_interfaces.msg import Time

    return Time(sec=nanoseconds // 10**9, nanosec=nanoseconds % 10**9)
