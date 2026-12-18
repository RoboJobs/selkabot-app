import numpy as np
import pytest

from sw.robot.motion_service import MotionService, ServiceState
from sw.robot.planner_contract import (
    Goal,
    Limits,
    Planner,
    PlanRequest,
    PlanResult,
    Trajectory,
)


class FakePlanner(Planner):
    def __init__(self, result):
        self.result = result
        self.closed = False

    def plan(self, request):
        return self.result

    def close(self):
        self.closed = True


class FakeKinematics:
    def fk(self, joints):
        return np.zeros(3), np.eye(3)


class ClearScene:
    def check(self, joints):
        return True, 0.1, ""


class FakeExecutor:
    def __init__(self):
        self.executed = []
        self.cancelled = False

    def execute(self, trajectory, **kwargs):
        self.executed.append(trajectory)
        return "done"

    def cancel(self, **kwargs):
        self.cancelled = True


def _request():
    goals = (
        Goal(0, np.zeros(6), np.zeros(3), np.eye(3), False),
        Goal(0.1, np.zeros(6), np.zeros(3), np.eye(3), True),
    )
    limits = Limits(
        np.full(6, -1.0),
        np.full(6, 1.0),
        np.ones(6),
        np.ones(6),
        np.full(6, 20.0),
        1.0,
        np.array([[-1.0, -1.0, -1.0], [1.0, 1.0, 1.0]]),
    )
    return PlanRequest("<robot/>", goals, limits, 0, 0.1, 0.1)


def _result():
    t = np.array([0.0, 0.1])
    trajectory = Trajectory(t, np.zeros((2, 6)), np.zeros((2, 6)), np.zeros((2, 6)))
    return PlanResult(trajectory, t)


def test_service_requires_scene_checked_and_reaches_complete():
    executor = FakeExecutor()
    service = MotionService(
        FakePlanner(_result()), FakeKinematics(), executor, scene_checker=ClearScene()
    )

    prepared = service.prepare(_request())
    assert service.state is ServiceState.VALIDATED
    assert prepared.evaluation.passed
    assert service.execute() == "done"
    assert service.state is ServiceState.COMPLETE
    assert executor.executed


def test_service_does_not_dispatch_unevaluated_plan():
    executor = FakeExecutor()
    service = MotionService(FakePlanner(_result()), FakeKinematics(), executor)

    with pytest.raises(ValueError, match="collision"):
        service.prepare(_request())
    assert service.state is ServiceState.FAILED
    assert not executor.executed
