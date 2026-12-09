"""TpvWorker: its own thread and loop, ordered commands, reporting deadlines that
never cancel, late results, abandon and a bounded close."""

import asyncio
import queue
import threading
import time
from pathlib import Path

import pytest

from sw.camera.take import ShutterTimes
from sw.camera.tpv_state import Cmd, Ev
from sw.camera.tpv_worker import Deadlines, Kind, Report, TpvWorker

WAIT_S = 3.0


class FakeCamera:
    """Each command waits on its gate (set = answer at once) and may fail."""

    def __init__(self):
        self.clock = None
        self.gates = {name: threading.Event() for name in ("connect", "start", "stop")}
        for gate in self.gates.values():
            gate.set()
        self.fail: dict[str, Exception] = {}
        self.calls: list[str] = []
        self.on_connection_lost = None
        self.closed = threading.Event()
        self.close_gate = threading.Event()
        self.close_gate.set()
        self.downloaded: list[str] = []
        self.block_loop = 0.0  # seconds a command blocks the whole loop (sync sleep)

    async def _wait(self, name):
        self.calls.append(name)
        if self.block_loop:
            time.sleep(self.block_loop)  # a misbehaving SDK call: wedges the loop
        while not self.gates[name].is_set():
            await asyncio.sleep(0.005)
        if name in self.fail:
            raise self.fail[name]

    async def connect(self, mode):
        await self._wait("connect")
        return "C3501234567123"

    async def start_shutter(self):
        await self._wait("start")
        return ShutterTimes(1.0, 1.1)

    async def stop_shutter(self):
        await self._wait("stop")
        return ShutterTimes(5.0, 5.2), ["100GOPRO/GX010001.MP4"]

    async def set_preview(self, enabled):
        self.calls.append(f"preview:{enabled}")

    async def download(self, camera_file, local_file):
        if camera_file in self.fail:
            raise self.fail[camera_file]
        self.downloaded.append(camera_file)

    async def close(self):
        while not self.close_gate.is_set():
            await asyncio.sleep(0.005)
        self.closed.set()


@pytest.fixture
def rig():
    reports: queue.Queue[Report] = queue.Queue()
    camera = FakeCamera()
    workers = []

    def make(deadlines=Deadlines(connect=5, start=0.2, stop=0.3, preview=1)):
        worker = TpvWorker(camera, reports.put, deadlines)
        workers.append(worker)
        return worker

    yield camera, reports, make
    for worker in workers:
        worker.abandon()


def next_report(reports, timeout=WAIT_S) -> Report:
    return reports.get(timeout=timeout)


def test_runs_on_its_own_thread_and_reports_results(rig):
    camera, reports, make = rig
    worker = make()
    assert worker.post(Cmd.CONNECT, None)
    r = next_report(reports)
    assert (r.kind, r.cmd, r.value, r.late) == (
        Kind.DONE, Cmd.CONNECT, "C3501234567123", False,
    )  # fmt: skip
    assert r.event().kind is Ev.DONE
    assert not worker.busy


def test_post_never_blocks_even_when_the_camera_hangs(rig):
    camera, reports, make = rig
    worker = make()
    camera.gates["start"].clear()
    began = time.monotonic()
    assert worker.post(Cmd.START)
    assert time.monotonic() - began < 0.05
    camera.gates["start"].set()
    assert next_report(reports).kind is Kind.DONE


def test_deadline_reports_unknown_and_the_late_result_still_arrives(rig):
    camera, reports, make = rig
    worker = make()
    camera.gates["start"].clear()
    worker.post(Cmd.START)
    r = next_report(reports)
    assert (r.kind, r.cmd) == (Kind.DEADLINE, Cmd.START)
    assert r.event().kind is Ev.DEADLINE
    assert worker.busy  # never cancelled: still running
    camera.gates["start"].set()
    late = next_report(reports)
    assert (late.kind, late.cmd, late.late) == (Kind.DONE, Cmd.START, True)
    assert late.value == ShutterTimes(1.0, 1.1)


