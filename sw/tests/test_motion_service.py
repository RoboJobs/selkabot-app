"""The service with real motions and kinematics, but no ROS and no robot."""

import dataclasses
import json
import shutil
import threading
import time
from pathlib import Path

import numpy as np
import pytest

from sw.robot import motion_service as ms
from sw.robot import schema
from sw.robot.deployment import REAL_PROFILE, REHEARSAL_PROFILE
from sw.robot.drake_planner import DrakePlanner
from sw.robot.motion_runner import MotionStopped, RunnerState
from sw.robot.planner_contract import Planner, PlanningError, Trajectory
from sw.robot.pose_observer import FrameHub
from sw.robot.ros2_control_executor import (
    Alarms,
    ExecutionCancelled,
    ExecutionError,
    ExecutionRecord,
)
from sw.robot.ros_motion_runner import CameraObserver, RosMotionRunner
from sw.robot.schema import RobotSettings
from sw.robot.target_aware import (
    LandmarkObservation,
    ObservationError,
    PersonObservation,
    manual_snapshot,
)

MOTIONS = Path(schema.__file__).parent / "motions"
NAME = "up_down_port"
FACE = np.array([-0.002, -3.163, -0.113])


class Session:
    """An arm that goes exactly where it is told."""

    def __init__(self):
        self.q = np.radians([0.0, -90, 90, -90, -90, 0])
        self.alarm, self.still, self.error = Alarms.CLEAR, True, None
        self.played, self.cancels, self.closed = [], 0, False
        self.last_record = None

    def start(self):
        pass

    def close(self):
        self.closed = True

    def joints(self):
        if self.q is None:
            raise ExecutionError("no fresh state")
        return self.q.copy()

    def standing_still(self):
        return None if self.q is None else self.still

    def alarms(self):
        return self.alarm

    def cancel(self):
        self.cancels += 1
        return True

    def execute(self, trajectory, limits):
        self.played.append(trajectory)
        self.last_record = ExecutionRecord(1.0, 1.05, 1.1, 1.12, 1.1 + trajectory.t[-1])
        if self.error is not None:
            raise self.error
        self.q = trajectory.q[-1].copy()
        return self.last_record


class Server:
    """MoveIt's part: straight joint moves, and a switch for collisions."""

    def __init__(self):
        self.hit = None

    def set_scene(self, scene, min_clearance):
        pass

    def check(self, q):
        return [self.hit] * len(q)

    def plan_transit(self, request):
        from sw.robot import curve

        q = np.array([request.start_joints, request.goal_joints])
        knots, rest = np.array([0.0, 8.0]), np.zeros((2, 6))
        path = curve.quintic(knots, q, rest, rest)
        t = np.linspace(0, 8, 801)
        return Trajectory(t, path(t), path(t, 1), path(t, 2))

    def close(self):
        pass


class OnePlan(Planner):
    """Drake's real answer for somebody at FACE, made once; it is returned for
    everybody, so it is wrong for people who stand elsewhere."""

    result = None

    def plan(self, request):
        if OnePlan.result is None:
            OnePlan.result = DrakePlanner().plan(request)
        return OnePlan.result


@pytest.fixture
def motions(tmp_path):
    shutil.copytree(MOTIONS / NAME, tmp_path / "motions" / NAME)
    return tmp_path / "motions"


def make(motions, **options):
    options = {"session": Session(), "server": Server(), "planner": OnePlan()} | options
    return ms.MotionService(
        options.pop("profile", REHEARSAL_PROFILE),
        motions,
        runs_dir=motions.parent / "runs",
        **options,
    )


@pytest.fixture
def service(motions):
    return make(motions)


def face(service, point=FACE, source="manual", radius=0.02):
    people = manual_snapshot(
        [point], radius=radius, revision=service.camera.revision, now=time.monotonic()
    )
    return dataclasses.replace(people, source=source)


def test_published_shot_from_plan_to_manifest(service, motions):
    plan = service.plan_published(NAME)
    assert not service._session.played  # planning never moves the arm
    with pytest.raises(PlanningError, match="from the start"):
        service.execute(plan)
    assert not service._session.played
    service.move_to_start(plan)
    record, outcome = service.execute(plan)
    assert service._session.played[-1] is plan.trajectory
    assert outcome["outcome"] == "completed" and outcome["plan_id"] == plan.plan_id
    assert outcome["executed_duration_s"] == pytest.approx(plan.duration)
    # The design's keyframe times at the published speed.
    assert plan.event_times[-1] == pytest.approx(plan.duration, abs=2e-3)
    saved = motions.parent / "runs" / plan.plan_id
    assert json.loads((saved / "plan.json").read_text())["dependencies"]["scene"]
    assert len(list(saved.glob("run-*.json"))) == 1


