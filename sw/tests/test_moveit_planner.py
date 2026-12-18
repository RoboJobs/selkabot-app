import numpy as np
import pytest

from sw.robot.moveit_planner import MoveItPlanner
from sw.robot.planner_contract import Goal, Limits, PlanRequest, UnsupportedRequest


def _request(**kwargs):
    goals = (
        Goal(0.0, np.zeros(6), np.zeros(3), np.eye(3), False),
        Goal(1.0, np.zeros(6), np.zeros(3), np.eye(3), True),
    )
    limits = Limits(
        np.full(6, -1.0),
        np.full(6, 1.0),
        np.ones(6),
        np.ones(6),
        None,
        1.0,
        np.array([[-1.0, -1.0, -1.0], [1.0, 1.0, 1.0]]),
    )
    return PlanRequest("<robot/>", goals, limits, 0.0, 0.1, 0.1, **kwargs)


def test_moveit_adapter_rejects_capabilities_it_cannot_guarantee():
    planner = object.__new__(MoveItPlanner)
    with pytest.raises(UnsupportedRequest, match="reference"):
        planner._validate_capabilities(_request(reference=object()))
    with pytest.raises(UnsupportedRequest, match="fixed authored timing"):
        planner._validate_capabilities(_request(max_stretch=0.1))


def test_moveit_adapter_combines_segment_into_uniform_qva_trajectory():
    planner = object.__new__(MoveItPlanner)
    times = np.array([0.0, 1.0])
    q = np.array([[0.0] * 6, [0.1] * 6])
    derivatives = np.zeros((2, 2, 6))
    result = planner._combine_segments(_request(), [(times, q, derivatives)])

    assert result.trajectory.t[0] == 0.0
    assert result.trajectory.t[-1] == 1.0
    assert np.allclose(np.diff(result.trajectory.t), 0.1)
    assert result.trajectory.q.shape == (11, 6)
