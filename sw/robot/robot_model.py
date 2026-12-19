"""The calibrated arm: one description shared by every planner and checker.

A YAML file in ``models/`` gives the dimensions, the controller's DH
compensation and the tool frames. From it come the numpy kinematics used by the
evaluator and the URDF loaded by Drake and MoveIt, so they cannot drift apart.
SI units; the camera frame has z = optical axis, x = image right, y = image down.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import yaml
from scipy.optimize import least_squares
from scipy.spatial.transform import Rotation

from sw.robot.planner_contract import PlanningError

MODELS_DIR = Path(__file__).parent / "models"
JOINT_NAMES = tuple(f"j{i}" for i in range(1, 7))
LINK_NAMES = tuple(f"link{i}" for i in range(1, 7))
BASE, FLANGE, CAMERA = "base_link", "flange", "camera"
CAMERA_TOOL = 1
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

    @classmethod
    def load(cls, name: str, tool_id: int = CAMERA_TOOL) -> "RobotModel":
        """``name`` is a file in models/ ("fr5_v5") or a path to a YAML file."""
        path = (
            Path(name) if str(name).endswith(".yaml") else MODELS_DIR / f"{name}.yaml"
        )
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        d = {
            key: (value + raw["compensation_mm"][key]) / 1000
            for key, value in raw["nominal_mm"].items()
        }
        if tool_id not in raw["tools"]:
            raise ValueError(f"{path}: no tool {tool_id}")
        tool = np.array(raw["tools"][tool_id], dtype=float)
        limits = np.radians(np.array(raw["joint_limits_deg"], dtype=float))
        origins = np.array(
            [
                [0, 0, 0],
                [0, 0, d["d1"]],
                [d["a2"], 0, 0],
                [d["a3"], 0, 0],
                [0, 0, d["d4"]],
                [0, 0, d["d5"]],
            ]
        )
        arrays = [origins, tool[:3] / 1000, np.radians(tool[3:])]
        arrays += [limits[:, 0].copy(), limits[:, 1].copy()]
        for array in arrays:
            array.setflags(write=False)
        return cls(raw["name"], arrays[0], d["d6"], *arrays[1:])

    @property
    def model_hash(self) -> str:
        """Identifies the geometry: a plan made with another model is not valid."""
        return hashlib.sha256(self.urdf().encode()).hexdigest()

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

    def urdf(self) -> str:
        """Kinematic URDF (no shapes; ``collision_model`` adds them)."""
        return render_urdf(self, {})


def render_urdf(model: RobotModel, collisions: dict[str, str], extra: str = "") -> str:
    """URDF of the arm. ``collisions``: link name -> <collision> elements."""

    def vec(values: np.ndarray) -> str:
        return " ".join(repr(float(x)) for x in values)

    def fixed(name: str, parent: str, xyz: np.ndarray, rpy: np.ndarray) -> str:
        return (
            f'<link name="{name}">{collisions.get(name, "")}</link>'
            f'<joint name="{name}_fixed" type="fixed"><parent link="{parent}"/>'
            f'<child link="{name}"/><origin xyz="{vec(xyz)}" rpy="{vec(rpy)}"/></joint>'
        )

    # Placeholder inertia: the model is used for kinematics and collisions only.
    inertial = (
        '<inertial><mass value="1"/><inertia ixx="0.01" iyy="0.01" izz="0.01" '
        'ixy="0" ixz="0" iyz="0"/></inertial>'
    )
    out = [
        f'<robot name="{model.name}"><link name="{BASE}">'
        f"{collisions.get(BASE, '')}</link>"
    ]
    parent = BASE
    for i, (joint, link) in enumerate(zip(JOINT_NAMES, LINK_NAMES, strict=True)):
        out.append(
            f'<link name="{link}">{inertial}{collisions.get(link, "")}</link>'
            f'<joint name="{joint}" type="revolute"><parent link="{parent}"/>'
            f'<child link="{link}"/><origin xyz="{vec(model.origins[i])}" '
            f'rpy="{float(_TILTS[i])!r} 0 0"/><axis xyz="0 0 1"/>'
            f'<limit lower="{float(model.lower[i])!r}" '
            f'upper="{float(model.upper[i])!r}" effort="100" velocity="10"/></joint>'
        )
        parent = link
    out.append(fixed(FLANGE, parent, np.array([0, 0, model.flange_z]), np.zeros(3)))
    out.append(fixed(CAMERA, FLANGE, model.tool_xyz, model.tool_rpy))
    return "".join(out) + extra + "</robot>"
