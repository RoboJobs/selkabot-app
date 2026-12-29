"""The robot: one URDF shared by every planner and checker.

``models/photobot.urdf.xacro`` describes the arm, the pedestal and floor it stands
on, and the camera mount. The arm's dimensions, the controller's DH compensation and
the tool frames come from a YAML file per arm. Drake, MoveIt, ros2_control and RViz
load the URDF, and the numpy kinematics of the evaluator are read from it.
SI units; the camera frame has z = optical axis, x = image right, y = image down.
"""

from __future__ import annotations

import hashlib
import re
import xml.etree.ElementTree as ElementTree
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import xacro
import yaml
from scipy.optimize import least_squares
from scipy.spatial.transform import Rotation

from sw.robot.planner_contract import PlanningError

MODELS_DIR = Path(__file__).parent / "models"
DESCRIPTION = MODELS_DIR / "photobot.urdf.xacro"
JOINT_NAMES = tuple(f"j{i}" for i in range(1, 7))
LINK_NAMES = tuple(f"link{i}" for i in range(1, 7))
BASE, FLANGE, CAMERA = "base_link", "flange", "camera"
CAMERA_TOOL = 1
# What the arm has to keep away from everything it can hit, m.
CLEARANCE = 0.02
# The upper arm passes the plate's edge closely in the low position of most motions.
# 5 mm: a motion aborts when a joint is 1.5 degrees off its path, which is 5 mm here.
PLATE_CLEARANCE = 0.005
MOUNT_CLEARANCE = CLEARANCE  # from hw/camera_mount_assembly.FCStd (photobot repository)
_TILTS = np.pi / 2 * np.array([0, 1, 0, 0, 1, -1])  # about x, each joint frame
_TILT_ROTATIONS = Rotation.from_euler("x", _TILTS[:, None]).as_matrix()


class UnreachablePose(PlanningError):
    """Local IK found no solution near its seed. Not a proof that none exists."""


@dataclass(frozen=True, eq=False)
class RobotModel:
    name: str
    origins: np.ndarray  # (6, 3) joint origins in the previous link, m
    flange_z: float  # m
    tool_xyz: np.ndarray  # m, in the flange
    tool_rpy: np.ndarray  # rad, fixed-axis XYZ
    lower: np.ndarray  # rad
    upper: np.ndarray  # rad
    urdf: str  # true sizes
    checked_urdf: str  # the collision boxes are larger by the clearances above
    model_hash: str  # of the geometry: a plan made with another model is not valid
    surroundings_measured: bool  # pedestal, floor and camera mount: checked on site

    @classmethod
    def load(cls, name: str, tool_id: int = CAMERA_TOOL) -> "RobotModel":
        """``name`` is a file in models/ ("fr5_v5") or a path to a YAML file."""
        path = (
            Path(name) if str(name).endswith(".yaml") else MODELS_DIR / f"{name}.yaml"
        )
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        if tool_id not in raw["tools"]:
            raise ValueError(f"{path}: no tool {tool_id}")
        meshes = f"file://{MODELS_DIR}"
        urdf = _render(path, tool_id, meshes, checked=False)
        checked = _render(path, tool_id, meshes, checked=True)
        # Without the folder, so that it is the same on every computer.
        digest = hashlib.sha256((urdf + checked).replace(meshes, "").encode())
        for mesh in sorted([*MODELS_DIR.glob("*.stl"), *MODELS_DIR.glob("*.obj")]):
            digest.update(mesh.read_bytes())

        joints = {j.get("name"): j for j in ElementTree.fromstring(urdf).iter("joint")}
        origin = {name: joint.find("origin").attrib for name, joint in joints.items()}
        limits = [joints[name].find("limit") for name in JOINT_NAMES]
        tool = origin[f"{CAMERA}_fixed"]
        arrays = [
            np.array([_numbers(origin[name]["xyz"]) for name in JOINT_NAMES]),
            _numbers(tool["xyz"]),
            _numbers(tool["rpy"]),
            np.array([float(limit.get("lower")) for limit in limits]),
            np.array([float(limit.get("upper")) for limit in limits]),
        ]
        for array in arrays:
            array.setflags(write=False)
        return cls(
            raw["name"],
            arrays[0],
            float(_numbers(origin[f"{FLANGE}_fixed"]["xyz"])[2]),
            *arrays[1:],
            urdf,
            checked,
            digest.hexdigest(),
            bool(raw.get("surroundings_measured", False)),
        )

    def fk(self, q: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """Camera positions (N, 3) and rotations (N, 3, 3) for joints (N, 6)."""
        q = np.atleast_2d(np.asarray(q, dtype=float))
        p, r = np.zeros((len(q), 3)), np.broadcast_to(np.eye(3), (len(q), 3, 3))
        for i in range(6):
            p = p + r @ self.origins[i]
            c, s = np.cos(q[:, i]), np.sin(q[:, i])
            turn = np.zeros((len(q), 3, 3))
            turn[:, 0, 0], turn[:, 0, 1], turn[:, 1, 0], turn[:, 1, 1] = c, -s, s, c
            turn[:, 2, 2] = 1
            r = r @ _TILT_ROTATIONS[i] @ turn
        p = p + r @ (self.tool_xyz + [0, 0, self.flange_z])
        return p, r @ Rotation.from_euler("xyz", self.tool_rpy.copy()).as_matrix()

    def ik(
        self,
        position: np.ndarray,
        rotation: np.ndarray,
        seed: np.ndarray,
        position_tolerance: float = 1e-5,
        rotation_tolerance: float = 1e-4,
    ) -> np.ndarray:
        """The joints nearest the seed's branch that reach the pose, within limits."""
        weight = position_tolerance / rotation_tolerance  # m per rad

        def residual(q: np.ndarray) -> np.ndarray:
            p, r = self.fk(q)
            turn = Rotation.from_matrix(rotation.T @ r[0]).as_rotvec()
            return np.r_[p[0] - position, weight * turn]

        start = np.clip(seed, self.lower + 1e-6, self.upper - 1e-6)
        solution = least_squares(
            residual,
            start,
            bounds=(self.lower, self.upper),
            xtol=1e-14,
            ftol=1e-14,
            gtol=1e-14,
        )
        off = float(np.linalg.norm(solution.fun[:3]))
        turn = float(np.linalg.norm(solution.fun[3:])) / weight
        if off > position_tolerance or turn > rotation_tolerance:
            raise UnreachablePose(
                f"no joints found near the seed (best is {1000 * off:.1f} mm and "
                f"{np.degrees(turn):.2f} deg away)"
            )
        return solution.x


def _render(arm: Path, tool_id: int, meshes: str, checked: bool) -> str:
    values = {"arm": str(arm.resolve()), "tool": str(tool_id), "meshes": meshes}
    if checked:
        values |= {
            "clearance": repr(CLEARANCE),
            "plate_clearance": repr(PLATE_CLEARANCE),
            "mount_clearance": repr(MOUNT_CLEARANCE),
        }
    urdf = xacro.process_file(str(DESCRIPTION), mappings=values).toxml()
    for name in re.findall(r'filename="file://([^"]+)"', urdf):
        if not Path(name).is_file():
            # A clearance with no hull written for it, or a mesh not exported.
            raise FileNotFoundError(
                f"{DESCRIPTION.name} needs {name}: see convex_hull.py"
            )
    return urdf


def _numbers(text: str) -> np.ndarray:
    return np.array([float(x) for x in text.split()])
