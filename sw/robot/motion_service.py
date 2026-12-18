"""Preparation and execution lifecycle for planned camera shots."""

from __future__ import annotations

import enum
from dataclasses import dataclass
from typing import Any, Protocol

from sw.robot.planner_contract import Planner, PlanRequest, PlanResult
from sw.robot.target_aware import IKProvider, SubjectSnapshot, reaim_request
from sw.robot.trajectory_evaluator import (
    EvaluationReport,
    Kinematics,
    SceneChecker,
    evaluate,
)


class ServiceState(enum.Enum):
    SELECTED = "selected"
    PLANNING = "planning"
    VALIDATED = "validated"
    EXECUTING = "executing"
    COMPLETE = "complete"
    FAILED = "failed"
    CANCELLED = "cancelled"


class TrajectoryExecutor(Protocol):
    def execute(self, trajectory: Any, **kwargs: Any) -> Any: ...

    def cancel(self, **kwargs: Any) -> None: ...


@dataclass(frozen=True)
class PreparedPlan:
    request: PlanRequest
    result: PlanResult
    evaluation: EvaluationReport


class MotionService:
    """Orchestrate planning, independent acceptance, and dispatch.

    This service deliberately has no camera or robot discovery logic.  The
    application supplies calibrated kinematics, a MoveIt scene checker and a
    selected executor.  A plan is immutable after validation and target
    adaptation is completed before ``execute`` is called.
    """

    def __init__(
        self,
        planner: Planner,
        kinematics: Kinematics,
        executor: TrajectoryExecutor,
        *,
        scene_checker: SceneChecker | None = None,
    ) -> None:
        self._planner = planner
        self._kinematics = kinematics
        self._executor = executor
        self._scene_checker = scene_checker
        self.state = ServiceState.SELECTED
        self.prepared: PreparedPlan | None = None
        self.failure: str | None = None

    def prepare(self, request: PlanRequest) -> PreparedPlan:
        """Plan and evaluate without moving the robot."""

        self.state = ServiceState.PLANNING
        self.failure = None
        self.prepared = None
        try:
            result = self._planner.plan(request)
            report = evaluate(
                request,
                result,
                self._kinematics,
                scene_checker=self._scene_checker,
            )
            if not report.passed:
                failed = ", ".join(
                    check.name for check in report.checks if check.status != "pass"
                )
                raise ValueError(f"trajectory failed acceptance: {failed}")
            self.prepared = PreparedPlan(request, result, report)
            self.state = ServiceState.VALIDATED
            return self.prepared
        except Exception as exc:
            self.state = ServiceState.FAILED
            self.failure = str(exc)
            raise

    def prepare_for_subject(
        self,
        request: PlanRequest,
        snapshot: SubjectSnapshot,
        ik: IKProvider,
    ) -> PreparedPlan:
        """Re-aim and plan once from a frozen pre-take subject snapshot."""

        return self.prepare(reaim_request(request, snapshot, ik))

    def execute(self, **kwargs: Any) -> Any:
        """Dispatch only an independently accepted prepared trajectory."""

        if self.prepared is None or self.state is not ServiceState.VALIDATED:
            raise RuntimeError("no validated trajectory is ready for execution")
        self.state = ServiceState.EXECUTING
        try:
            result = self._executor.execute(self.prepared.result.trajectory, **kwargs)
        except Exception as exc:
            self.state = ServiceState.FAILED
            self.failure = str(exc)
            raise
        self.state = ServiceState.COMPLETE
        return result

    def cancel(self, **kwargs: Any) -> None:
        """Cancel an active executor operation without automatic retry."""

        self._executor.cancel(**kwargs)
        if self.state is ServiceState.EXECUTING:
            self.state = ServiceState.CANCELLED

    def close(self) -> None:
        self._planner.close()
