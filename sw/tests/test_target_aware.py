import numpy as np
import pytest

from sw.robot.planner_contract import Goal, Limits, PlanRequest
from sw.robot.target_aware import (
    CameraCalibration,
    LandmarkObservation,
    PersonObservation,
    StandingPlane,
    aggregate_observations,
    build_snapshot,
    look_at_rotation,
    reaim_request,
)


def _calibration() -> CameraCalibration:
    return CameraCalibration(
        np.array([[100.0, 0, 0], [0, 100.0, 0], [0, 0, 1]]), np.eye(4)
    )


def test_snapshot_projects_landmarks_to_metric_base_frame():
    person = PersonObservation(
        "alice",
        (
            LandmarkObservation("nose", np.array([0.0, 0.0]), 0.99),
            LandmarkObservation("hips", np.array([10.0, 0.0]), 0.9),
        ),
        4.2,
    )
    snapshot = build_snapshot(
        [person],
        _calibration(),
        StandingPlane(np.array([0, 0, 2.0]), np.array([0, 0, 1])),
        source="test",
        uncertainty=0.1,
    )
    assert snapshot.centroid == pytest.approx([0.0, 0.0, 2.0])
    assert snapshot.subjects[0].body == pytest.approx([0.2, 0.0, 2.0])


def test_look_at_rotation_has_camera_z_as_forward_and_requested_roll():
    rotation = look_at_rotation(np.zeros(3), np.array([1.0, 0.0, 0.0]), 0.0)
    assert rotation[:, 2] == pytest.approx([1.0, 0.0, 0.0])
    assert rotation.T @ rotation == pytest.approx(np.eye(3))
    assert np.linalg.det(rotation) == pytest.approx(1.0)


class FakeIK:
    def solve(self, position, rotation, seed):
        return np.asarray(seed) + np.array([0.1, 0, 0, 0, 0, 0])


def test_reaim_request_updates_goals_and_freezes_subject_points():
    goal = Goal(0.0, np.zeros(6), np.array([0, 0, 0]), np.eye(3), False)
    end = Goal(1.0, np.zeros(6), np.array([0, 0, 0]), np.eye(3), True)
    limits = Limits(
        np.full(6, -3.0),
        np.full(6, 3.0),
        np.ones(6),
        np.ones(6),
        None,
        1.0,
        np.array([[-2, -2, -2], [2, 2, 2]]),
    )
    request = PlanRequest("<robot/>", (goal, end), limits, 0.0, 0.1, 0.1)
    person = PersonObservation("alice", (LandmarkObservation("nose", [100, 0], 1),), 1)
    snapshot = build_snapshot(
        [person],
        _calibration(),
        StandingPlane([0, 0, 2], [0, 0, 1]),
        source="test",
        uncertainty=0.1,
    )
    adapted = reaim_request(request, snapshot, FakeIK())
    assert adapted.subjects is not None
    assert adapted.goals[0].joints[0] == pytest.approx(0.1)
    assert adapted.goals[0].rot[:, 2] == pytest.approx([1, 0, 1] / np.sqrt(2))


def test_observation_burst_aggregates_same_person_by_median():
    observations = [
        PersonObservation("alice", (LandmarkObservation("nose", [0, 0], 1),), 1.0),
        PersonObservation("alice", (LandmarkObservation("nose", [2, 0], 0.8),), 2.0),
    ]
    aggregate = aggregate_observations(observations)
    assert len(aggregate) == 1
    assert aggregate[0].landmarks[0].pixel == pytest.approx([1, 0])