def test_a_collision_refuses_the_plan_but_keeps_the_evidence(service, motions):
    service._server.hit = "link3 and mount"
    with pytest.raises(ms.PlanRejected, match="link3 and mount"):
        service.plan_published(NAME)
    assert service.state is ms.ServiceState.FAILED
    assert list((motions.parent / "runs").glob("*/plan.json"))


def test_a_changed_file_invalidates_the_plan(service, motions):
    plan = service.plan_published(NAME)
    service.move_to_start(plan)
    with (motions / NAME / "design.yaml").open("a") as file:
        file.write("\n# edited\n")
    with pytest.raises(PlanningError, match="design_sha256"):
        service.execute(plan)
    assert len(service._session.played) == 1  # only the approach


@pytest.mark.parametrize("alarm", [Alarms.UNKNOWN, Alarms.ACTIVE])
def test_unknown_alarms_block_like_active_ones(service, alarm):
    plan = service.plan_published(NAME)
    service.move_to_start(plan)
    service._session.alarm = alarm
    with pytest.raises(ExecutionError, match=alarm.value):
        service.execute(plan)
    assert len(service._session.played) == 1


def test_lost_feedback_is_unknown_not_still(service):
    plan = service.plan_published(NAME)
    service._session.q = None
    status = service.status()
    assert status.joints is None and status.standing_still is None
    with pytest.raises(ExecutionError, match="still"):
        service.move_to_start(plan)


def test_failed_and_cancelled_runs_are_recorded_and_not_repeated(service):
    plan = service.plan_published(NAME)
    service.move_to_start(plan)
    service._session.error = ExecutionError("aborted")
    with pytest.raises(ExecutionError) as caught:
        service.execute(plan)
    assert caught.value.outcome["outcome"] == "failed"
    assert len(service._session.played) == 2
    service._session.error = ExecutionCancelled("stopped")
    with pytest.raises(ExecutionCancelled) as caught:
        service.execute(plan)
    assert caught.value.outcome["outcome"] == "cancelled"
    assert service.state is ms.ServiceState.CANCELLED


def test_people_plan_is_framed_and_expires(service, motions):
    plan = service.plan_for_people(NAME, face(service))
    names = [c.name for c in plan.report.checks]
    assert "framing 1 (head)" in names and plan.preview.exists()
    assert plan.report.unqualified  # no jerk limit was given
    late = dataclasses.replace(plan, expires=time.monotonic() - 1)
    with pytest.raises(PlanningError, match="expired"):
        service.move_to_start(late)
    # That path does not look at somebody standing elsewhere.
    with pytest.raises(ms.PlanRejected):
        service.plan_for_people(NAME, face(service, [0.9, -3.163, 0.4]))


def test_people_must_be_confirmed_and_must_not_move(service, motions):
    target = FACE
    plan = service.plan_for_people(NAME, face(service, target, "fpv"))
    service.move_to_start(plan)
    with pytest.raises(ObservationError, match="not confirmed"):
        service.execute(plan)
    with pytest.raises(ObservationError, match="moved 100 mm"):
        service.confirm(plan, face(service, target + [0.1, 0, 0], "fpv"))
    assert service.confirm(plan, face(service, target + [0.02, 0, 0], "fpv")) < 0.03
    service.execute(plan)
    service.move_to_start(plan)
    with pytest.raises(ObservationError):  # one confirmation is for one take
        service.execute(plan)


def test_real_robot_is_blocked_while_nothing_is_measured(motions):
    for confirmed, reason in ((False, "operator"), (True, "measured scene")):
        with pytest.raises(RuntimeError, match=reason):
            make(motions, profile=REAL_PROFILE, operator_confirmed=confirmed)


# -- the app's runner ---------------------------------------------------------------


@pytest.fixture
def runner(service, motions):
    configs = schema.load_motion_configs(motions)
    runner = RosMotionRunner(service, RobotSettings(backend="ros"), configs)
    yield runner
    runner.close()


