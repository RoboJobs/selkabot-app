"""Show the arm, the pedestal and a motion in RViz. Contacts no robot.

The pedestal is drawn twice: the CAD parts, and the simpler shapes that the
collision check uses, taken from the same scene file. ``view_urdf`` is an ordinary
URDF and can be used by any other tool.
"""

from __future__ import annotations

import os
import struct
import subprocess
import tempfile
import time
from pathlib import Path

import numpy as np
import yaml
from scipy.spatial.transform import Rotation

from sw.robot.collision_model import collision_urdf, load_studio
from sw.robot.legacy_trajectory import LegacyTrajectory
from sw.robot.moveit import die_with_parent, grown_hull
from sw.robot.planner_contract import CollisionObject
from sw.robot.robot_model import BASE, JOINT_NAMES, MODELS_DIR, RobotModel

ROS_DOMAIN = 64  # its own, so that nothing listens to these joint states
CAD_PARTS = {  # file -> colour
    "pedestal_frame": "0.75 0.77 0.80 1",
    "pedestal_covers": "0.95 0.95 0.95 1",
    "pedestal_control_box": "0.25 0.27 0.30 1",
}
PLATE_COLOUR = "0.45 0.47 0.50 1"
TOOL_COLOUR = "1.0 0.55 0.1 0.6"  # a placeholder until the mount is measured
ARM_COLOUR = "0.85 0.86 0.90 1"


def view_urdf(model: RobotModel, folder: Path) -> str:
    """The arm with its surroundings. Meshes that have to be made go to ``folder``."""
    objects = load_studio(model).scene.objects
    tool: dict[str, str] = {}
    for item in objects:
        if item.link is not None:
            shape = _geometry(item, folder)
            tool[item.link] = (
                tool.get(item.link, "")
                + _visual(item.object_id, shape, TOOL_COLOUR)
                + f"<collision>{shape}</collision>"
            )
    urdf = collision_urdf(model)
    # The arm's own look is its collision meshes.
    urdf = urdf.replace("</collision>", "</collision>\n")
    lines = []
    for line in urdf.splitlines():
        start = line.find("<collision>")
        if start >= 0:
            shape = line[start + len("<collision>") : -len("</collision>")]
            line += _visual("", shape, ARM_COLOUR)
        lines.append(line)
    urdf = "".join(lines)
    for link, shapes in tool.items():
        opening = f'<link name="{link}">'
        if opening not in urdf:
            raise ValueError(f"no link {link!r} for the tool")
        urdf = urdf.replace(opening, opening + shapes)

    parts = [
        _visual(
            name,
            f'<geometry><mesh filename="file://{MODELS_DIR / name}.stl" '
            'scale="0.001 0.001 0.001"/></geometry>',
            colour,
        )
        for name, colour in CAD_PARTS.items()
    ]
    for item in objects:
        if item.link is None and item.object_id != "floor":
            shape = _geometry(item, folder)
            parts.append(f'<collision name="{item.object_id}">{shape}</collision>')
            if item.object_id == "plate":  # not in the CAD file
                parts.append(_visual("plate", shape, PLATE_COLOUR))
    pedestal = (
        f'<link name="pedestal">{"".join(parts)}</link>'
        f'<joint name="pedestal_fixed" type="fixed"><parent link="{BASE}"/>'
        '<child link="pedestal"/></joint>'
    )
    return urdf.replace("</robot>", pedestal + "</robot>")


def floor_height(model: RobotModel) -> float:
    floor = next(o for o in load_studio(model).scene.objects if o.object_id == "floor")
    return float(floor.pose[2, 3] + floor.dimensions[2] / 2)


def _visual(name: str, shape: str, colour: str) -> str:
    label = f' name="{name}"' if name else ""
    tint = colour.replace(" ", "_").replace(".", "_")
    return (
        f'<visual{label}>{shape}<material name="c{tint}"><color rgba="{colour}"/>'
        "</material></visual>"
    )


def _geometry(item: CollisionObject, folder: Path) -> str:
    size = item.dimensions
    if item.shape == "box":
        shape = f'<box size="{" ".join(str(float(x)) for x in size)}"/>'
    elif item.shape == "sphere":
        shape = f'<sphere radius="{float(size[0])}"/>'
    elif item.shape == "convex":
        path = folder / f"{item.object_id}_checked.stl"
        write_stl(path, *grown_hull(size, 0.0))
        shape = f'<mesh filename="file://{path}"/>'
    else:
        raise ValueError(f"{item.object_id}: cannot draw a {item.shape}")
    xyz = " ".join(str(float(x)) for x in item.pose[:3, 3])
    turn = Rotation.from_matrix(item.pose[:3, :3]).as_euler("xyz")
    rpy = " ".join(str(float(x)) for x in turn)
    return f'<origin xyz="{xyz}" rpy="{rpy}"/><geometry>{shape}</geometry>'


def write_stl(path: Path, points: np.ndarray, triangles: np.ndarray) -> None:
    corners = points[triangles]
    normals = np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0])
    normals /= np.linalg.norm(normals, axis=1, keepdims=True)
    with path.open("wb") as file:
        file.write(b"photobot".ljust(80) + struct.pack("<I", len(triangles)))
        for normal, triangle in zip(normals, corners, strict=True):
            file.write(struct.pack("<12fH", *normal, *triangle.ravel(), 0))


def read_stl(path: Path) -> np.ndarray:
    """Triangles (N, 3, 3) of a binary STL file."""
    raw = path.read_bytes()
    count = struct.unpack("<I", raw[80:84])[0]
    kind = np.dtype([("normal", "<3f4"), ("corners", "<9f4"), ("flags", "<u2")])
    table = np.frombuffer(raw, kind, count, 84)
    return table["corners"].reshape(-1, 3, 3).astype(float)


def rviz_config(floor: float) -> dict:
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
                robot("Robot and CAD pedestal", True, 1.0),
                robot("Shapes used by the collision check", False, 0.35),
                {
                    "Class": "rviz_default_plugins/Grid",
                    "Name": "Floor",
                    "Enabled": True,
                    "Cell Size": 0.25,
                    "Plane Cell Count": 12,
                    "Offset": {"X": 0, "Y": 0, "Z": floor},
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
        urdf = view_urdf(model, folder)
        parameters = folder / "parameters.yaml"
        parameters.write_text(
            yaml.safe_dump({"/**": {"ros__parameters": {"robot_description": urdf}}})
        )
        config = folder / "view.rviz"
        config.write_text(yaml.safe_dump(rviz_config(floor_height(model))))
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
