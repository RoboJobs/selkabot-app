"""The TPV camera in the livestream window (Phase 5): the single-camera guarantee.

The real LivestreamApp runs with a fake FPV controller (the robot tests' one)
and a *real* TpvWorker thread driving a fake TPV camera that can hang or fail.
Whatever the TPV camera does, the FPV recording, download and manifest must
go exactly as in an FPV-only take. Needs a display; skipped without one.
"""

from __future__ import annotations

import dataclasses
import time
from types import SimpleNamespace

import pytest

from sw import livestream as l
from sw.camera import take, tpv_coordinator
from sw.camera.rig_config import Overrides, load_rig_config
from sw.camera.tpv_state import TpvState
from sw.camera.tpv_worker import Deadlines
from sw.robot.schema import RobotSettings
from sw.tests.test_livestream_robot import FakeController, pump, root  # noqa: F401
from sw.tests.test_tpv_worker import FakeCamera

pytestmark = pytest.mark.gui

S = TpvState
TPV_FILE = "100GOPRO/GX010001.MP4"  # FakeCamera.stop_shutter's new file
FPV_FILE = "GX010002.MP4"


@pytest.fixture
def make_app(root, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr(
        l,
        "PreviewReader",
        lambda *a, **k: SimpleNamespace(
            start=lambda: None, stop=lambda: None, latest_frame=lambda: None
        ),
    )
    apps = []

    def build(*, tpv=True, camera=None, deadlines=None):
        camera = camera or FakeCamera()
        monkeypatch.setattr(tpv_coordinator, "GoProCamera", lambda spec: camera)
        config = None
        if tpv:
            config = load_rig_config({}, Overrides(tpv_serial="123")).tpv
            config = dataclasses.replace(
                config,
                deadlines=deadlines
                or Deadlines(connect=0.3, start=0.3, stop=0.3, preview=0.3),
            )
        log: list = []
        controller = FakeController(tmp_path, log)
        ui = l.LivestreamApp(
            root,
            controller,
            upload=False,
            folder="default",
            image="",
            fadein_image="",
            fadeout_image="",
            config_file=tmp_path / "config.json",
            robot_settings=RobotSettings(pre_roll_s=0.0, post_roll_s=0.0),
            tpv=config,
            preroll_keep_s=2.0,
        )
        ui.postprocessor.submit = lambda clip: None  # no watermarking here
        apps.append(ui)
        controller.resolve("connect", "GP-TEST")
        pump(ui)
        return ui, controller, camera, log

    yield build
    for ui in apps:
        if ui.tpv is not None:
            ui.tpv.close(timeout_s=0.5)
        ui.postprocessor.stop()


def wait_for(ui, condition, timeout=3.0):
    """Pump the app until `condition()` holds (TPV results come from a thread)."""
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        pump(ui, 1)
        if condition():
            return
        time.sleep(0.01)
    raise AssertionError("condition not reached")


def tpv_state(ui):
    return ui.tpv.tpv.state


def record(ui, controller):
    """Start: the FPV start must be pending at once, whatever the TPV does."""
    ui._on_record()
    assert "start_recording" in controller.pending
    controller.resolve("start_recording", (10.0, 10.5))
    pump(ui)


def stop(ui, controller):
    ui._on_record()
    controller.resolve(
        "stop_recording",
        l.StoppedRecording([FPV_FILE], take.ShutterTimes(20.0, 20.4)),
    )
    pump(ui)


def finish_fpv_download(ui, controller, current):
    original = current.clip_dir / f"{current.stamp}_fpv_GX010002_original.mp4"
    clip = l.Clip(original, original, original, "k", [], None, None)
    controller.resolve("download", [clip])
    pump(ui)
    return original


def fpv_calls(log):
    return [name for _, name in log]


def run_fpv_take(ui, controller):
    record(ui, controller)
    current = ui._takes.take
    stop(ui, controller)
    original = finish_fpv_download(ui, controller, current)
    return current, original


def assert_fpv_take_is_normal(current, original, log):
    assert fpv_calls(log) == [
        "connect",
        "start_recording",
        "stop_recording",
        "download",
    ]
    assert current.fpv.outcome is take.Outcome.RECORDED
    assert current.fpv.local_files == [original]
    assert take.FPV not in current.pending


# -- no TPV camera ------------------------------------------------------------


def test_without_tpv_config_the_app_is_fpv_only(make_app):
    ui, controller, camera, log = make_app(tpv=False)
    assert ui.tpv is None
    current, original = run_fpv_take(ui, controller)
    assert_fpv_take_is_normal(current, original, log)
    final = take.read_take(current.manifest_path)
    assert final.tpv is None
    assert final.status is take.Status.COMPLETE
    assert final.preroll_keep_s == 2.0
    assert camera.calls == []


# -- the single-camera guarantee ------------------------------------------------


def test_tpv_that_never_connects_never_blocks_fpv(make_app):
    camera = FakeCamera()
    camera.gates["connect"].clear()
    ui, controller, _, log = make_app(camera=camera)
    wait_for(ui, lambda: tpv_state(ui) is S.UNKNOWN)
    current, original = run_fpv_take(ui, controller)
    assert_fpv_take_is_normal(current, original, log)
    final = take.read_take(current.manifest_path)
    assert final.tpv is None  # not usable: an FPV-only take
    assert final.status is take.Status.COMPLETE
    camera.gates["connect"].set()


def test_tpv_connect_failure_never_blocks_fpv(make_app):
    camera = FakeCamera()
    camera.fail["connect"] = RuntimeError("no camera at 172.21.123.51")
    ui, controller, _, log = make_app(camera=camera)
    wait_for(ui, lambda: tpv_state(ui) is S.FAILED)
    current, original = run_fpv_take(ui, controller)
    assert_fpv_take_is_normal(current, original, log)
    assert take.read_take(current.manifest_path).status is take.Status.COMPLETE


def test_tpv_start_that_never_returns_never_blocks_fpv(make_app):
    camera = FakeCamera()
    ui, controller, _, log = make_app(camera=camera)
    wait_for(ui, lambda: tpv_state(ui) is S.IDLE)
    camera.gates["start"].clear()
    record(ui, controller)
    current = ui._takes.take
    wait_for(ui, lambda: tpv_state(ui) is S.UNKNOWN)
    assert "TPV state unknown" in l.fpv_suffix(ui.tpv.tpv)
    stop(ui, controller)  # Stop queues behind the stuck Start
    wait_for(ui, lambda: not ui.tpv.tpv.in_take)  # the stop deadline settles it
    original = finish_fpv_download(ui, controller, current)
    assert_fpv_take_is_normal(current, original, log)
    final = take.read_take(current.manifest_path)
    assert final.fpv.complete
    assert final.tpv.outcome is take.Outcome.UNKNOWN
    assert final.status is take.Status.INCOMPLETE
    camera.gates["start"].set()


def test_tpv_stop_failure_never_blocks_fpv(make_app):
    camera = FakeCamera()
    ui, controller, _, log = make_app(camera=camera)
    wait_for(ui, lambda: tpv_state(ui) is S.IDLE)
    camera.fail["stop"] = RuntimeError("busy encoding")
    record(ui, controller)
    wait_for(ui, lambda: tpv_state(ui) is S.RECORDING)
    current = ui._takes.take
    stop(ui, controller)
    original = finish_fpv_download(ui, controller, current)
    wait_for(ui, lambda: not ui.tpv.tpv.in_take)
    assert_fpv_take_is_normal(current, original, log)
    final = take.read_take(current.manifest_path)
    assert final.tpv.stop_error == "busy encoding"
    assert final.tpv.outcome is take.Outcome.UNKNOWN
    assert final.status is take.Status.INCOMPLETE


def test_tpv_download_failure_keeps_fpv_files_and_manifest(make_app):
    camera = FakeCamera()
    camera.fail[TPV_FILE] = OSError("cable pulled")
    ui, controller, _, log = make_app(camera=camera)
    wait_for(ui, lambda: tpv_state(ui) is S.IDLE)
    current, original = run_fpv_take(ui, controller)
    wait_for(ui, lambda: take.TPV not in current.pending)
    assert_fpv_take_is_normal(current, original, log)
    final = take.read_take(current.manifest_path)
    assert final.fpv.complete
    assert final.tpv.download_error == "cable pulled"
    assert final.status is take.Status.INCOMPLETE


# -- a two-camera take ----------------------------------------------------------


def test_two_camera_take_downloads_tpv_after_fpv(make_app):
    camera = FakeCamera()
    ui, controller, _, log = make_app(camera=camera)
    wait_for(ui, lambda: tpv_state(ui) is S.IDLE)
    assert ui.tpv.serial == "C3501234567123"
    record(ui, controller)
    wait_for(ui, lambda: tpv_state(ui) is S.RECORDING)
    assert l.fpv_suffix(ui.tpv.tpv) == " · TPV recording"
    current = ui._takes.take
    assert current.tpv.serial == "C3501234567123"
    stop(ui, controller)
    wait_for(ui, lambda: not ui.tpv.tpv.in_take)
    assert camera.downloaded == []  # waits for the FPV download
    original = finish_fpv_download(ui, controller, current)
    wait_for(ui, lambda: take.TPV not in current.pending)
    assert camera.downloaded == [TPV_FILE]

    final = take.read_take(current.manifest_path)
    assert final.status is take.Status.COMPLETE
    assert final.fpv.local_files == [original]
    tpv_local = current.clip_dir / f"{current.stamp}_tpv_GX010001_original.mp4"
    assert final.tpv.local_files == [tpv_local]
    assert final.tpv.outcome is take.Outcome.RECORDED
    assert final.tpv.preroll is False
    assert final.tpv_offset_s() is not None
    assert tpv_state(ui) is S.IDLE


def test_next_take_can_start_while_the_tpv_download_runs(make_app):
    camera = FakeCamera()
    ui, controller, _, log = make_app(camera=camera)
    wait_for(ui, lambda: tpv_state(ui) is S.IDLE)
    first, _ = run_fpv_take(ui, controller)
    record(ui, controller)  # never blocked, whatever the TPV camera is doing
    assert ui._takes.take is not first


def test_closing_closes_the_tpv_camera_without_waiting_forever(make_app):
    camera = FakeCamera()
    ui, controller, _, _ = make_app(camera=camera)
    wait_for(ui, lambda: tpv_state(ui) is S.IDLE)
    camera.close_gate.clear()  # a camera that never closes
    began = time.monotonic()
    ui.tpv.close(timeout_s=0.3)
    assert time.monotonic() - began < 2.0
    camera.close_gate.set()
