"""The TPV camera in the livestream window: the single-camera guarantee
(Phase 5) and the TPV controls, previews and pre-roll (Phase 6).

The real LivestreamApp runs with a fake FPV controller (the robot tests' one)
and a *real* TpvWorker thread driving a fake TPV camera that can hang or fail.
Whatever the TPV camera does, the FPV recording, download and manifest must
go exactly as in an FPV-only take. Needs a display; skipped without one.
"""

from __future__ import annotations

import dataclasses
import json
import time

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


class FakeReader:
    def __init__(self, port):
        self.port = port
        self.started = self.stopped = False

    def start(self):
        self.started = True

    def stop(self):
        self.stopped = True

    def latest_frame(self):
        return None


@pytest.fixture
def readers(monkeypatch):
    made: list[FakeReader] = []

    def make(port):
        made.append(FakeReader(port))
        return made[-1]

    monkeypatch.setattr(l, "PreviewReader", make)
    return made


@pytest.fixture
def make_app(root, tmp_path, monkeypatch, readers):  # noqa: F811
    apps = []

    def build(*, tpv=True, camera=None, deadlines=None, preroll_max_s=None):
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
            if preroll_max_s is not None:
                config = dataclasses.replace(config, preroll_max_s=preroll_max_s)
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


# -- Phase 6: previews and the TPV row ---------------------------------------------


def running_readers(readers, port):
    return [r for r in readers if r.port == port and r.started and not r.stopped]


def placed(pane):
    return pane.frame.winfo_manager() == "place"


def test_fpv_only_window_has_one_full_pane_and_no_tpv_controls(make_app):
    ui, *_ = make_app(tpv=False)
    assert ui.tpv_pane is None and ui.preroll_button is None
    assert ui.tpv_button is None
    info = ui.fpv_pane.frame.place_info()
    assert (info["relwidth"], info["relheight"]) == ("1", "1")
    assert not ui.fpv_pane.show_caption


def test_tpv_row_shows_the_connected_camera_and_starts_its_preview(make_app, readers):
    ui, *_ = make_app()
    wait_for(ui, lambda: tpv_state(ui) is S.IDLE)
    assert ui.tpv_status.get() == "TPV HERO13 …123 ready"
    assert str(ui.tpv_button.cget("state")) == "disabled"  # nothing to reconnect
    assert str(ui.preroll_button.cget("state")) == "normal"
    assert placed(ui.fpv_pane) and placed(ui.tpv_pane)
    assert ui.fpv_pane.show_caption and ui.tpv_pane.show_caption
    assert running_readers(readers, 8556)
    assert running_readers(readers, 8554)


def test_preview_toggle_stops_the_stream_hides_the_pane_and_is_saved(
    make_app, readers, tmp_path
):
    ui, _, camera, _ = make_app()
    wait_for(ui, lambda: tpv_state(ui) is S.IDLE)
    ui.tpv_preview_var.set(False)
    ui._on_tpv_preview_toggle()
    wait_for(ui, lambda: "preview:False" in camera.calls)
    assert not placed(ui.tpv_pane)
    assert ui.fpv_pane.frame.place_info()["relwidth"] == "1"
    assert not running_readers(readers, 8556)
    saved = json.loads((tmp_path / "config.json").read_text())
    assert saved["tpv_camera"]["preview"] is False
    wait_for(ui, lambda: ui.tpv.tpv.in_flight is None)
    ui.tpv_preview_var.set(True)
    ui._on_tpv_preview_toggle()
    wait_for(ui, lambda: "preview:True" in camera.calls)
    wait_for(ui, lambda: ui.tpv.tpv.in_flight is None)
    assert placed(ui.tpv_pane) and running_readers(readers, 8556)


