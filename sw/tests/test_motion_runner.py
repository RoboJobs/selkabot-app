"""Tests for MotionRunner with FakeRobotClient. No hardware."""

from __future__ import annotations

import hashlib
import threading

import pytest

from sw.robot import motion_runner as mr
from sw.robot.fr5 import FR5, FairinoError
from sw.robot.schema import RobotSettings, motion_config_from_dict
from sw.tests.fakes.fake_robot import FakeRobotClient

START_JOINTS = [10.0, -90.0, 90.0, -90.0, -90.0, 0.0]
END_JOINTS = [40.0, -80.0, 80.0, -90.0, 2.0, 0.0]
START_POSE = [600.0, 0.0, 400.0, -90.0, 0.0, -90.0]


def _config(name="demo", data=b"lua program", **overrides):
    raw = {
        "name": name,
        "backend": "lua",
        "controller_file": f"/fruser/motion_{name}.lua",
        "md5": hashlib.md5(data).hexdigest(),
        "num_points": 6,
        "sample_period_ms": 8,
        "duration_s": 0.04,
        "design_duration_s": 0.04,
        "start_joints": START_JOINTS,
        "end_joints": END_JOINTS,
        "start_pose": START_POSE,
        "tool_id": 1,
        "approved_ovl": 100,
        "design_sha256": "a" * 64,
        "published_at": "2026-11-25T10:00:00",
    }
    raw.update(overrides)
    return motion_config_from_dict(raw) if "skip_check" not in raw else raw


@pytest.fixture
def client():
    c = FakeRobotClient()
    c.files["/fruser/motion_demo.lua"] = b"lua program"
    c.program_end_joints = list(END_JOINTS)
    return c


def _runner(client, motions=None, **kwargs):
    fr5 = FR5(client, "192.168.58.2")
    kwargs.setdefault("poll_s", 0.001)
    kwargs.setdefault("start_timeout_s", 0.05)
    kwargs.setdefault("watchdog_margin_s", 0.2)
    return mr.MotionRunner(
        lambda: fr5,
        RobotSettings(),
        motions if motions is not None else {"demo": _config()},
        **kwargs,
    )


@pytest.fixture
def runner(client):
    r = _runner(client)
    assert r.connect_and_check().result(timeout=5) == {"demo": None}
    yield r
    r.close()


def _calls(client, name):
    return [c for c in client.calls if c[0] == name]


# -- startup check ---------------------------------------------------------------


def test_each_startup_problem_disables_only_that_motion(client):
    client.files["/fruser/motion_wrong.lua"] = b"something else"
    motions = {
        "demo": _config(),
        "missing": _config("missing"),
        "wrong": _config("wrong"),
    }
    r = _runner(client, motions)
    try:
        reasons = r.connect_and_check().result(timeout=5)
    finally:
        r.close()
    assert reasons == {
        "demo": None,
        "missing": "file missing on controller",
        "wrong": "md5 mismatch",
    }
    assert set(r.disabled) == {"missing", "wrong"}


def test_hash_query_failure_is_reported_with_its_code(client):
    client.errors["ComputeFileMD5"] = -4
    r = _runner(client)
    try:
        reasons = r.connect_and_check().result(timeout=5)
    finally:
        r.close()
    assert reasons == {"demo": "hash query failed (code -4)"}


def test_startup_sets_the_safe_default_speed(runner, client):
    assert client.speeds[-1] == RobotSettings().safe_default_speed_pct


def test_disabled_or_unknown_motions_raise_value_error(client):
    r = _runner(client, {"missing": _config("missing")})
    try:
        r.connect_and_check().result(timeout=5)
        with pytest.raises(ValueError, match="disabled"):
            r.load("missing")
        with pytest.raises(ValueError, match="unknown"):
            r.run("nope")
    finally:
        r.close()


# -- load, move to start, at_start ------------------------------------------------


def test_load_checks_the_program_and_loads_it_without_moving(runner, client):
    runner.load("demo").result(timeout=5)
    assert client.programs_loaded == ["/fruser/motion_demo.lua"]
    assert not _calls(client, "MoveJ") and not _calls(client, "ProgramRun")


