"""The URDF: collision shapes against the CAD meshes, clearances, unchecked pairs."""

import xml.etree.ElementTree as ElementTree
from pathlib import Path

import numpy as np
import pytest
from scipy.spatial.transform import Rotation

from sw.robot.convex_hull import expected, planes, stl_points
from sw.robot.moveit import same_body
from sw.robot.robot_model import (
    CLEARANCE,
    MOUNT_CLEARANCE,
    PLATE_CLEARANCE,
    RobotModel,
)

MODEL = RobotModel.load("fr5_v5")
PEDESTAL = [f"pedestal_{part}" for part in ("frame", "covers", "control_box", "plate")]
CAD_LINKS = [*PEDESTAL, "camera_mount", "camera_body"]
BOX_LINKS = [name for name in CAD_LINKS if name != "pedestal_covers"]


def _links(urdf):
    return {e.get("name"): e for e in ElementTree.fromstring(urdf).findall("link")}


def _vector(text):
    return np.array([float(x) for x in text.split()])


def _boxes(link):
    """(name, size, position, rotation) of each collision box."""
    for item in link.findall("collision"):
        if item.find("geometry/box") is None:
            continue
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


@pytest.mark.parametrize("name", BOX_LINKS)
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


def test_the_camera_frame_is_at_the_front_of_the_gopro():
    joints = {
        j.get("name"): j for j in ElementTree.fromstring(MODEL.urdf).findall("joint")
    }

    def pose(name):
        origin = joints[name].find("origin")
        turn = Rotation.from_euler("xyz", _vector(origin.get("rpy"))).as_matrix()
        return turn, _vector(origin.get("xyz"))

    mount_turn, mount_at = pose("camera_mount_fixed")  # both from the flange
    _, camera_at = pose("camera_fixed")
    in_mount = (camera_at - mount_at) @ mount_turn
    ((_, size, center, _),) = _boxes(_links(MODEL.urdf)["camera_body"])
    front = center + [size[0] / 2, 0, 0]
    # Tool 1 (398.8 mm out) is the one set on the controller and used for the poses
    # in motions/*/validated.json; the GoPro's front is at 429.75 mm. Change all of
    # them together, then this becomes 0.
    behind = 0.03094
    assert np.abs(in_mount - front + [behind, 0, 0]).max() < 0.001  # 40 mm down


def test_the_checked_boxes_are_larger_by_the_clearance():
    true, checked = _links(MODEL.urdf), _links(MODEL.checked_urdf)
    assert list(true) == list(checked)
    wanted = {"camera_mount": MOUNT_CLEARANCE, "camera_body": MOUNT_CLEARANCE}
    for name in ("pedestal_frame", "pedestal_control_box", "floor", *CAD_LINKS[-2:]):
        grow = 2 * wanted.get(name, CLEARANCE)
        pairs = list(zip(_boxes(true[name]), _boxes(checked[name]), strict=True))
        assert pairs
        for (_, size, position, _), (_, larger, same, _) in pairs:
            assert larger == pytest.approx(size + grow)
            assert same == pytest.approx(position)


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


def _hull(urdf):
    """Corners of the covers' collision mesh, from its OBJ file."""
    (mesh,) = _links(urdf)["pedestal_covers"].findall("collision/geometry/mesh")
    text = Path(mesh.get("filename").removeprefix("file://")).read_text()
    return np.array(
        [line.split()[1:] for line in text.splitlines() if line[:2] == "v "], float
    )


def test_the_hull_files_are_made_from_the_current_cad():
    for path, text in expected().items():
        assert path.read_text(encoding="utf-8") == text, (
            f"run convex_hull.py: {path.name}"
        )


def test_the_covers_hull_is_the_cad_and_the_checked_one_larger_by_the_clearance():
    cad = stl_points(
        Path(
            _links(MODEL.urdf)["pedestal_covers"]
            .find("visual/geometry/mesh")
            .get("filename")
            .removeprefix("file://")
        )
    )
    true, checked = planes(_hull(MODEL.urdf)), planes(_hull(MODEL.checked_urdf))
    # Every CAD corner inside, and every hull corner a CAD corner (to the micrometre).
    assert (cad @ true[:, :3].T + true[:, 3]).max() < 2e-6
    assert (
        np.abs(_hull(MODEL.urdf)[:, None] - cad[None]).max(axis=2).min(axis=1).max()
        < 1e-6
    )
    # Everything within the clearance of the hull is inside the checked hull
    # (directions sampled), it is not much larger, and each CAD face moved out exactly.
    directions = np.random.default_rng(2).normal(size=(20_000, 3))
    directions = np.concatenate([directions, true[:, :3]])
    directions /= np.linalg.norm(directions, axis=1)[:, None]
    reach = (_hull(MODEL.urdf) @ directions.T).max(axis=0)
    beyond = (_hull(MODEL.checked_urdf) @ directions.T).max(axis=0) - reach
    assert beyond.min() > CLEARANCE - 1e-5
    assert beyond.max() < CLEARANCE * np.sqrt(3)
    assert beyond[-len(true) :] == pytest.approx(CLEARANCE, abs=1e-5)
    assert len(checked) >= len(true)


@pytest.mark.parametrize("which", ["urdf", "checked_urdf"])
def test_drake_loads_the_covers_as_a_convex_mesh(which):
    pydrake = pytest.importorskip("pydrake")
    from pydrake.geometry import Convex, Mesh
    from pydrake.multibody.parsing import Parser
    from pydrake.multibody.plant import AddMultibodyPlantSceneGraph
    from pydrake.systems.framework import DiagramBuilder

    assert pydrake
    covers = ElementTree.tostring(_links(getattr(MODEL, which))["pedestal_covers"])
    covers = (
        covers.decode().split("<visual>")[0] + covers.decode().split("</visual>")[1]
    )
    plant, scene = AddMultibodyPlantSceneGraph(DiagramBuilder(), 0.0)
    Parser(plant).AddModelsFromString(f'<robot name="covers">{covers}</robot>', "urdf")
    plant.Finalize()
    inspector = scene.model_inspector()
    (shape,) = [inspector.GetShape(g) for g in inspector.GetAllGeometryIds()]
    assert isinstance(shape, (Convex, Mesh))
    center, size = shape.GetConvexHull().CalcBoundingBox()
    corners = _hull(getattr(MODEL, which))
    low, high = corners.min(axis=0), corners.max(axis=0)
    assert center == pytest.approx((low + high) / 2, abs=1e-6)
    assert size == pytest.approx(high - low, abs=1e-6)


def test_every_moving_part_is_checked_against_the_pedestal():
    skipped = {frozenset(pair) for pair in same_body(MODEL.checked_urdf)}
    assert frozenset(("base_link", "pedestal_plate")) in skipped
    assert frozenset(("link6", "camera_mount")) in skipped
    moving = [f"link{i}" for i in range(1, 7)] + ["camera_mount", "camera_body"]
    for part in (*PEDESTAL, "floor"):
        assert not [m for m in moving if frozenset((m, part)) in skipped]
    for i in range(1, 6):
        assert frozenset((f"link{i}", "camera_mount")) not in skipped
        assert frozenset((f"link{i}", "camera_body")) not in skipped