def test_reconnect_after_a_failed_connect(make_app):
    camera = FakeCamera()
    camera.fail["connect"] = RuntimeError("no camera at 172.21.123.51")
    ui, *_ = make_app(camera=camera)
    wait_for(ui, lambda: tpv_state(ui) is S.FAILED)
    assert "not available" in ui.tpv_status.get()
    assert ui.tpv_button.cget("text") == "Reconnect TPV"
    assert str(ui.tpv_button.cget("state")) == "normal"
    del camera.fail["connect"]
    ui.tpv_button.invoke()
    wait_for(ui, lambda: tpv_state(ui) is S.IDLE)


def test_reset_a_camera_that_stopped_answering(make_app):
    camera = FakeCamera()
    camera.gates["connect"].clear()
    ui, *_ = make_app(camera=camera)
    wait_for(ui, lambda: tpv_state(ui) is S.UNKNOWN)
    assert ui.tpv_button.cget("text") == "Reset TPV"
    assert str(ui.tpv_button.cget("state")) == "normal"
    ui.tpv_button.invoke()
    assert tpv_state(ui) is S.CONNECTING
    camera.gates["connect"].set()
    wait_for(ui, lambda: tpv_state(ui) is S.IDLE)


def test_tpv_pane_pauses_while_the_tpv_camera_records(make_app):
    ui, controller, *_ = make_app()
    wait_for(ui, lambda: tpv_state(ui) is S.IDLE)
    record(ui, controller)
    wait_for(ui, lambda: tpv_state(ui) is S.RECORDING)
    assert ui.tpv_pane.paused and ui.fpv_pane.paused
    assert str(ui.preroll_button.cget("state")) == "disabled"
    assert str(ui.tpv_button.cget("state")) == "disabled"
    stop(ui, controller)
    wait_for(ui, lambda: not ui.tpv.tpv.in_take)
    assert not ui.tpv_pane.paused and not ui.fpv_pane.paused


# -- Phase 6: pre-roll ---------------------------------------------------------------


def start_preroll(ui):
    wait_for(ui, lambda: tpv_state(ui) is S.IDLE)
    ui.preroll_button.invoke()
    wait_for(ui, lambda: tpv_state(ui) is S.RECORDING)
    assert ui.preroll_button.cget("text") == "Cancel pre-roll"
    assert str(ui.folder_entry.cget("state")) == "disabled"
    assert "pre-roll" in ui.tpv_status.get()


def test_preroll_then_start_records_one_take_with_the_tpv_lead(make_app):
    ui, controller, camera, log = make_app()
    start_preroll(ui)
    current = ui._takes.take
    assert current is not None and current.tpv.preroll
    record(ui, controller)  # joins the pre-roll take
    assert ui._takes.take is current
    assert ui.preroll_button.cget("text") == "Pre-roll start"
    assert str(ui.preroll_button.cget("state")) == "disabled"
    stop(ui, controller)
    original = finish_fpv_download(ui, controller, current)
    wait_for(ui, lambda: take.TPV not in current.pending)

    assert_fpv_take_is_normal(current, original, log)
    final = take.read_take(current.manifest_path)
    assert final.status is take.Status.COMPLETE
    assert final.tpv.preroll is True
    # Fake clocks: TPV start (1.0, 1.1), FPV start (10.0, 10.5).
    assert final.tpv.start.ok < 0  # before the FPV start
    assert final.tpv_offset_s() == pytest.approx(9.2)
    assert final.preroll_keep_s == 2.0
    assert final.tpv_trim_s() == pytest.approx(7.2)
    assert final.tpv.local_files[0].name.startswith(f"{current.stamp}_tpv_")


def test_cancel_preroll_discards_the_take(make_app, tmp_path):
    ui, controller, camera, _ = make_app()
    start_preroll(ui)
    ui.preroll_button.invoke()  # Cancel pre-roll
    wait_for(ui, lambda: not ui.tpv.tpv.in_take)
    assert ui._takes.take is None
    assert "cancelled" in ui.status.get()
    assert camera.downloaded == []
    assert not list(tmp_path.rglob("*_take.json"))
    assert ui.preroll_button.cget("text") == "Pre-roll start"
    assert str(ui.preroll_button.cget("state")) == "normal"
    assert str(ui.folder_entry.cget("state")) == "normal"


