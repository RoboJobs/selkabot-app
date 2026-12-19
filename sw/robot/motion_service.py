"""Plan, check and play shots through ROS: ``plan_*``, ``move_to_start``,
``confirm``, ``execute``, plus ``cancel`` and ``status``.

Planning never moves the arm. Only a plan that passed the evaluator can be played,
and only while everything it was checked against is unchanged. Nothing is retried,
re-planned or reconnected by itself.
"""

from __future__ import annotations

import dataclasses
import enum
import hashlib
import json
import math
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from sw.robot import curve as curves
from sw.robot import schema
from sw.robot.collision_model import load_studio
from sw.robot.deployment import DeploymentProfile, DeploymentTarget, check_allowed
from sw.robot.framing import (
    FramingPolicy,
    aim_points,
    contact_sheet,
    evaluate_framing,
    load_camera_setup,
    policy_from_dict,
)
from sw.robot.legacy_trajectory import LegacyTrajectory
from sw.robot.moveit import MoveGroup, MoveItSceneChecker, TransitRequest
from sw.robot.planner_contract import Limits, Planner, PlanningError, Trajectory
from sw.robot.robot_model import RobotModel
from sw.robot.ros2_control_executor import (
    START_TOLERANCE,
    Alarms,
    ExecutionCancelled,
    ExecutionError,
    ExecutionRecord,
    RosControlSession,
)
from sw.robot.shot_request import adapt_to_subjects, design_limits, notes
from sw.robot.target_aware import ObservationError, SubjectSnapshot, displacement
from sw.robot.trajectory_evaluator import (
    EvaluationReport,
    evaluate,
    evaluate_playback,
    evaluate_transit,
)

PLAN_LIFETIME = 600.0  # s a shot made for people stays valid
CONFIRMATION_LIFETIME = 10.0  # s between confirming the people and the first move
FRAMING_PARTS = 5


class ServiceState(enum.Enum):
    SELECTED = "selected"
    PLANNING = "planning"
    VALIDATED = "validated"
    POSITIONING = "positioning"
    READY = "ready"
    EXECUTING = "executing"
    COMPLETE = "complete"
    CANCELLED = "cancelled"
    FAILED = "failed"


@dataclass(frozen=True)
class MotionStatus:
    state: ServiceState
    alarms: Alarms
    standing_still: bool | None  # None: cannot be told
    joints: np.ndarray | None  # rad; None: unknown
    reason: str | None = None


class PlanRejected(PlanningError):
    """A trajectory exists but failed the acceptance checks."""

    def __init__(self, name: str, report: EvaluationReport) -> None:
        self.report = report
        problems = "; ".join(
            f"{c.name}: {c.detail or _amount(c)}" for c in report.problems
        )
        super().__init__(f"{name} was refused: {problems}")


def _amount(check: Any) -> str:
    if check.measured is None:
        return check.status
    return f"{check.measured:.4g}, allowed {check.limit:.4g}"


@dataclass(frozen=True, eq=False)
class PreparedPlan:
    """A checked shot and everything the check depended on."""

    plan_id: str
    motion: str
    kind: str  # "published" or "people"
    trajectory: LegacyTrajectory | Trajectory
    limits: Limits
    event_times: tuple[float, ...]  # when each keyframe is reached
    report: EvaluationReport
    dependencies: dict[str, str]
    created_at: str
    notes: tuple[str, ...] = ()
    people: SubjectSnapshot | None = None
    planner: dict[str, Any] = field(default_factory=dict)
    expires: float | None = None  # time.monotonic()
    preview: Path | None = None  # contact sheet

    @property
    def duration(self) -> float:
        return float(self.trajectory.t[-1])

    @property
    def needs_confirmation(self) -> bool:
        return self.people is not None and self.people.source != "manual"

    def manifest(self) -> dict[str, Any]:
        return {
            "schema": "selkabot.plan",
            "version": 1,
            "plan_id": self.plan_id,
            "motion": self.motion,
            "kind": self.kind,
            "created_at": self.created_at,
            "duration_s": self.duration,
            "event_times_s": list(self.event_times),
            "start_joints_rad": self.trajectory.q[0].tolist(),
            "end_joints_rad": self.trajectory.q[-1].tolist(),
            "dependencies": self.dependencies,
            "people": None if self.people is None else self.people.to_dict(),
            "planner": self.planner,
            "notes": list(self.notes),
            "not_qualified": list(self.report.unqualified),
            "checks": self.report.to_dict(),
        }


