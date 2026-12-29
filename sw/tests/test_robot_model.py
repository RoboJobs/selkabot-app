import json
from pathlib import Path

import numpy as np
import pytest
from scipy.spatial.transform import Rotation

from sw.robot.pose import sdk_euler_to_rotation
from sw.robot.robot_model import RobotModel, UnreachablePose

MOTIONS = Path(__file__).parents[1] / "robot" / "motions"
SIM_FK = Path(__file__).parent / "data" / "sim_fk.json"


def _errors(model, joints_deg, poses):
    """Largest position (mm) and rotation (deg) error against controller poses."""
    positions, rotations = model.fk(np.radians(joints_deg))
    poses = np.array(poses)
    wanted = np.array([sdk_euler_to_rotation(*p[3:]) for p in poses])
    turn = Rotation.from_matrix(np.swapaxes(rotations, 1, 2) @ wanted).magnitude()
    off = np.linalg.norm(1000 * positions - poses[:, :3], axis=1)
    return off.max(), np.degrees(turn).max()


@pytest.mark.parametrize(
    "path", sorted(MOTIONS.glob("*/validated.json")), ids=lambda p: p.parent.name
)
def test_v5_model_reproduces_the_controllers_poses(path):
    data = json.loads(path.read_text())
    model = RobotModel.load("fr5_v5", data["tool_id"])
    off, turn = _errors(model, data["samples"]["joints"], data["samples"]["pose"])
    assert off < 0.1 and turn < 0.01


def test_v6_model_reproduces_the_simulator():
    samples = json.loads(SIM_FK.read_text())["samples"]
    joints, poses = [s["joints"] for s in samples], [s["pose"] for s in samples]
    off, turn = _errors(RobotModel.load("fr5_v6_sim", 0), joints, poses)
    assert off < 0.1 and turn < 0.01
    # The two arms must never be mixed up.
    assert _errors(RobotModel.load("fr5_v5", 0), joints, poses)[0] > 20


def test_models_have_different_hashes():
    v5, v6 = RobotModel.load("fr5_v5"), RobotModel.load("fr5_v6_sim")
    assert v5.model_hash == RobotModel.load("fr5_v5").model_hash
    assert (
        len({v5.model_hash, v6.model_hash, RobotModel.load("fr5_v5", 0).model_hash})
        == 3
    )


def test_ik_inverts_fk_and_reports_unreachable_poses():
    model = RobotModel.load("fr5_v5")
    q = np.radians([10, -80, 70, -60, -80, 20])
    (position,), (rotation,) = model.fk(q)
    solved = model.ik(position, rotation, q + 0.1)
    assert np.allclose(model.fk(solved)[0][0], position, atol=1e-5)
    with pytest.raises(UnreachablePose, match="mm"):
        model.ik(position + [5.0, 0, 0], rotation, q)