def test_forgotten_preroll_is_cancelled_after_preroll_max_s(make_app):
    ui, *_ = make_app(preroll_max_s=0.3)
    start_preroll(ui)
    wait_for(ui, lambda: not ui.tpv.tpv.in_take)
    assert ui._takes.take is None


def test_failed_fpv_start_keeps_the_preroll_running(make_app):
    ui, controller, *_ = make_app()
    start_preroll(ui)
    current = ui._takes.take
    ui._on_record()
    controller.resolve("start_recording", error=RuntimeError("camera busy"))
    pump(ui)
    assert ui._takes.take is current
    assert tpv_state(ui) is S.RECORDING
    assert ui.preroll_button.cget("text") == "Cancel pre-roll"
    record(ui, controller)  # a second try joins the same take
    assert ui._takes.take is current


def test_preroll_needs_a_valid_folder(make_app):
    ui, controller, camera, _ = make_app()
    wait_for(ui, lambda: tpv_state(ui) is S.IDLE)
    ui.folder.set("a/b")
    ui.preroll_button.invoke()
    pump(ui)
    assert tpv_state(ui) is S.IDLE
    assert ui._takes.take is None
    assert "start" not in camera.calls


def test_preroll_is_disabled_while_the_fpv_take_downloads(make_app):
    ui, controller, *_ = make_app()
    wait_for(ui, lambda: tpv_state(ui) is S.IDLE)
    record(ui, controller)
    stop(ui, controller)  # FPV download pending
    wait_for(ui, lambda: not ui.tpv.tpv.in_take)
    assert str(ui.preroll_button.cget("state")) == "disabled"


def test_preview_toggle_hides_an_unavailable_tpv_camera_for_the_next_connect(
    make_app, tmp_path
):
    camera = FakeCamera()
    camera.fail["connect"] = RuntimeError("no camera")
    ui, *_ = make_app(camera=camera)
    wait_for(ui, lambda: tpv_state(ui) is S.FAILED)
    assert str(ui._tpv_preview_checkbutton.cget("state")) == "normal"
    ui.tpv_preview_var.set(False)
    ui._on_tpv_preview_toggle()
    assert not placed(ui.tpv_pane)
    assert ui.tpv.preview_wanted is False
    assert json.loads((tmp_path / "config.json").read_text())["tpv_camera"] == {
        "preview": False
    }
    del camera.fail["connect"]
    ui.tpv_button.invoke()
    wait_for(ui, lambda: tpv_state(ui) is S.IDLE)
    assert camera.preview_wanted is False  # the new connect keeps it off


def test_tpv_stop_without_answer_is_recorded_as_unknown(make_app):
    camera = FakeCamera()
    ui, controller, _, log = make_app(camera=camera)
    wait_for(ui, lambda: tpv_state(ui) is S.IDLE)
    record(ui, controller)
    wait_for(ui, lambda: tpv_state(ui) is S.RECORDING)
    camera.gates["stop"].clear()  # the link is gone: no answer
    current = ui._takes.take
    stop(ui, controller)
    original = finish_fpv_download(ui, controller, current)
    wait_for(ui, lambda: take.TPV not in current.pending)
    assert_fpv_take_is_normal(current, original, log)
    final = take.read_take(current.manifest_path)
    assert final.tpv.outcome is take.Outcome.UNKNOWN
    assert "no answer" in final.tpv.stop_error
    assert final.status is take.Status.INCOMPLETE
    camera.gates["stop"].set()  # the late answer corrects the manifest
    wait_for(ui, lambda: take.read_take(current.manifest_path).tpv.stop is not None)
    late = take.read_take(current.manifest_path)
    assert late.tpv.outcome is take.Outcome.RECORDED and late.tpv.stop_error is None