def result(future):
    return future.result(timeout=20)


def test_runner_plays_a_take(runner):
    assert result(runner.connect_and_check()) == {NAME: None}
    assert not runner.at_start(NAME)[0]
    result(runner.move_to_start(NAME))
    assert runner.at_start(NAME)[0]
    assert {"start", "auto", "loaded"} <= set(result(runner.prepare(NAME)))
    timing = result(runner.run(NAME))
    assert timing["moving"] == 1.12 and timing["execution"]["outcome"] == "completed"
    assert runner.state is RunnerState.IDLE


def test_runner_shows_why_a_motion_is_disabled(runner, service):
    service._server.hit = "link3 and mount"
    assert "link3 and mount" in result(runner.connect_and_check())[NAME]
    with pytest.raises(ValueError, match="disabled"):
        runner.run(NAME)


def test_aiming_needs_the_operator_and_prepare_confirms(runner, service, motions):
    target = FACE
    result(runner.connect_and_check())
    seen = [target, target + [0.01, 0, 0], target + [0.3, 0, 0]]
    plan = result(runner.aim(NAME, lambda s: face(s, seen.pop(0), "fpv")))
    assert runner.aimed is None  # shown first, used only after approval
    runner.use(plan)
    result(runner.move_to_start(NAME))
    result(runner.prepare(NAME))
    assert result(runner.run(NAME))["execution"]["people"]["source"] == "fpv"
    result(runner.move_to_start(NAME))
    with pytest.raises(MotionStopped, match="moved"):
        result(runner.prepare(NAME))
    assert runner.state is RunnerState.IDLE  # the robot is fine
    result(runner.load(NAME))
    assert runner.aimed is None


def test_an_observation_that_fails_is_not_a_robot_fault(runner):
    def nobody(service):
        raise ObservationError("nobody was found")

    result(runner.connect_and_check())
    with pytest.raises(MotionStopped, match="nobody"):
        result(runner.aim(NAME, nobody))
    assert runner.state is RunnerState.IDLE


def test_a_lost_connection_stays_a_fault(runner, service):
    result(runner.connect_and_check())
    result(runner.move_to_start(NAME))
    service._session.error = ExecutionError("the driver stopped")
    with pytest.raises(ExecutionError):
        result(runner.run(NAME))
    service._session.q = None
    runner.clear_fault()
    assert runner.state is RunnerState.FAULT and "restart" in runner.fault_reason
    service._session.q = np.zeros(6)
    runner.clear_fault()
    assert runner.state is RunnerState.IDLE


def test_camera_to_plan_with_a_perfect_detector(runner, service):
    """Frames -> landmarks -> people -> plan, with the arm's real camera pose."""
    result(runner.connect_and_check())
    result(runner.move_to_start(NAME))
    view, (position, rotation) = service.camera.preview, service.camera_pose()
    marks = {"nose": FACE, "head_top": FACE + [0, 0, 0.02]}

    class Detector:
        def observe(self, image, timestamp):
            found = []
            for name, point in marks.items():
                uv = view.project((point - position) @ rotation, 0.0)
                pixel = uv * [view.width, view.height]
                found.append(LandmarkObservation(name, pixel, 0.9))
            return (PersonObservation("3", tuple(found), timestamp),)

    hub, stop = FrameHub("fpv", view.mode, 0.0), threading.Event()

    def film(shape):
        while not stop.wait(0.005):
            hub.publish(np.zeros((*shape, 3), np.uint8))

    for shape, works in (((view.height, view.width), True), ((480, 640), False)):
        stop.clear()
        camera = threading.Thread(target=film, args=(shape,))
        camera.start()
        try:
            future = runner.aim(NAME, CameraObserver(hub, Detector))
            if works:
                people = result(future).people.people
                assert people[0].landmarks["nose"][0] == pytest.approx(FACE, abs=1e-3)
            else:
                with pytest.raises(MotionStopped, match="calibrated mode"):
                    result(future)
        finally:
            stop.set()
            camera.join()


def test_backend_is_chosen_at_startup():
    assert RobotSettings().backend == "lua"
    with pytest.raises(ValueError):
        RobotSettings(backend="moveit")
    with pytest.raises(ValueError):
        RobotSettings(backend="ros", deployment="192.168.58.2")
