"""Collision shapes of the arm, the camera mount and the studio.

The arm uses the vendor's V6 link meshes on the calibrated joint frames (the link
frames are the same). The V5 wrist is longer (d4), so its link 4 mesh is placed
twice, once moved by the difference, which covers the whole longer body.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import yaml
from scipy.spatial.transform import Rotation

from sw.robot.planner_contract import CollisionObject, SceneSnapshot
from sw.robot.robot_model import (
    BASE,
    FLANGE,
    LINK_NAMES,
    MODELS_DIR,
    RobotModel,
    render_urdf,
)

MESH_PACKAGE = "fairino_description"
MESH_DIR = "meshes/fairino5_v6"
MESHES = dict(
    zip(
        (BASE, *LINK_NAMES),
        ("base_link", "shoulder_link", "upperarm_link", "forearm_link")
        + ("wrist1_link", "wrist2_link", "wrist3_link"),
        strict=True,
    )
)
MESH_D4 = 0.102  # m, the arm the meshes were drawn for


@dataclass(frozen=True)
class Studio:
    """The calibrated surroundings of one robot."""

    scene: SceneSnapshot
    min_clearance: float
    measured: bool


def load_studio(model: RobotModel, name: str = "studio_scene") -> Studio:
    path = Path(name) if str(name).endswith(".yaml") else MODELS_DIR / f"{name}.yaml"
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    grow, general = float(raw["tool_padding"]), float(raw["min_clearance"])
    objects = [_shape(item, None, 0.0) for item in raw["world"]]
    objects += [_shape(item, FLANGE, grow) for item in raw["tool"]]
    digest = hashlib.sha256(json.dumps(raw, sort_keys=True).encode()).hexdigest()
    scene = SceneSnapshot(
        model.model_hash,
        BASE,
        f"{raw['revision']}-{digest[:12]}",
        tuple(objects),
        # The arm stands on the plate, and the column ends right below it. The
        # mount is bolted to the flange.
        (
            ("plate", BASE),
            ("column", BASE),
            ("mount", "link6"),
            ("mount", "camera_body"),
        ),
    )
    return Studio(scene, general, bool(raw["measured"]))


def _shape(item: dict, link: str | None, grow: float) -> CollisionObject:
    pose = np.eye(4)
    if item["shape"] == "sphere":
        pose[:3, 3] = item["xyz"]
        size = [item["radius"] + grow]
    elif item["shape"] == "box":
        pose[:3, 3] = item["xyz"]
        pose[:3, :3] = Rotation.from_euler(
            "xyz", item.get("rpy_deg", [0, 0, 0]), degrees=True
        ).as_matrix()
        size = np.array(item["size"], float) + 2 * grow
    elif item["shape"] == "convex" and link is None:
        size = np.array(item["corners"], float)
    else:
        raise ValueError(f"{item['id']}: unsupported shape {item['shape']!r}")
    return CollisionObject(
        item["id"],
        item["shape"],
        pose,
        np.array(size),
        link=link,
        clearance=item.get("clearance"),
    )


def collision_urdf(model: RobotModel) -> str:
    """The arm's URDF with collision meshes (the tool comes with the scene)."""

    def mesh(link: str, z: float = 0.0) -> str:
        file = f"package://{MESH_PACKAGE}/{MESH_DIR}/{MESHES[link]}.STL"
        return (
            f'<collision><origin xyz="0 0 {z!r}" rpy="0 0 0"/>'
            f'<geometry><mesh filename="{file}"/></geometry></collision>'
        )

    shapes = {link: mesh(link) for link in MESHES}
    longer = float(model.origins[4][2]) - MESH_D4
    if abs(longer) > 1e-3:
        shapes["link4"] += mesh("link4", longer)
    return render_urdf(model, shapes)


def adjacent_pairs() -> list[tuple[str, str]]:
    """Links joined by a joint always touch. No other pair is ignored."""
    chain = (BASE, *LINK_NAMES)
    return list(zip(chain, chain[1:]))
