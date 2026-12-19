"""The picture of the studio matches what the collision check uses."""

import xml.etree.ElementTree as ElementTree
from pathlib import Path

import numpy as np
import pytest
from scipy.spatial import ConvexHull

from sw.robot.collision_model import load_studio
from sw.robot.robot_model import MODELS_DIR, RobotModel
from sw.robot.robot_view import CAD_PARTS, read_stl, view_urdf

MODEL = RobotModel.load("fr5_v5")
OBJECTS = [o for o in load_studio(MODEL).scene.objects if o.link is None]


def _outside(points: np.ndarray) -> np.ndarray:
    """How far (m) each point is outside the nearest collision shape."""
    distances = []
    for item in OBJECTS:
        local = (points - item.pose[:3, 3]) @ item.pose[:3, :3]
        if item.shape == "box":
            distances.append(np.max(np.abs(local) - item.dimensions / 2, axis=1))
        else:
            faces = ConvexHull(item.dimensions).equations
            distances.append(np.max(local @ faces[:, :3].T + faces[:, 3], axis=1))
    return np.min(distances, axis=0)


@pytest.mark.parametrize("name", CAD_PARTS)
def test_every_cad_part_is_inside_the_checked_shapes(name):
    corners = read_stl(MODELS_DIR / f"{name}.stl").reshape(-1, 3) / 1000
    # The legs are up to 5 mm off centre in the CAD file.
    assert _outside(corners).max() < 0.006


def test_urdf_holds_the_cad_and_the_checked_shapes(tmp_path):
    root = ElementTree.fromstring(view_urdf(MODEL, tmp_path))
    links = {link.get("name"): link for link in root.iter("link")}
    joints = {joint.find("child").get("link") for joint in root.iter("joint")}
    assert joints == set(links) - {"base_link"}  # one tree
    pedestal = links["pedestal"]
    assert {c.get("name") for c in pedestal.iter("collision")} == {
        o.object_id for o in OBJECTS if o.object_id != "floor"
    }
    assert {v.get("name") for v in pedestal.iter("visual")} == {*CAD_PARTS, "plate"}
    for mesh in pedestal.iter("mesh"):
        assert Path(mesh.get("filename").removeprefix("file://")).is_file()
    assert "mount" in {v.get("name") for v in root.iter("visual")}