def test_deadline_fires_even_if_the_tpv_loop_is_wedged(rig):
    camera, reports, make = rig
    worker = make()
    camera.block_loop = 0.6  # longer than the start deadline (0.2 s)
    began = time.monotonic()
    worker.post(Cmd.START)
    r = next_report(reports)
    assert r.kind is Kind.DEADLINE
    assert time.monotonic() - began < 0.5
    assert next_report(reports).late


def test_one_command_at_a_time_but_stop_queues_behind_start(rig):
    camera, reports, make = rig
    worker = make(Deadlines(start=5, stop=5))
    camera.gates["start"].clear()
    assert worker.post(Cmd.START)
    assert not worker.post(Cmd.PREVIEW, False)  # refused while START runs
    assert worker.post(Cmd.STOP)  # queued behind START
    assert not worker.post(Cmd.STOP)  # only one queued Stop
    camera.gates["start"].set()
    assert next_report(reports).cmd is Cmd.START
    r = next_report(reports)
    assert (r.kind, r.cmd) == (Kind.DONE, Cmd.STOP)
    assert r.value == (ShutterTimes(5.0, 5.2), ["100GOPRO/GX010001.MP4"])
    assert camera.calls == ["start", "stop"]


def test_queued_stop_deadline_counts_from_when_it_was_posted(rig):
    camera, reports, make = rig
    worker = make(Deadlines(start=5, stop=0.2))
    camera.gates["start"].clear()
    worker.post(Cmd.START)
    worker.post(Cmd.STOP)
    r = next_report(reports)
    assert (r.kind, r.cmd) == (Kind.DEADLINE, Cmd.STOP)  # START never answered
    camera.gates["start"].set()
    assert next_report(reports).cmd is Cmd.START
    assert next_report(reports).cmd is Cmd.STOP


def test_failures_are_reported_with_the_reason(rig):
    camera, reports, make = rig
    worker = make()
    camera.fail["start"] = RuntimeError("SD card full")
    worker.post(Cmd.START)
    r = next_report(reports)
    assert (r.kind, r.cmd, r.error) == (Kind.FAILED, Cmd.START, "SD card full")
    assert r.event().arg == (Cmd.START, "SD card full")
    assert worker.post(Cmd.PREVIEW, True)  # the slot is free again
    assert next_report(reports).value is True


def test_download_has_no_deadline_and_reports_partial_progress(rig, tmp_path):
    camera, reports, make = rig
    worker = make()
    camera.fail["b.MP4"] = OSError("cable pulled")
    files = [(name, tmp_path / name) for name in ("a.MP4", "b.MP4", "c.MP4")]
    worker.post(Cmd.DOWNLOAD, files)
    r = next_report(reports)
    assert (r.kind, r.cmd, r.value) == (Kind.FAILED, Cmd.DOWNLOAD, ["a.MP4"])
    assert r.error == "cable pulled"


def test_download_success_lists_every_file(rig, tmp_path):
    camera, reports, make = rig
    worker = make()
    worker.post(Cmd.DOWNLOAD, [("a.MP4", Path(tmp_path / "a.mp4"))])
    assert next_report(reports).value == ["a.MP4"]


def test_abandon_silences_a_stuck_worker(rig):
    camera, reports, make = rig
    worker = make(Deadlines(start=0.1))
    camera.gates["start"].clear()
    worker.post(Cmd.START)
    worker.abandon()
    assert not worker.post(Cmd.STOP)
    camera.gates["start"].set()
    with pytest.raises(queue.Empty):
        reports.get(timeout=0.4)  # neither the deadline nor the late result


def test_connection_lost_is_reported(rig):
    camera, reports, make = rig
    make()
    camera.on_connection_lost("no answer from the camera")
    r = next_report(reports)
    assert r.kind is Kind.LOST
    assert r.event().kind is Ev.CONNECTION_LOST


def test_close_closes_the_camera_and_ends_the_thread(rig):
    camera, reports, make = rig
    worker = make()
    worker.close(timeout_s=2)
    assert camera.closed.is_set()
    assert not worker.post(Cmd.START)


def test_close_is_bounded_when_the_camera_never_closes(rig):
    camera, reports, make = rig
    worker = make()
    camera.close_gate.clear()
    began = time.monotonic()
    worker.close(timeout_s=0.3)
    assert time.monotonic() - began < 2.0
    camera.close_gate.set()
