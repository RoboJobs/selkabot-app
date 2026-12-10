"""Glue between the TPV state machine, its worker and the app.

Runs on the Tk thread only. It feeds `tpv_state.transition` with button
presses, FPV lifecycle events and worker reports, and carries out the actions
it returns: posting commands to the `TpvWorker`, (re)creating or abandoning the
worker, and the pre-roll timeout. It knows nothing about Tk: the app passes in
how to post to its event queue and how to schedule a timer, which keeps this
testable without a window.

The app hears back through three callbacks:
- `on_report(report)`: a worker result, before the state changes, so the app
  can record times, files and errors in the take first.
- `on_settled(discarded)`: the TPV part of the open take is done (or the take
  is to be discarded: a pre-roll never joined by an FPV recording).
- `on_change()`: the state changed; refresh the TPV controls and status.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from pathlib import Path
from typing import Any

from sw.camera.gopro_camera import GoProCamera
from sw.camera.rig_config import TpvConfig
from sw.camera.tpv_state import (
    Act,
    Action,
    Cmd,
    Ev,
    Event,
    Tpv,
    initial,
    status_text,
    transition,
)
from sw.camera.tpv_worker import Kind, Report, TpvWorker

logger = logging.getLogger(__name__)

WorkerFactory = Callable[[GoProCamera, Callable[[Report], None], Any], TpvWorker]


class TpvCoordinator:
    def __init__(
        self,
        config: TpvConfig,
        post: Callable[[Callable[[], None]], None],
        schedule: Callable[[float, Callable[[], None]], Any],
        cancel: Callable[[Any], None],
        *,
        on_report: Callable[[Report], None],
        on_settled: Callable[[bool], None],
        on_change: Callable[[], None] = lambda: None,
        worker_factory: WorkerFactory | None = None,
    ) -> None:
        self.config = config
        self._post = post
        self._schedule = schedule
        self._cancel = cancel
        self._on_report = on_report
        self._on_settled = on_settled
        self._on_change = on_change
        self._factory: WorkerFactory = worker_factory or (
            lambda camera, report, deadlines: TpvWorker(camera, report, deadlines)
        )
        self.tpv: Tpv = initial(False)[0]
        self.serial: str | None = None
        # How the TPV camera's clock was set at its last connect (ClockSync).
        self.clock: Any = None
        self.preview_wanted = config.spec.preview
        self._worker: TpvWorker | None = None
        self._generation = 0  # reports from an older worker are ignored
        self._preroll_timer: Any = None
        self._download_files: list[tuple[str, Path]] = []

    # Queries --------------------------------------------------------------------

    @property
    def name(self) -> str:
        """How the status line names this camera, e.g. "TPV HERO13 …123"."""
        serial = f" …{self.serial[-3:]}" if self.serial else ""
        return f"TPV {self.config.spec.model.display_name.split()[0]}{serial}"

    def status_text(self) -> str:
        return status_text(self.tpv, self.name)

    # Commands from the app ----------------------------------------------------

    def start(self) -> None:
        """Connect the configured camera."""
        self.tpv, actions = initial(True)
        self._apply(actions)
        self._on_change()

    def event(self, kind: Ev, arg: Any = None) -> None:
        self._feed(Event(kind, arg))

    def download(self, files: list[tuple[str, Path]]) -> bool:
        """Download `files` ((camera file, local path) pairs) between takes.
        False if the camera cannot take the command now."""
        before = self.tpv
        self._download_files = list(files)
        self.event(Ev.DOWNLOAD_REQUESTED)
        return self.tpv is not before and self.tpv.in_flight is Cmd.DOWNLOAD

    def close(self, timeout_s: float = 5.0) -> None:
        """Stop any TPV recording and disconnect, waiting at most `timeout_s`."""
        if self._preroll_timer is not None:
            self._cancel(self._preroll_timer)
            self._preroll_timer = None
        worker, self._worker = self._worker, None
        self._generation += 1
        if worker is not None:
            worker.close(timeout_s)

    # Internals ------------------------------------------------------------------

    def _feed(self, event: Event) -> None:
        before = self.tpv
        self.tpv, actions = transition(self.tpv, event)
        self._apply(actions)
        if self.tpv != before:
            logger.info("TPV: %s", self.status_text())
            self._on_change()

    def _apply(self, actions: list[Action]) -> None:
        for action in actions:
            self._do(action)

    def _do(self, action: Action) -> None:
        kind = action.kind
        if kind is Act.ABANDON:
            self._drop_worker()
        elif kind is Act.CONNECT:
            # A fresh worker for every connect: an old one may still be stuck on
            # a command. Connecting only happens outside a take.
            self._drop_worker()
            self._worker = self._new_worker()
            self._send(Cmd.CONNECT, self.config.video_mode)
        elif kind is Act.START:
            self._send(Cmd.START)
        elif kind is Act.STOP:
            self._send(Cmd.STOP)
        elif kind is Act.DOWNLOAD:
            self._send(Cmd.DOWNLOAD, self._download_files)
        elif kind is Act.SET_PREVIEW:
            self.preview_wanted = bool(action.arg)
            self._send(Cmd.PREVIEW, self.preview_wanted)
        elif kind is Act.SCHEDULE_PREROLL_TIMEOUT:
            self._preroll_timer = self._schedule(
                self.config.preroll_max_s, self._on_preroll_timeout
            )
        elif kind is Act.CANCEL_PREROLL_TIMEOUT:
            if self._preroll_timer is not None:
                self._cancel(self._preroll_timer)
                self._preroll_timer = None
        elif kind is Act.TAKE_SETTLED:
            self._on_settled(False)
        elif kind is Act.TAKE_DISCARDED:
            self._on_settled(True)

    def _send(self, cmd: Cmd, arg: Any = None) -> None:
        worker = self._worker
        if worker is not None and worker.post(cmd, arg):
            return
        # The state machine and the worker disagree (or there is no worker):
        # report a failure so the state never waits for a command that won't run.
        reason = "TPV camera not connected" if worker is None else "command refused"
        generation = self._generation
        self._post(
            lambda: self._deliver(generation, Report(Kind.FAILED, cmd, error=reason))
        )

    def _new_worker(self) -> TpvWorker:
        self._generation += 1
        generation = self._generation
        camera = GoProCamera(self.config.spec)
        camera.preview_wanted = self.preview_wanted

        def report(r: Report) -> None:  # worker thread
            self._post(lambda: self._deliver(generation, r))

        return self._factory(camera, report, self.config.deadlines)

    def _drop_worker(self) -> None:
        worker, self._worker = self._worker, None
        self._generation += 1
        if worker is not None:
            worker.abandon()

    def _deliver(self, generation: int, report: Report) -> None:
        if generation != self._generation:
            logger.debug("Ignoring a report from an old TPV worker: %s", report)
            return
        if report.cmd is Cmd.CONNECT and report.value is not None:
            self.serial = str(report.value)
            self.clock = report.clock
        try:
            self._on_report(report)
        except Exception:  # pylint: disable=broad-except
            logger.exception("Recording a TPV result failed")
        self._feed(report.event())

    def _on_preroll_timeout(self) -> None:
        self._preroll_timer = None
        self.event(Ev.PREROLL_TIMEOUT)
