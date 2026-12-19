"""The app's MotionRunner, playing through ROS instead of a controller program.

Chosen once at startup (``robot.backend`` in livestream_config.json). The states,
futures and threading are MotionRunner's; only what a job does is different.
"""

from __future__ import annotations

import math
import time
from collections.abc import Callable
from concurrent.futures import Future
from pathlib import Path
from typing import Any

from sw.robot.motion_runner import (
    MotionError,
    MotionRunner,
    MotionStopped,
    RunnerState,
)
from sw.robot.motion_service import MotionService, PreparedPlan
from sw.robot.pose_observer import (
    FrameHub,
    PoseObserver,
    UltralyticsPoseObserver,
    observe_burst,
)
from sw.robot.ros2_control_executor import ExecutionCancelled
from sw.robot.schema import MotionConfig, RobotSettings
from sw.robot.target_aware import ObservationError, SubjectSnapshot, build_snapshot

# The newest preview frame may be this much older than its arrival. To be measured.
PREVIEW_LATENCY_S = 0.5

# Observe the people from where the camera is now. Runs on the worker thread.
Observe = Callable[[MotionService], SubjectSnapshot]


class CameraObserver:
    """Finds the people with the robot's own camera, from where it stands."""

    def __init__(self, hub: FrameHub, load: Callable[[], PoseObserver]) -> None:
        self._hub, self._load = hub, load
        self._observer: PoseObserver | None = None

    def __call__(self, service: MotionService) -> SubjectSnapshot:
        if self._observer is None:
            self._observer = self._load()  # slow, so not before it is needed
        view, pose = service.camera.preview, service.camera_pose()
        settled_at = time.monotonic()
        people, last = observe_burst(
            self._hub,
            self._observer,
            mode=view.mode,
            settled_at=settled_at,
            cancelled=service.cancel_requested,
        )
        if last.image.shape[:2] != (view.height, view.width):
            raise ObservationError("the preview is not in the calibrated mode")
        after = service.camera_pose()  # raises unless it still stands still
        if max(abs(pose[0] - after[0])) > 1e-3:
            raise ObservationError("the camera moved while observing")
        return build_snapshot(
            people,
            view,
            *pose,
            service.camera.region,
            settled_at=settled_at,
            now=time.monotonic(),
            revision=service.camera.revision,
        )


def camera_observer(
    service: MotionService, settings: RobotSettings
) -> tuple[FrameHub, CameraObserver] | None:
    """None when no pose model is configured."""
    if not settings.pose_weights:
        return None
    hub = FrameHub("fpv", service.camera.preview.mode, PREVIEW_LATENCY_S)
    return hub, CameraObserver(
        hub,
        lambda: UltralyticsPoseObserver(
            settings.pose_weights, settings.pose_weights_sha256
        ),
    )


