import numpy as np

from sw.robot.planner_contract import Goal, Limits, PlanRequest, PlanResult, Trajectory
from sw.robot.trajectory_evaluator import evaluate


class FakeKinematics:
    def fk(self, joints):
        return np.array([0.0, 0.0, 0.0]), np.eye(3)


def _request(reference=None, subjects=None):
    goal = Goal(0.0, np.zeros(6), np.zeros(3), np.eye(3), False)
    end = Goal(0.1, np.zeros(6), np.zeros(3), np.eye(3), True)
    limits = Limits(
        np.full(6, -1.0),
        np.full(6, 1.0),
        np.ones(6),
        np.ones(6),
        np.full(6, 20.0),
        1.0,
        np.array([[-1.0, -1.0, -1.0], [1.0, 1.0, 1.0]]),
    )
    return PlanRequest(
        "<robot/>",
        (goal, end),
        limits,
        0.0,
        0.1,
        0.1,
        reference=reference,
        subjects=subjects,
    )


def _result():
    t = np.array([0.0, 0.1])
    trajectory = Trajectory(t, np.zeros((2, 6)), np.zeros((2, 6)), np.zeros((2, 6)))
    return PlanResult(trajectory, t)


def test_evaluator_reports_missing_collision_checker_as_not_evaluated():
    report = evaluate(_request(), _result(), FakeKinematics())

    assert not report.passed
    collision = next(
        check for check in report.checks if check.name == "collision and clearance"
    )
    assert collision.status == "not_evaluated"


class ClearScene:
    def check(self, joints):
        return True, 0.1, ""


def test_evaluator_accepts_complete_scene_checked_trajectory():
    report = evaluate(
        _request(), _result(), FakeKinematics(), scene_checker=ClearScene()
    )

    assert report.passed
    assert report.min_clearance == 0.1


class CollisionScene:
    def check(self, joints):
        return False, -0.01, "self collision"


def test_evaluator_rejects_collision():
    report = evaluate(
        _request(), _result(), FakeKinematics(), scene_checker=CollisionScene()
    )

    collision = next(
        check for check in report.checks if check.name == "collision and clearance"
    )
    assert collision.status == "fail"
