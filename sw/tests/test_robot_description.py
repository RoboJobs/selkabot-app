"""The URDF: boxes against the CAD meshes, clearances, and unchecked pairs."""

import xml.etree.ElementTree as ElementTree
from pathlib import Path

import numpy as np
import pytest
from scipy.spatial.transform import Rotation

from sw.robot.moveit import same_body
from sw.robot.robot_model import (
    CLEARANCE,
    MOUNT_CLEARANCE,
    PLATE_CLEARANCE,
    RobotModel,
)

MODEL = RobotModel.load("fr5_v5")
CAD_LINKS = [f"pedestal_{part}" for part in ("frame", "covers", "control_box", "plate")]


def _links(urdf):
    return {e.get("name"): e for e in ElementTree.fromstring(urdf).findall("link")}


def _vector(text):
    return np.array([float(x) for x in text.split()])


def _boxes(link):
    """(name, size, position, rotation) of each collision box."""
    for item in link.findall("collision"):
        origin = item.find("origin")
        turn = Rotation.from_euler("xyz", _vector(origin.get("rpy"))).as_matrix()
        size = _vector(item.find("geometry/box").get("size"))
        yield item.get("name"), size, _vector(origin.get("xyz")), turn


def _cad_triangles(link):
    """(N, 3, 3) in metres, from the link's binary STL."""
    mesh = link.find("visual/geometry/mesh")
    raw = Path(mesh.get("filename").removeprefix("file://")).read_bytes()
    kind = np.dtype([("normal", "<3f4"), ("corners", "<9f4"), ("flags", "<u2")])
    table = np.frombuffer(raw, kind, offset=84)
    return table["corners"].reshape(-1, 3, 3) * _vector(mesh.get("scale"))


def _surface(triangles):
    """Points all over the triangles, not only their corners."""
    steps = np.linspace(0, 1, 60)
    a, b = np.meshgrid(steps, steps)
    a, b = a[a + b <= 1], b[a + b <= 1]
    weights = np.stack([a, b, 1 - a - b], axis=1)
    return np.einsum("wc,tcx->twx", weights, triangles).reshape(-1, 3)


@pytest.mark.parametrize("name", CAD_LINKS)
def test_the_boxes_contain_the_cad_and_are_not_much_larger(name):
    link = _links(MODEL.urdf)[name]
    points = _surface(_cad_triangles(link))
    outside, corners = np.full(len(points), np.inf), []
    for _, size, position, turn in _boxes(link):
        local = np.abs((points - position) @ turn) - size / 2
        outside = np.minimum(outside, local.max(axis=1))
        signs = np.array(np.meshgrid(*[[-1, 1]] * 3)).reshape(3, -1).T
        corners.append(position + (signs * size / 2) @ turn.T)
    assert outside.max() < 0.001
    corners = np.concatenate(corners)
    low = np.abs(corners.min(axis=0) - points.min(axis=0))
    high = np.abs(corners.max(axis=0) - points.max(axis=0))
    if name == "pedestal_frame":
        low = low[:2]  # its legs reach further down, to include the wheels
    assert max(low.max(), high.max()) < 0.008


def test_the_robot_stands_on_the_plate():
    joints = {
        j.get("name"): _vector(j.find("origin").get("xyz"))
        for j in ElementTree.fromstring(MODEL.urdf).findall("joint")
    }
    frame = joints["pedestal_frame_fixed"][2]
    ((_, size, position, _),) = _boxes(_links(MODEL.urdf)["pedestal_plate"])
    assert size == pytest.approx([0.18, 0.17, 0.01])
    assert frame + position[2] + size[2] / 2 == pytest.approx(0)
    assert frame + joints["floor_fixed"][2] == pytest.approx(-1.18)


def test_the_checked_boxes_are_larger_by_the_clearance():
    true, checked = _links(MODEL.urdf), _links(MODEL.checked_urdf)
    assert list(true) == list(checked)
    wanted = {"camera_mount": MOUNT_CLEARANCE}
    for name in (*CAD_LINKS[:3], "floor", "camera_mount"):
        grow = 2 * wanted.get(name, CLEARANCE)
        pairs = list(zip(_boxes(true[name]), _boxes(checked[name]), strict=True))
        assert pairs
        for (_, size, position, _), (_, larger, same, _) in pairs:
            assert larger == pytest.approx(size + grow)
            assert same == pytest.approx(position)
    radius = [
        float(u["camera_body"].find("collision/geometry/sphere").get("radius"))
        for u in (true, checked)
    ]
    assert radius[1] - radius[0] == pytest.approx(MOUNT_CLEARANCE)


def test_the_checked_plate_is_everything_within_its_clearance():
    ((_, size, center, _),) = _boxes(_links(MODEL.urdf)["pedestal_plate"])
    half = size / 2 + 2 * PLATE_CLEARANCE
    points = center + np.random.default_rng(1).uniform(-half, half, (200_000, 3))
    beyond = np.maximum(np.abs(points - center) - size / 2, 0)
    near = np.linalg.norm(beyond, axis=1) <= PLATE_CLEARANCE

    covered = np.zeros(len(points), bool)
    for item in _links(MODEL.checked_urdf)["pedestal_plate"].findall("collision"):
        origin, (shape,) = item.find("origin"), item.find("geometry")
        turn = Rotation.from_euler("xyz", _vector(origin.get("rpy", "0 0 0")))
        local = (points - _vector(origin.get("xyz"))) @ turn.as_matrix()
        if shape.tag == "box":
            inside = (np.abs(local) <= _vector(shape.get("size")) / 2).all(axis=1)
        else:
            axes = 2 if shape.tag == "cylinder" else 3
            away = np.linalg.norm(local[:, :axes], axis=1)
            inside = away <= float(shape.get("radius"))
            if axes == 2:
                inside &= np.abs(local[:, 2]) <= float(shape.get("length")) / 2
        covered |= inside
    assert 0.2 < near.mean() < 0.9
    assert (covered == near).all()


def test_every_moving_part_is_checked_against_the_pedestal():
    skipped = {frozenset(pair) for pair in same_body(MODEL.checked_urdf)}
    assert frozenset(("base_link", "pedestal_plate")) in skipped
    assert frozenset(("link6", "camera_mount")) in skipped
    moving = [f"link{i}" for i in range(1, 7)] + ["camera_mount", "camera_body"]
    for part in (*CAD_LINKS, "floor"):
        assert not [m for m in moving if frozenset((m, part)) in skipped]
    for i in range(1, 6):
        assert frozenset((f"link{i}", "camera_mount")) not in skipped
