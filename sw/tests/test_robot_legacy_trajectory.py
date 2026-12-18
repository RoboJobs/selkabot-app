import numpy as np
import pytest

from sw.robot.legacy_trajectory import LegacyTrajectory, LegacyTrajectoryError


def _artifact() -> dict:
    return {
        "name": "example",
        "sample_period_ms": 100,
        "num_points": 3,
        "design_sha256": "abc",
        "samples": {
            "t": [0.0, 0.1, 0.2],
            "joints": [
                [0, 10, 20, 30, 40, 50],
                [1, 11, 21, 31, 41, 51],
                [2, 12, 22, 32, 42, 52],
            ],
        },
    }


def test_validated_artifact_preserves_samples_and_converts_degrees_to_radians():
    trajectory = LegacyTrajectory.from_validated(_artifact())

    assert trajectory.duration == pytest.approx(0.2)
    assert trajectory.sample_period == pytest.approx(0.1)
    assert trajectory.q[0, 1] == pytest.approx(np.deg2rad(10))
    assert trajectory.design_sha256 == "abc"
    with pytest.raises(ValueError):
        trajectory.q[0, 0] = 1.0


def test_legacy_artifact_does_not_accept_nonuniform_or_mismatched_samples():
    artifact = _artifact()
    artifact["samples"]["t"][2] = 0.25
    with pytest.raises(LegacyTrajectoryError, match="uniform"):
        LegacyTrajectory.from_validated(artifact)

    artifact = _artifact()
    artifact["num_points"] = 4
    with pytest.raises(LegacyTrajectoryError, match="num_points"):
        LegacyTrajectory.from_validated(artifact)


def test_legacy_artifact_rejects_missing_joint_rows():
    artifact = _artifact()
    del artifact["samples"]["joints"]
    with pytest.raises(LegacyTrajectoryError, match="requires"):
        LegacyTrajectory.from_validated(artifact)
