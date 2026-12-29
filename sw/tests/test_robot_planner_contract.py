import numpy as np
import pytest

from sw.robot.planner_contract import (
    CollisionObject,
    Goal,
    Limits,
    PlanRequest,
    PlanResult,
    Reference,
    SceneSnapshot,
    Trajectory,
)


def _goal(t: float = 0.0) -> Goal:
    return Goal(t, np.zeros(6), np.zeros(3), np.eye(3), False)


def _trajectory() -> Trajectory:
    return Trajectory(
        np.array([0.0, 0.1, 0.2]), np.zeros((3, 6)), np.zeros((3, 6)), np.zeros((3, 6))
    )


def _limits() -> Limits:
    return Limits(
        np.full(6, -1.0),
        np.full(6, 1.0),
        np.ones(6),
        np.ones(6),
        None,
        1.0,
        np.array([[-1.0, -1.0, -1.0], [1.0, 1.0, 1.0]]),
    )


def test_contract_copies_arrays_and_prevents_mutation() -> None:
    joints = np.zeros(6)
    goal = Goal(0.0, joints, np.zeros(3), np.eye(3), False)
    joints[0] = 10.0

    assert goal.joints[0] == 0.0
    with pytest.raises(ValueError):
        goal.joints[0] = 1.0


def test_trajectory_requires_uniform_time_and_derivative_shapes() -> None:
    with pytest.raises(ValueError, match="uniform"):
        Trajectory(
            np.array([0.0, 0.1, 0.25]),
            np.zeros((3, 6)),
            np.zeros((3, 6)),
            np.zeros((3, 6)),
        )
    with pytest.raises(ValueError, match="shape"):
        Trajectory(
            np.array([0.0, 0.1]), np.zeros((2, 5)), np.zeros((2, 6)), np.zeros((2, 6))
        )


def test_plan_request_requires_ordered_goals_and_scene_for_clearance() -> None:
    with pytest.raises(ValueError, match="strictly increasing"):
        PlanRequest("<robot/>", (_goal(0.0), _goal(0.0)), _limits(), 0.0, 0.1, 0.01)
    with pytest.raises(ValueError, match="requires a scene"):
        PlanRequest(
            "<robot/>",
            (_goal(0.0), _goal(1.0)),
            _limits(),
            0.0,
            0.1,
            0.01,
            min_clearance=0.01,
        )


def test_subjects_and_reference_are_immutable_contract_inputs() -> None:
    subjects = np.zeros((2, 3))
    request = PlanRequest(
        "<robot/>",
        (_goal(0.0), _goal(1.0)),
        _limits(),
        0.0,
        0.1,
        0.01,
        reference=Reference(_trajectory(), 0.01, None),
        subjects=subjects,
    )
    subjects[0, 0] = 10.0

    assert request.subjects[0, 0] == 0.0
    with pytest.raises(ValueError):
        request.subjects[0, 0] = 1.0


def test_plan_result_requires_keyframes_inside_trajectory() -> None:
    with pytest.raises(ValueError, match="exceed"):
        PlanResult(_trajectory(), np.array([0.0, 0.3]))


def test_scene_snapshot_validates_collision_geometry() -> None:
    obstacle = CollisionObject("pedestal", "box", np.eye(4), np.array([1.0, 2.0, 3.0]))
    scene = SceneSnapshot("model", "base", "scene-7", (obstacle,), padding=0.01)
    assert scene.objects[0].object_id == "pedestal"
    with pytest.raises(ValueError, match="mesh_uri"):
        CollisionObject("mesh", "mesh", np.eye(4), np.ones(3))
