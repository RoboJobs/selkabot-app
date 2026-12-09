"""TpvCoordinator: carries out tpv_state actions on a worker, ignores reports
from abandoned workers, and never lets the state wait on a refused command."""

from pathlib import Path

import pytest

from sw.camera.rig_config import Overrides, load_rig_config
from sw.camera.take import ShutterTimes
from sw.camera.tpv_coordinator import TpvCoordinator
from sw.camera.tpv_state import Cmd, Ev, TpvState
from sw.camera.tpv_worker import Kind, Report

S = TpvState


class FakeWorker:
    def __init__(self, camera, report, deadlines):
        self.camera = camera
        self.report = report
        self.deadlines = deadlines
        self.posts: list[tuple[Cmd, object]] = []
        self.accept = True
        self.abandoned = False
        self.closed = False

    def post(self, cmd, arg=None):
        if self.accept:
            self.posts.append((cmd, arg))
        return self.accept

    def abandon(self):
        self.abandoned = True

    def close(self, timeout_s):
        self.closed = True


class Rig:
    def __init__(self, config):
        self.queue: list = []
        self.timers: dict[int, tuple[float, object]] = {}
        self.reports: list[Report] = []
        self.settled: list[bool] = []
        self.changes = 0
        self.workers: list[FakeWorker] = []

        def factory(camera, report, deadlines):
            worker = FakeWorker(camera, report, deadlines)
            self.workers.append(worker)
            return worker

        def schedule(seconds, fn):
            handle = len(self.timers) + 1
            self.timers[handle] = (seconds, fn)
            return handle

        self.coord = TpvCoordinator(
            config,
            post=self.queue.append,
            schedule=schedule,
            cancel=lambda h: self.timers.pop(h, None),
            on_report=self.reports.append,
            on_settled=self.settled.append,
            on_change=self._changed,
            worker_factory=factory,
        )

    def _changed(self):
        self.changes += 1

    @property
    def worker(self) -> FakeWorker:
        return self.workers[-1]

    def drain(self):
        while self.queue:
            self.queue.pop(0)()

    def answer(self, kind, cmd=None, value=None, error=None, worker=None):
        (worker or self.worker).report(Report(kind, cmd, value, error))
        self.drain()


@pytest.fixture
def rig():
    config = load_rig_config({}, Overrides(tpv_serial="123")).tpv
    assert config is not None
    return Rig(config)


def connected(rig):
    rig.coord.start()
    rig.answer(Kind.DONE, Cmd.CONNECT, "C3501234567123")
    assert rig.coord.tpv.state is S.IDLE
    return rig


def test_start_connects_a_fresh_worker_with_the_configured_mode(rig):
    rig.coord.start()
    assert rig.coord.tpv.state is S.CONNECTING
    assert rig.worker.posts == [(Cmd.CONNECT, rig.coord.config.video_mode)]
    assert rig.worker.deadlines is rig.coord.config.deadlines
    rig.answer(Kind.DONE, Cmd.CONNECT, "C3501234567123")
    assert rig.coord.serial == "C3501234567123"
    assert rig.coord.name == "TPV HERO13 …123"
    assert rig.coord.status_text() == "TPV HERO13 …123 ready"
    assert rig.changes >= 2


def test_reports_reach_the_app_before_the_state_changes(rig):
    connected(rig)
    seen = []
    rig.coord._on_report = lambda r: seen.append((r.cmd, rig.coord.tpv.state))
    rig.coord.event(Ev.FPV_START_REQUESTED)
    rig.answer(Kind.DONE, Cmd.START, ShutterTimes(1, 2))
    assert seen == [(Cmd.START, S.STARTING)]
    assert rig.coord.tpv.state is S.RECORDING


def test_fpv_take_start_stop_settles(rig):
    connected(rig)
    rig.coord.event(Ev.FPV_START_REQUESTED)
    assert rig.worker.posts[-1] == (Cmd.START, None)
    rig.coord.event(Ev.FPV_STARTED)
    rig.answer(Kind.DONE, Cmd.START, ShutterTimes(1, 2))
    rig.coord.event(Ev.FPV_STOPPED)
    assert rig.worker.posts[-1] == (Cmd.STOP, None)
    rig.answer(Kind.DONE, Cmd.STOP, (ShutterTimes(5, 6), ["GX01.MP4"]))
    assert rig.settled == [False]
    assert rig.coord.tpv.state is S.IDLE