def test_load_of_a_changed_program_fails_and_disables_the_motion(runner, client):
    client.files["/fruser/motion_demo.lua"] = b"changed on the controller"
    with pytest.raises(mr.MotionError, match="md5 mismatch"):
        runner.load("demo").result(timeout=5)
    assert "demo" in runner.disabled
    assert client.programs_loaded == []


def test_move_to_start_at_25_percent_then_restores_the_speed(
    runner, client, monkeypatch
):
    monkeypatch.setattr("sw.robot.fr5.time.sleep", lambda s: None)  # ensure_auto
    client.robot_state_pkg.robot_mode = 0
    runner.move_to_start("demo").result(timeout=5)
    (move,) = _calls(client, "MoveJ")
    assert move[1] == (START_JOINTS, 1, 0)
    # global speed carries the 25%, MoveJ itself runs at 100% (speeds multiply)
    assert move[2] == {"vel": 100, "blendT": 0.0}  # non-blocking
    assert client.speeds[-2:] == [25, 10]  # set for the move, then safe default
    assert runner.at_start("demo") == (True, 0.0)


def test_move_to_start_skips_when_already_there(runner, client):
    client.robot_state_pkg.jt_cur_pos = list(START_JOINTS)
    runner.move_to_start("demo").result(timeout=5)
    assert not _calls(client, "MoveJ")


def test_at_start_uses_the_tolerance_and_reports_the_error(runner, client):
    tol = RobotSettings().start_tolerance_deg
    client.robot_state_pkg.jt_cur_pos = [START_JOINTS[0] + tol * 0.9, *START_JOINTS[1:]]
    ok, err = runner.at_start("demo")
    assert ok and err == pytest.approx(tol * 0.9)
    client.robot_state_pkg.jt_cur_pos = [START_JOINTS[0] + tol * 1.1, *START_JOINTS[1:]]
    assert runner.at_start("demo")[0] is False


# -- run ---------------------------------------------------------------------------


@pytest.fixture
def auto(client, monkeypatch):
    monkeypatch.setattr("sw.robot.fr5.time.sleep", lambda s: None)
    client.robot_state_pkg.robot_mode = 0


def test_run_plays_the_program_until_it_ends_at_the_last_row(runner, client, auto):
    speeds_before = list(client.speeds)
    runner.run("demo").result(timeout=5)
    assert client.programs_loaded == ["/fruser/motion_demo.lua"]
    assert client.program_runs == 1
    assert client.speeds == speeds_before  # the speed is baked into the program
    assert not _calls(client, "MoveTPD")
    assert runner.state is mr.RunnerState.IDLE


def test_run_after_prepare_only_sends_program_run(runner, client, auto, monkeypatch):
    timing = runner.prepare("demo").result(timeout=5)
    assert timing["start"] <= timing["auto"] <= timing["loaded"]
    assert client.programs_loaded == ["/fruser/motion_demo.lua"]
    modes = len(_calls(client, "Mode"))
    result = runner.run("demo").result(timeout=5)
    assert client.programs_loaded == ["/fruser/motion_demo.lua"]  # not reloaded
    assert len(_calls(client, "Mode")) == modes  # no ensure_auto
    assert client.program_runs == 1
    assert result["run_sent"] <= result["run_returned"] <= result["running"]
    # The prepare is used once: the next run prepares again.
    runner.run("demo").result(timeout=5)
    assert len(client.programs_loaded) == 2


def test_an_old_prepare_is_redone(runner, client, auto, monkeypatch):
    runner.prepare("demo").result(timeout=5)
    monkeypatch.setattr(mr, "PREPARED_TTL_S", 0.0)
    runner.run("demo").result(timeout=5)
    assert len(client.programs_loaded) == 2


def test_run_fails_when_the_program_never_starts(runner, client, auto):
    client.program_run_script = [1]
    with pytest.raises(mr.MotionError, match="did not start"):
        runner.run("demo").result(timeout=5)
    assert runner.state is mr.RunnerState.FAULT


