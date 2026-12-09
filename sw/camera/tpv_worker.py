"""The TPV camera's own thread and asyncio loop.

The FPV camera runs on the controller's `gopro-loop`; the optional TPV camera
runs here, so nothing it does (a hung HTTP call, an SDK coroutine that ignores
cancellation, a blocking call inside the SDK) can stall the FPV loop. This is
what makes "TPV never blocks FPV" an architectural property rather than an
assumption about the SDK.

Rules (docs/design/feature/double-camera-recording.md, "Hard requirement"):
- `post()` never blocks: it queues a command and returns whether it was
  accepted. Results come back through the `report` callback, called on the
  worker thread; the app forwards them to the Tk thread.
- One command in flight at a time, plus at most one Stop queued behind a
  pending Start. Anything else is refused.
- SDK coroutines are never cancelled. Each command has a reporting deadline
  that runs from when it is posted, on a `threading.Timer`, so it fires even if
  the TPV loop is wedged. When it passes, a `deadline` report says the outcome
  is unknown; the command keeps running and its late result is still reported.
- `abandon()` drops a worker whose command never returns: its reports stop,
  and its daemon thread is left behind.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import dataclasses
import enum
import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sw.camera.gopro_camera import GoProCamera
from sw.camera.tpv_state import Cmd, Ev, Event

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Deadlines:
    """Reporting deadlines (s) per command, counted from when it is posted.

    Downloads have none: their duration depends on the file size, and they only
    run between takes.
    """

    connect: float = 40.0
    start: float = 5.0
    stop: float = 8.0
    preview: float = 5.0

    def for_cmd(self, cmd: Cmd) -> float | None:
        return {
            Cmd.CONNECT: self.connect,
            Cmd.START: self.start,
            Cmd.STOP: self.stop,
            Cmd.PREVIEW: self.preview,
        }.get(cmd)


class Kind(enum.Enum):
    DONE = "done"
    FAILED = "failed"
    DEADLINE = "deadline"  # no answer yet: the outcome is unknown
    LOST = "lost"  # the connection was lost (keep-alive kept failing)


@dataclass(frozen=True)
class Report:
    """A worker result.

    `value` for DONE: CONNECT the serial; START `ShutterTimes`; STOP
    (`ShutterTimes`, new camera files); DOWNLOAD the camera files downloaded;
    PREVIEW the requested setting. For a failed DOWNLOAD, the files downloaded
    before the failure. `late`: the command's deadline had already passed.
    """

    kind: Kind
    cmd: Cmd | None = None
    value: Any = None
    error: str | None = None
    late: bool = False
    # CONNECT only: how the camera's clock was set (ClockSync, or None).
    clock: Any = None

    def event(self) -> Event:
        """The tpv_state event for this report."""
        if self.kind is Kind.DONE:
            return Event(Ev.DONE, self.cmd)
        if self.kind is Kind.FAILED:
            return Event(Ev.FAILED, (self.cmd, self.error))
        if self.kind is Kind.DEADLINE:
            return Event(Ev.DEADLINE, self.cmd)
        return Event(Ev.CONNECTION_LOST, self.error)


@dataclass
class _Job:
    cmd: Cmd
    arg: Any
    timer: threading.Timer | None = None
    expired: bool = False


def _reason(error: BaseException) -> str:
    return str(error) or type(error).__name__


class TpvWorker:
    """Runs one GoProCamera on a private thread and event loop."""

    def __init__(
        self,
        camera: GoProCamera,
        report: Callable[[Report], None],
        deadlines: Deadlines | None = None,
    ) -> None:
        self.camera = camera
        self._report = report
        self._deadlines = deadlines or Deadlines()
        self._lock = threading.Lock()
        self._in_flight: _Job | None = None
        self._queued_stop: _Job | None = None
        self._abandoned = False
        self._closing = False
        self._close_future: concurrent.futures.Future | None = None
        self._loop = asyncio.new_event_loop()
        self._queue: asyncio.Queue[_Job] | None = None
        self._ready = threading.Event()
        camera.on_connection_lost = self._on_lost
        self._thread = threading.Thread(target=self._run, name="tpv-loop", daemon=True)
        self._thread.start()
        self._ready.wait()

    # Tk thread ------------------------------------------------------------------

    @property
    def busy(self) -> bool:
        with self._lock:
            return self._in_flight is not None

    def post(self, cmd: Cmd, arg: Any = None) -> bool:
        """Queue `cmd`; False (logged) if refused. Never blocks."""
        with self._lock:
            if self._abandoned or self._closing:
                return False
            job = _Job(cmd, arg)
            if self._in_flight is None:
                self._in_flight = job
            elif (
                cmd is Cmd.STOP
                and self._in_flight.cmd is Cmd.START
                and self._queued_stop is None
            ):
                self._queued_stop = job
            else:
                logger.warning(
                    "TPV %s refused: %s is still running",
                    cmd.value,
                    self._in_flight.cmd.value,
                )
                return False
            self._arm(job)
        assert self._queue is not None
        self._loop.call_soon_threadsafe(self._queue.put_nowait, job)
        return True

    def abandon(self) -> None:
        """Stop reporting and let the thread go; best-effort camera close."""
        with self._lock:
            if self._abandoned:
                return
            self._abandoned = True
            for job in (self._in_flight, self._queued_stop):
                if job is not None and job.timer is not None:
                    job.timer.cancel()
        self.camera.on_connection_lost = None
        self._submit_close()

    def close(self, timeout_s: float = 5.0) -> None:
        """Close the camera (stopping any recording) and end the thread, waiting
        at most `timeout_s`. Used at app shutdown."""
        with self._lock:
            self._closing = True
        if self._abandoned or not self._thread.is_alive():
            return
        future = self._submit_close()
        try:
            if future is not None:
                future.result(timeout=timeout_s)
        except Exception:  # pylint: disable=broad-except
            logger.warning("TPV camera did not close within %.1f s", timeout_s)
        self._thread.join(timeout=1.0)

    def _submit_close(self) -> concurrent.futures.Future | None:
        """Schedule the close once; close() and abandon() share it."""
        with self._lock:
            if self._close_future is not None or self._loop.is_closed():
                return self._close_future
            coro = self._close_and_stop()
            try:
                self._close_future = asyncio.run_coroutine_threadsafe(coro, self._loop)
            except RuntimeError:  # the loop closed meanwhile
                coro.close()
            return self._close_future

    # Worker thread --------------------------------------------------------------

    def _run(self) -> None:
        asyncio.set_event_loop(self._loop)
        self._queue = asyncio.Queue()
        self._loop.create_task(self._consume())
        self._ready.set()
        try:
            self._loop.run_forever()
        finally:
            # The worker is being discarded: only now are its coroutines
            # cancelled, so the loop can close cleanly.
            pending = asyncio.all_tasks(self._loop)
            for task in pending:
                task.cancel()
            if pending:
                self._loop.run_until_complete(asyncio.wait(pending, timeout=1.0))
            self._loop.close()

    async def _consume(self) -> None:
        assert self._queue is not None
        while True:
            job = await self._queue.get()
            await self._execute(job)

    async def _execute(self, job: _Job) -> None:
        try:
            value = await self._dispatch(job)
        except Exception as e:  # pylint: disable=broad-except
            logger.warning("TPV %s failed: %s", job.cmd.value, e)
            value = getattr(e, "partial", None)
            report = Report(Kind.FAILED, job.cmd, value, _reason(e))
        else:
            clock = self.camera.clock if job.cmd is Cmd.CONNECT else None
            report = Report(Kind.DONE, job.cmd, value, clock=clock)
        with self._lock:
            if job.timer is not None:
                job.timer.cancel()
            report = dataclasses.replace(report, late=job.expired)
            # Free the slot before reporting, so the app may post the next
            # command as soon as it sees this result.
            if self._in_flight is job:
                self._in_flight, self._queued_stop = self._queued_stop, None
        self._emit(report)

    async def _dispatch(self, job: _Job) -> Any:
        cam = self.camera
        if job.cmd is Cmd.CONNECT:
            return await cam.connect(job.arg)
        if job.cmd is Cmd.START:
            return await cam.start_shutter()
        if job.cmd is Cmd.STOP:
            return await cam.stop_shutter()
        if job.cmd is Cmd.PREVIEW:
            await cam.set_preview(bool(job.arg))
            return bool(job.arg)
        if job.cmd is Cmd.DOWNLOAD:
            return await self._download(job.arg)
        raise ValueError(f"unknown TPV command {job.cmd}")

    async def _download(self, files: list[tuple[str, Path]]) -> list[str]:
        done: list[str] = []
        for camera_file, local_file in files:
            try:
                await self.camera.download(camera_file, local_file)
            except Exception as e:
                e.partial = list(done)  # type: ignore[attr-defined]
                raise
            done.append(camera_file)
        return done

    async def _close_and_stop(self) -> None:
        try:
            await self.camera.close()
        finally:
            self._loop.stop()

    # Any thread -----------------------------------------------------------------

    def _arm(self, job: _Job) -> None:
        """Start the job's reporting deadline (call with the lock held)."""
        seconds = self._deadlines.for_cmd(job.cmd)
        if seconds is None:
            return
        job.timer = threading.Timer(seconds, self._expire, args=(job,))
        job.timer.daemon = True
        job.timer.start()

    def _expire(self, job: _Job) -> None:
        with self._lock:
            if job not in (self._in_flight, self._queued_stop):
                return  # it finished meanwhile
            job.expired = True
        logger.warning("TPV %s: no answer yet", job.cmd.value)
        self._emit(Report(Kind.DEADLINE, job.cmd))

    def _on_lost(self, reason: str) -> None:
        self._emit(Report(Kind.LOST, error=reason))

    def _emit(self, report: Report) -> None:
        with self._lock:
            if self._abandoned:
                return
        try:
            self._report(report)
        except Exception:  # pylint: disable=broad-except
            logger.exception("TPV report handler failed")