class RosMotionRunner(MotionRunner):
    startup_timeout_s = 90.0  # starts MoveIt and checks every motion's path

    def __init__(
        self,
        service: MotionService,
        settings: RobotSettings,
        motions: dict[str, MotionConfig],
    ) -> None:
        self.service = service
        self._published: dict[str, PreparedPlan] = {}
        self._aimed: PreparedPlan | None = None
        self._observe: Observe | None = None
        super().__init__(_no_direct_connection, settings, motions)

    def _job(self, fn: Callable[[], Any], *, motion: bool = True) -> Future:
        def job() -> Any:
            try:
                return fn()
            except ExecutionCancelled as exc:
                raise MotionStopped(str(exc)) from exc

        return self._submit(job, motion=motion)

    def _plan(self, name: str) -> PreparedPlan:
        if self._aimed is not None and self._aimed.motion == name:
            return self._aimed
        if name not in self._published:
            raise MotionError(f"{name} is not prepared: load it first")
        return self._published[name]

    # -- startup -----------------------------------------------------------------

    def connect_and_check(self) -> Future:
        def job() -> dict[str, str | None]:
            self.service.connect()
            reasons: dict[str, str | None] = {}
            for name in self.motions:
                try:
                    self._published[name] = self.service.plan_published(name)
                    reasons[name] = None
                except Exception as exc:  # noqa: BLE001 - the reason is shown
                    reasons[name] = str(exc)
            self.disabled = {n: r for n, r in reasons.items() if r is not None}
            return reasons

        return self._job(job, motion=False)

    # -- motions -----------------------------------------------------------------

    def load(self, name: str) -> Future:
        """Check the published motion again and drop any aim at people."""
        self._config(name)

        def job() -> None:
            self._aimed = None
            try:
                self._published[name] = self.service.plan_published(name)
            except Exception as exc:
                self.disabled[name] = str(exc)
                raise

        return self._job(job)

    def at_start(self, name: str) -> tuple[bool, float]:
        try:
            plan = self._plan(name)
        except MotionError:
            return False, math.inf
        error = math.degrees(self.service.start_error(plan))
        return error <= self.settings.start_tolerance_deg, error

    def move_to_start(self, name: str) -> Future:
        self._config(name)
        speed = self.settings.move_to_start_speed_pct / 100
        return self._job(
            lambda: self.service.move_to_start(self._plan(name), speed_scale=speed)
        )

    def aim(self, name: str, observe: Observe) -> Future:
        """Find the people and plan this motion for them. The result has to be
        shown to the operator, then used with ``use``. Nothing moves."""
        self._config(name)

        def job() -> PreparedPlan:
            self._aimed, self._observe = None, observe
            self.service.allow()
            try:
                return self.service.plan_for_people(name, observe(self.service))
            except Exception as exc:  # no accepted plan is an answer, not a fault
                raise MotionStopped(str(exc)) from exc

        return self._submit(job)

    def use(self, plan: PreparedPlan | None) -> None:
        """Play this plan for its motion from now on; None: the published one."""
        self._aimed = plan

    @property
    def aimed(self) -> PreparedPlan | None:
        return self._aimed

    def prepare(self, name: str) -> Future:
        """Everything slow, before the camera records: people are confirmed again
        from the start position, then all conditions are checked."""
        self._config(name)

        def job() -> dict[str, float]:
            timing = {"start": time.monotonic()}
            self.service.allow()
            plan = self._plan(name)
            if plan.needs_confirmation:
                assert self._observe is not None
                self.service.confirm(plan, self._observe(self.service))
            timing["auto"] = time.monotonic()
            self.service.preflight(plan)
            timing["loaded"] = time.monotonic()
            return timing

        return self._job(lambda: _refusals_are_not_faults(job))

    def run(self, name: str) -> Future:
        self._config(name)

        def job() -> dict[str, Any]:
            timing: dict[str, Any] = {"start": time.monotonic()}
            record, outcome = self.service.execute(self._plan(name))
            return timing | {
                "run_sent": record.sent,
                "run_returned": record.accepted,
                "running": record.start,
                "moving": record.moving,
                "execution": outcome,
            }

        return self._job(job)

    # -- stop and close -------------------------------------------------------------

    def stop(self) -> bool:
        """Slow the arm to rest. True only when it is known to stand still."""
        try:
            return self.service.cancel()
        except Exception:  # noqa: BLE001 - never raise from stop()
            return False

    def clear_fault(self) -> None:
        """The operator looked at it. Only a session that still works continues;
        a lost one is never reopened by itself."""
        status = self.service.status()
        if status.joints is None or status.alarms.value == "active":
            self.fault_reason = "the robot connection was lost: restart the app"
            return
        super().clear_fault()

    def close(self) -> None:
        if self._state is not RunnerState.CLOSED:
            super().close()
        self.service.close()

    def _restore_speed(self) -> None:
        pass  # no global speed here: it is in the trajectory


def _refusals_are_not_faults(job: Callable[[], Any]) -> Any:
    from sw.robot.planner_contract import PlanningError

    try:
        return job()
    except PlanningError as exc:  # changed files, expired plan, people moved
        raise MotionStopped(str(exc)) from exc


def _no_direct_connection() -> Any:
    raise MotionError("the ROS driver owns the robot connection")


def make_runner(
    settings: RobotSettings,
    motions: dict[str, MotionConfig],
    motions_dir: Path,
    *,
    operator_confirmed: bool = False,
    runs_dir: Path | None = None,
) -> MotionRunner:
    """The runner for the configured backend. There is no fallback between them."""
    if settings.backend == "lua":
        return MotionRunner.for_robot(settings, motions)
    from sw.robot.deployment import profile_for

    service = MotionService(
        profile_for(settings.deployment),
        motions_dir,
        operator_confirmed=operator_confirmed,
        runs_dir=runs_dir,
    )
    return RosMotionRunner(service, settings, motions)