def test_run_fails_when_the_program_ends_away_from_the_last_row(
    runner, client, auto, monkeypatch
):
    monkeypatch.setattr(mr, "END_WAIT_S", 0.05)
    client.program_end_joints = [0.0] * 6
    with pytest.raises(mr.MotionError, match="away from the motion's end"):
        runner.run("demo").result(timeout=5)


def test_run_raises_and_stops_on_a_robot_error(runner, client, auto):
    client.program_run_script = [2]
    client.robot_state_pkg.main_code = 5
    with pytest.raises(FairinoError):
        runner.run("demo").result(timeout=5)
    assert _calls(client, "ProgramStop") and _calls(client, "StopMotion")


def test_watchdog_stops_a_program_that_never_finishes(runner, client, auto):
    client.program_run_script = [2]  # starts, never completes
    with pytest.raises(mr.MotionTimeout):
        runner.run("demo").result(timeout=10)
    assert _calls(client, "ProgramStop") and _calls(client, "StopMotion")


def test_a_fault_blocks_motions_until_cleared(runner, client, auto):
    client.program_run_script = [1]
    with pytest.raises(mr.MotionError):
        runner.run("demo").result(timeout=5)
    with pytest.raises(mr.MotionError, match="fault"):
        runner.run("demo")
    runner.clear_fault()
    client.program_run_script = [2, 2, 1]
    runner.run("demo").result(timeout=5)


def test_stop_during_a_run_ends_it_without_a_fault(runner, client, auto):
    client.program_run_script = [2]
    future = runner.run("demo")
    threading.Timer(0.05, runner.stop).start()
    with pytest.raises(mr.MotionStopped):
        future.result(timeout=5)
    assert runner.state is mr.RunnerState.IDLE
    assert _calls(client, "ProgramStop")


# -- stop and close ---------------------------------------------------------------


def test_stop_never_raises_and_is_idempotent(runner, client, monkeypatch):
    monkeypatch.setattr(mr, "STOP_RETRY_S", 0.0)
    assert runner.stop() is True and runner.stop() is True
    client.errors["StopMotion"] = -1
    assert runner.stop() is False  # all attempts failed, still no exception
    assert len(_calls(client, "StopMotion")) == 2 + mr.STOP_ATTEMPTS


def test_stop_uses_a_fresh_connection_when_an_rpc_blocks(client, auto, monkeypatch):
    monkeypatch.setattr(mr, "STOP_LOCK_TIMEOUT_S", 0.05)
    gate = threading.Event()
    client.program_run_block = gate
    r = _runner(client, watchdog_margin_s=0.3)
    try:
        r.connect_and_check().result(timeout=5)
        future = r.run("demo")
        threading.Timer(0.1, r.stop).start()
        threading.Timer(0.5, gate.set).start()
        with pytest.raises(mr.MotionError):
            future.result(timeout=10)
        assert _calls(client, "StopMotion")  # sent while ProgramRun was blocked
    finally:
        gate.set()
        r.close()


def test_close_during_a_run_stops_and_rejects_new_jobs(client, auto):
    client.program_run_script = [2]
    r = _runner(client, watchdog_margin_s=5.0)
    r.connect_and_check().result(timeout=5)
    future = r.run("demo")
    closer = threading.Timer(0.05, r.close)
    closer.start()
    with pytest.raises((mr.MotionError, mr.RunnerClosed)):
        future.result(timeout=5)
    closer.join(timeout=5)
    assert _calls(client, "StopMotion")
    with pytest.raises(mr.RunnerClosed):
        r.run("demo")
    r.close()  # idempotent
    assert r.state is mr.RunnerState.CLOSED and client.closed


def test_portrait_motion_checks_and_runs_like_a_landscape_one(client, monkeypatch):
    monkeypatch.setattr("sw.robot.fr5.time.sleep", lambda s: None)
    client.robot_state_pkg.robot_mode = 0
    r = _runner(client, {"demo": _config(format="portrait")})
    try:
        assert r.connect_and_check().result(timeout=5) == {"demo": None}
        r.move_to_start("demo").result(timeout=5)
        r.run("demo").result(timeout=5)
    finally:
        r.close()
    assert client.move_j_calls[-1][1] == 1  # same camera tool
    assert client.program_runs == 1
