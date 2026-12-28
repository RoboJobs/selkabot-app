"""Show the arm, the pedestal and a motion in RViz. Contacts no robot.

It shows the URDF that the planners load: the CAD meshes, and over them the boxes of
the collision check in their true size (the check adds the clearances).
"""

from __future__ import annotations

import os
import subprocess
import tempfile
import time
from pathlib import Path

import numpy as np
import yaml

from sw.robot.legacy_trajectory import LegacyTrajectory
from sw.robot.moveit import die_with_parent
from sw.robot.robot_model import BASE, JOINT_NAMES, RobotModel

ROS_DOMAIN = 64  # its own, so that nothing listens to these joint states


def rviz_config() -> dict:
    def robot(name: str, visual: bool, alpha: float) -> dict:
        return {
            "Class": "rviz_default_plugins/RobotModel",
            "Name": name,
            "Enabled": True,
            "Alpha": alpha,
            "Description Source": "Topic",
            "Description Topic": {
                "Value": "/robot_description",
                "Durability Policy": "Transient Local",
                "Reliability Policy": "Reliable",
                "History Policy": "Keep Last",
                "Depth": 1,
            },
            "Visual Enabled": visual,
            "Collision Enabled": not visual,
        }

    return {
        "Panels": [{"Class": "rviz_common/Displays", "Name": "Displays"}],
        "Visualization Manager": {
            "Class": "",
            "Global Options": {
                "Fixed Frame": BASE,
                "Frame Rate": 30,
                "Background Color": "48; 52; 60",
            },
            "Displays": [
                robot("Robot and pedestal (CAD)", True, 1.0),
                robot("Collision shapes, without clearance", False, 0.35),
                {
                    "Class": "rviz_default_plugins/Grid",
                    "Name": "Floor",
                    "Enabled": True,
                    "Cell Size": 0.25,
                    "Plane Cell Count": 12,
                    "Reference Frame": "floor",
                },
                {
                    "Class": "rviz_default_plugins/Axes",
                    "Name": "Robot base frame",
                    "Enabled": True,
                    "Length": 0.3,
                    "Radius": 0.008,
                    "Reference Frame": BASE,
                },
            ],
            "Tools": [{"Class": "rviz_default_plugins/MoveCamera"}],
            "Views": {
                "Current": {
                    "Class": "rviz_default_plugins/Orbit",
                    "Name": "Current View",
                    "Distance": 3.6,
                    "Focal Point": {"X": 0, "Y": 0, "Z": -0.35},
                    "Pitch": 0.3,
                    "Yaw": 0.75,
                    "Target Frame": BASE,
                }
            },
        },
        "Window Geometry": {"Width": 1400, "Height": 1000},
    }


def show(model: RobotModel, motion: LegacyTrajectory | None) -> None:
    """Open RViz and repeat ``motion`` until the window is closed."""
    try:
        import rclpy
        from ament_index_python.packages import get_package_prefix
        from sensor_msgs.msg import JointState
    except ImportError as exc:
        raise RuntimeError(
            "RViz needs a shell with ROS 2 sourced (see docs/runbooks/ros-motion.md)"
        ) from exc

    package = "robot_state_publisher"
    publisher_binary = f"{get_package_prefix(package)}/lib/{package}/{package}"
    environment = os.environ | {
        "ROS_DOMAIN_ID": str(ROS_DOMAIN),
        "ROS_AUTOMATIC_DISCOVERY_RANGE": "LOCALHOST",
    }
    os.environ["ROS_AUTOMATIC_DISCOVERY_RANGE"] = "LOCALHOST"
    started: list[subprocess.Popen] = []
    context = rclpy.Context()
    with tempfile.TemporaryDirectory(prefix="photobot_view_") as name:
        folder = Path(name)
        parameters = folder / "parameters.yaml"
        parameters.write_text(
            yaml.safe_dump(
                {"/**": {"ros__parameters": {"robot_description": model.urdf}}}
            )
        )
        config = folder / "view.rviz"
        config.write_text(yaml.safe_dump(rviz_config()))
        try:
            rclpy.init(context=context, domain_id=ROS_DOMAIN)
            node = rclpy.create_node("photobot_view", context=context)
            publisher = node.create_publisher(JointState, "joint_states", 10)
            for command in (
                [publisher_binary, "--ros-args", "--params-file", str(parameters)],
                ["rviz2", "-d", str(config)],
            ):
                started.append(
                    subprocess.Popen(
                        command, env=environment, preexec_fn=die_with_parent
                    )
                )
            rviz = started[-1]
            q = np.zeros((1, 6)) if motion is None else motion.q
            times = np.zeros(1) if motion is None else motion.t
            pause = 1.0
            begin = time.monotonic()
            while rviz.poll() is None:
                # Forward, wait, start again.
                now = (time.monotonic() - begin) % (times[-1] + 2 * pause) - pause
                row = q[np.clip(np.searchsorted(times, now), 0, len(q) - 1)]
                message = JointState(name=list(JOINT_NAMES), position=row.tolist())
                message.header.stamp = node.get_clock().now().to_msg()
                publisher.publish(message)
                time.sleep(1 / 30)
        finally:
            for process in started:
                process.terminate()
            for process in started:
                try:
                    process.wait(5)
                except subprocess.TimeoutExpired:
                    process.kill()
            rclpy.try_shutdown(context=context)