def test_refused_command_is_reported_as_a_failure(rig):
    connected(rig)
    rig.worker.accept = False
    rig.coord.event(Ev.FPV_START_REQUESTED)
    assert rig.coord.tpv.state is S.STARTING
    rig.drain()
    assert rig.reports[-1].kind is Kind.FAILED
    assert rig.reports[-1].error == "command refused"
    assert rig.coord.tpv.state is S.IDLE  # never stuck waiting


def test_reset_abandons_and_ignores_the_old_workers_reports(rig):
    rig.coord.start()
    old = rig.worker
    rig.answer(Kind.DEADLINE, Cmd.CONNECT, worker=old)
    assert rig.coord.tpv.state is S.UNKNOWN
    rig.coord.event(Ev.RESET_PRESSED)
    assert old.abandoned
    assert rig.worker is not old
    assert rig.coord.tpv.state is S.CONNECTING
    count = len(rig.reports)
    rig.answer(Kind.DONE, Cmd.CONNECT, "OLD", worker=old)  # late, from the old one
    assert len(rig.reports) == count
    assert rig.coord.serial is None
    rig.answer(Kind.DONE, Cmd.CONNECT, "C3501234567123")
    assert rig.coord.tpv.state is S.IDLE


def test_reconnect_after_failure_uses_a_new_worker(rig):
    rig.coord.start()
    rig.answer(Kind.FAILED, Cmd.CONNECT, error="no camera at 172.21.123.51")
    assert rig.coord.tpv.state is S.FAILED
    first = rig.worker
    rig.coord.event(Ev.RECONNECT_PRESSED)
    assert first.abandoned and rig.worker is not first
    assert rig.worker.posts[0][0] is Cmd.CONNECT


def test_preroll_timeout_is_scheduled_and_cancels_the_preroll(rig):
    connected(rig)
    rig.coord.event(Ev.PREROLL_PRESSED)
    ((handle, (seconds, fire)),) = rig.timers.items()
    assert seconds == rig.coord.config.preroll_max_s
    rig.answer(Kind.DONE, Cmd.START, ShutterTimes(1, 2))
    fire()
    assert rig.worker.posts[-1] == (Cmd.STOP, None)
    rig.answer(Kind.DONE, Cmd.STOP, (ShutterTimes(5, 6), ["GX01.MP4"]))
    assert rig.settled == [True]  # never joined by an FPV recording


def test_fpv_start_cancels_the_preroll_timer(rig):
    connected(rig)
    rig.coord.event(Ev.PREROLL_PRESSED)
    rig.coord.event(Ev.FPV_START_REQUESTED)
    rig.coord.event(Ev.FPV_STARTED)
    assert rig.timers == {}


def test_download_only_between_takes(rig, tmp_path):
    connected(rig)
    files = [("GX01.MP4", Path(tmp_path / "a.mp4"))]
    rig.coord.event(Ev.FPV_START_REQUESTED)
    assert not rig.coord.download(files)  # recording
    rig.answer(Kind.DONE, Cmd.START, ShutterTimes(1, 2))
    rig.coord.event(Ev.FPV_STOPPED)
    rig.answer(Kind.DONE, Cmd.STOP, (ShutterTimes(5, 6), ["GX01.MP4"]))
    assert rig.coord.download(files)
    assert rig.worker.posts[-1] == (Cmd.DOWNLOAD, files)
    assert rig.coord.tpv.state is S.DOWNLOADING


def test_preview_toggle_is_remembered_for_the_next_worker(rig):
    connected(rig)
    rig.coord.event(Ev.PREVIEW_REQUESTED, False)
    assert rig.worker.posts[-1] == (Cmd.PREVIEW, False)
    rig.answer(Kind.DONE, Cmd.PREVIEW, False)
    rig.answer(Kind.LOST, error="cable")
    rig.coord.event(Ev.RECONNECT_PRESSED)
    assert rig.worker.camera.preview_wanted is False


def test_close_closes_the_worker_and_silences_it(rig):
    connected(rig)
    worker = rig.worker
    rig.coord.close(timeout_s=1)
    assert worker.closed
    count = len(rig.reports)
    rig.answer(Kind.LOST, error="closing", worker=worker)
    assert len(rig.reports) == count