class MotionService:
    """``session``, ``server`` and ``planner`` are replaceable for tests."""

    def __init__(
        self,
        profile: DeploymentProfile,
        motions_dir: Path,
        *,
        operator_confirmed: bool = False,
        runs_dir: Path | None = None,
        planner: Planner | None = None,
        session: Any = None,
        server: Any = None,
    ) -> None:
        self.profile = profile
        self.motions_dir = Path(motions_dir)
        self.model = RobotModel.load(profile.robot_model)
        self.studio = load_studio(self.model)
        self.camera = load_camera_setup()
        check_allowed(
            profile,
            operator_confirmed=operator_confirmed,
            scene_measured=self.studio.measured,
        )
        self.runs_dir = None if runs_dir is None else Path(runs_dir)
        if planner is None:
            from sw.robot.drake_planner import DrakePlanner

            planner = DrakePlanner()
        self._planner = planner
        self._session = session or RosControlSession(profile, self.model)
        self._server = server
        self._confirmed: dict[str, float] = {}
        self._at_start: str | None = None
        self._cancelled = threading.Event()
        self.state = ServiceState.SELECTED
        self.reason: str | None = None

    # -- lifecycle ---------------------------------------------------------------

    def start_checks(self) -> None:
        """Start the collision server: enough for planning, no robot involved."""
        if self._server is None:
            self._server = MoveGroup(self.model)

    def connect(self) -> None:
        """Start the collision server, then the one connection to the robot."""
        self.start_checks()
        self._session.start()

    def close(self) -> None:
        self._planner.close()
        self._session.close()
        if self._server is not None:
            self._server.close()

    def status(self) -> MotionStatus:
        try:
            joints = self._session.joints()
        except ExecutionError:
            joints = None
        return MotionStatus(
            self.state,
            self._session.alarms(),
            self._session.standing_still(),
            joints,
            self.reason,
        )

    def camera_pose(self) -> tuple[np.ndarray, np.ndarray]:
        """Position and rotation of the camera now; the arm must stand still."""
        if not self._session.standing_still():
            raise ExecutionError("the arm is not known to stand still")
        (position,), (rotation,) = self.model.fk(self._session.joints())
        return position, rotation

    def _fail(self, error: Exception) -> None:
        cancelled = isinstance(error, ExecutionCancelled)
        self.state = ServiceState.CANCELLED if cancelled else ServiceState.FAILED
        self.reason = str(error)

    # -- planning ------------------------------------------------------------------

    def _checker(self) -> MoveItSceneChecker:
        if self._server is None:
            raise PlanningError("no collision server: connect first")
        return MoveItSceneChecker(self._server, self.studio.scene)

    def _dependencies(self, motion: str, people: bool) -> dict[str, str]:
        """Read again from disk, so that an edited file is noticed."""
        folder = self.motions_dir / motion
        out = {
            "robot_model": RobotModel.load(self.profile.robot_model).model_hash,
            "scene": load_studio(self.model).scene.revision,
            "design_sha256": schema.sha256_file(folder / "design.yaml"),
            "motion_sha256": schema.sha256_file(folder / "motion.json"),
        }
        if people:
            out["camera"] = load_camera_setup().revision
        return out

    def plan_published(self, motion: str) -> PreparedPlan:
        """The published motion, unchanged: it is only checked."""
        self.state, self.reason = ServiceState.PLANNING, None
        try:
            folder = self.motions_dir / motion
            design = schema.load_design(folder / "design.yaml")
            trajectory = LegacyTrajectory.load_published(folder)
            limits = design_limits(design, self.model)
            report = evaluate_playback(
                trajectory,
                limits,
                self.model,
                scene_checker=self._checker(),
                min_clearance=self.studio.min_clearance,
            )
            stretch = trajectory.duration / design.keyframes[-1].t
            plan = self._accept(
                motion,
                "published",
                trajectory,
                limits,
                tuple(k.t * stretch for k in design.keyframes),
                report,
            )
        except Exception as exc:
            self._fail(exc)
            raise
        self.state = ServiceState.VALIDATED
        return plan

    def plan_for_people(
        self,
        motion: str,
        people: SubjectSnapshot,
        policy: FramingPolicy | None = None,
        *,
        max_position_deviation: float = 0.1,
        joint_jerk: np.ndarray | None = None,
        deadline: float = 30.0,
    ) -> PreparedPlan:
        """The published camera path, turned to these people. One attempt: without
        an accepted result the caller offers another shot or place."""
        self.state, self.reason = ServiceState.PLANNING, None
        try:
            if people.revision != self.camera.revision:
                raise PlanningError("the people were located with another calibration")
            folder = self.motions_dir / motion
            design = schema.load_design(folder / "design.yaml")
            if policy is None:
                raw = design.framing
                policy = FramingPolicy() if raw is None else policy_from_dict(raw)
            published = LegacyTrajectory.load_published(folder)
            reference, fit_error = published.to_trajectory()
            request = adapt_to_subjects(
                design,
                self.model,
                reference,
                aim_points(people.people, policy),
                max_position_deviation=max_position_deviation,
                joint_jerk=joint_jerk,
                deadline=deadline,
            )
            result = self._planner.plan(request)
            if self._cancelled.is_set():
                raise ExecutionCancelled("planning was cancelled")
            report = evaluate(
                request,
                result,
                self.model,
                scene_checker=self._checker(),
                min_clearance=self.studio.min_clearance,
            )
            made = result.trajectory
            t = curves.subdivide(made.t, FRAMING_PARTS)
            q = curves.quintic(made.t, made.q, made.v, made.a)(t)
            poses = self.model.fk(q)
            view = self.camera.recording
            framing = evaluate_framing(
                t, *poses, view, request.roll, policy, people.people
            )
            report = EvaluationReport((*report.checks, *framing))
            sheet = contact_sheet(*poses, view, request.roll, policy, people.people)
            plan = self._accept(
                motion,
                "people",
                made,
                request.limits,
                tuple(float(x) for x in result.keyframe_times),
                report,
                notes=notes(design),
                people=people,
                planner={
                    "name": type(self._planner).__name__,
                    "info": result.info,
                    "deadline_s": deadline,
                    "max_position_deviation_m": max_position_deviation,
                    "reference_fit_error_rad": fit_error,
                    "framing": dataclasses.asdict(policy),
                },
                sheet=sheet,
            )
        except Exception as exc:
            if self._cancelled.is_set() and not isinstance(exc, ExecutionCancelled):
                exc = ExecutionCancelled("planning was cancelled")
            self._fail(exc)
            raise exc
        self.state = ServiceState.VALIDATED
        return plan

    def _accept(
        self,
        motion: str,
        kind: str,
        trajectory: LegacyTrajectory | Trajectory,
        limits: Limits,
        event_times: tuple[float, ...],
        report: EvaluationReport,
        *,
        sheet: np.ndarray | None = None,
        people: SubjectSnapshot | None = None,
        **extra: Any,
    ) -> PreparedPlan:
        """Save the plan, refused ones too, and return it if it passed."""
        digest = hashlib.sha256(trajectory.t.tobytes() + trajectory.q.tobytes())
        dependencies = self._dependencies(motion, people is not None)
        dependencies["trajectory_sha256"] = digest.hexdigest()
        plan = PreparedPlan(
            f"{motion}-{uuid.uuid4().hex[:8]}",
            motion,
            kind,
            trajectory,
            limits,
            event_times,
            report,
            dependencies,
            datetime.now().astimezone().isoformat(timespec="seconds"),
            people=people,
            expires=None if people is None else time.monotonic() + PLAN_LIFETIME,
            **extra,
        )
        if self.runs_dir is not None:
            folder = self.runs_dir / plan.plan_id
            folder.mkdir(parents=True)
            (folder / "plan.json").write_text(json.dumps(plan.manifest(), indent=1))
            np.savez_compressed(folder / "plan.npz", t=trajectory.t, q=trajectory.q)
            if sheet is not None:
                cv2.imwrite(str(folder / "preview.png"), sheet)
                plan = dataclasses.replace(plan, preview=folder / "preview.png")
        if not report.passed:
            raise PlanRejected(motion, report)
        real = self.profile.target is DeploymentTarget.REAL
        if (
            real
            and kind == "people"
            and (report.unqualified or not self.camera.measured)
        ):
            raise PlanningError(
                f"{motion}: not for the real robot yet: the camera must be calibrated "
                f"and these limits set: {', '.join(report.unqualified) or 'none'}"
            )
        return plan

    # -- before the shot -------------------------------------------------------------

    def check_current(self, plan: PreparedPlan) -> None:
        """Raise unless everything the plan was checked against still holds."""
        if plan.expires is not None and time.monotonic() > plan.expires:
            raise PlanningError("the plan has expired: prepare it again")
        now = self._dependencies(plan.motion, plan.people is not None)
        changed = [key for key, value in now.items() if plan.dependencies[key] != value]
        if changed:
            raise PlanningError(f"changed since planning: {', '.join(changed)}")

    def start_error(self, plan: PreparedPlan) -> float:
        """Largest joint distance (rad) to the plan's start; inf when unknown."""
        try:
            joints = self._session.joints()
        except ExecutionError:
            return math.inf
        return float(np.abs(joints - plan.trajectory.q[0]).max())

    def move_to_start(self, plan: PreparedPlan, *, speed_scale: float = 0.25) -> None:
        """A collision-free move to the shot's first position."""
        self.check_current(plan)
        self._confirmed.pop(plan.plan_id, None)
        if self.start_error(plan) > math.radians(0.05):
            self._move(plan.trajectory.q[0], plan.limits, speed_scale)
        self.state = ServiceState.READY

    def move_home(self, joints: np.ndarray, limits: Limits, speed_scale: float) -> None:
        """A collision-free return move to given joints (rad)."""
        self._move(np.asarray(joints, dtype=float), limits, speed_scale)
        self.state = ServiceState.COMPLETE

    def _move(self, goal: np.ndarray, limits: Limits, speed_scale: float) -> None:
        self.state, self.reason = ServiceState.POSITIONING, None
        self._cancelled.clear()
        try:
            self._require_ready()
            start = self._session.joints()
            scene, clearance = self.studio.scene, self.studio.min_clearance
            transit = self._server.plan_transit(
                TransitRequest(start, goal, scene, limits, clearance, speed_scale)
            )
            report = evaluate_transit(
                transit,
                start,
                goal,
                limits,
                scene_checker=self._checker(),
                min_clearance=clearance,
            )
            if not report.passed:
                raise PlanRejected("the approach", report)
            if self._cancelled.is_set():
                raise ExecutionCancelled("stopped before moving")
            self._session.execute(transit, limits)
        except Exception as exc:
            self._fail(exc)
            raise

    def confirm(self, plan: PreparedPlan, people: SubjectSnapshot) -> float:
        """The people seen again just before the take. Returns how far they moved;
        raises when that is more than the plan allows for."""
        if plan.people is None:
            raise ValueError("this plan was not made for people")
        if time.monotonic() - people.observed_until > CONFIRMATION_LIFETIME:
            raise ObservationError("the confirming observation is too old")
        moved = displacement(plan.people, people)
        allowed = plan.people.movement
        if moved > allowed:
            raise ObservationError(
                f"somebody moved {1000 * moved:.0f} mm (allowed {1000 * allowed:.0f}): "
                "aim again"
            )
        self._confirmed[plan.plan_id] = people.observed_until
        return moved

    def _require_ready(self) -> None:
        alarms = self._session.alarms()
        if alarms is not Alarms.CLEAR and not self.profile.mock:
            raise ExecutionError(f"controller alarms are {alarms.value}")
        if not self._session.standing_still():
            raise ExecutionError("the arm is not known to stand still")

    def preflight(self, plan: PreparedPlan) -> None:
        """Everything that must hold right before the first move."""
        self.check_current(plan)
        self._require_ready()
        error = self.start_error(plan)
        if error > START_TOLERANCE:
            raise PlanningError(f"{math.degrees(error):.1f} deg from the start")
        if plan.needs_confirmation:
            seen = self._confirmed.get(plan.plan_id)
            if seen is None or time.monotonic() - seen > CONFIRMATION_LIFETIME:
                raise ObservationError("the people were not confirmed just before")

    # -- the shot --------------------------------------------------------------------

    def execute(self, plan: PreparedPlan) -> tuple[ExecutionRecord, dict[str, Any]]:
        """Play the plan. Returns the record and what the take manifest keeps."""
        self._cancelled.clear()
        record: ExecutionRecord | None = None
        error: Exception | None = None
        dispatched = False
        try:
            self.preflight(plan)
            if self._cancelled.is_set():
                raise ExecutionCancelled("stopped before moving")
            self.state, self.reason = ServiceState.EXECUTING, None
            dispatched = True
            record = self._session.execute(plan.trajectory, plan.limits)
            self.state = ServiceState.COMPLETE
        except Exception as exc:  # noqa: BLE001 - recorded, then raised again
            error = exc
            self._fail(exc)
            if dispatched:
                record = self._session.last_record
        self._confirmed.pop(plan.plan_id, None)
        outcome = self._outcome(plan, record, error)
        if error is not None:
            error.outcome = outcome  # type: ignore[attr-defined]
            raise error
        assert record is not None
        return record, outcome

    def _outcome(
        self,
        plan: PreparedPlan,
        record: ExecutionRecord | None,
        error: Exception | None,
    ) -> dict[str, Any]:
        result = "completed"
        if error is not None:
            cancelled = isinstance(error, ExecutionCancelled)
            result = "cancelled" if cancelled else "failed"
        played = record is not None and record.ended > 0 and record.start > 0
        out = {
            "version": 1,
            "backend": "ros",
            "deployment": self.profile.target.value,
            "plan_id": plan.plan_id,
            "kind": plan.kind,
            "design_sha256": plan.dependencies["design_sha256"],
            "trajectory_sha256": plan.dependencies["trajectory_sha256"],
            "people": None if plan.people is None else plan.people.to_dict(),
            "planned_duration_s": plan.duration,
            "executed_duration_s": record.ended - record.start if played else None,
            "event_times_s": list(plan.event_times),
            "outcome": result,
            "reason": None if error is None else str(error),
        }
        if self.runs_dir is not None and record is not None:
            folder = self.runs_dir / plan.plan_id
            name = f"run-{datetime.now():%Y%m%d-%H%M%S-%f}"
            saved = out | {"tracking": record.tracking(), "message": record.message}
            (folder / f"{name}.json").write_text(json.dumps(saved, indent=1))
            if record.rows:
                t, wanted, actual = zip(*record.rows, strict=True)
                np.savez_compressed(
                    folder / f"{name}.npz",
                    t=np.array(t) - record.start,
                    wanted=wanted,
                    actual=actual,
                )
        return out

    def allow(self) -> None:
        """A new job starts: forget an earlier cancel."""
        self._cancelled.clear()

    def cancel_requested(self) -> bool:
        return self._cancelled.is_set()

    def cancel(self) -> bool:
        """Stop planning or moving, from any thread. True only when the arm is
        known to stand still."""
        self._cancelled.set()
        if self.state is ServiceState.PLANNING:
            self._planner.close()
        return self._session.cancel()
