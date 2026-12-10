"""Setting a GoPro's clock: sent just after a whole second, sent again when the
answer is slow."""

import asyncio
from types import SimpleNamespace

import pytest

from sw.camera import gopro_camera as gc
from sw.camera.models import model_by_name
from sw.tests.test_gopro_camera import FakeWired

HERO10 = model_by_name("hero10")


def _camera() -> gc.GoProCamera:
    spec = gc.CameraSpec(
        role="tpv", model=HERO10, label="TPV camera", serial="123", port=8556
    )
    camera = gc.GoProCamera(spec)
    camera._gopro = FakeWired("C3461324698034")
    return camera


@pytest.fixture
def waits(monkeypatch):
    """Record the waits instead of sleeping."""
    seen: list[float] = []

    async def fake_wait(seconds: float) -> None:
        seen.append(seconds)

    monkeypatch.setattr(gc, "_wait", fake_wait)
    return seen


class Clock:
    """Scripted reads: `ticks` for time.monotonic, `epochs` for time.time. When a
    list runs out, the real clock is used."""

    def __init__(self) -> None:
        self.ticks: list[float] = []
        self.epochs: list[float] = []


@pytest.fixture
def clock(monkeypatch):
    """Only the camera module's view of `time` is replaced, so the event loop is
    untouched."""
    scripted = Clock()
    real = gc.time

    def epoch() -> float:
        return scripted.epochs.pop(0) if scripted.epochs else real.time()

    monkeypatch.setattr(
        gc,
        "time",
        SimpleNamespace(
            time=epoch,
            localtime=real.localtime,
            monotonic=lambda: scripted.ticks.pop(0),
        ),
    )
    return scripted


def _record_dates(camera):
    sent = []

    async def set_date_time(**kwargs):
        sent.append(kwargs["date_time"])
        return SimpleNamespace(ok=True, status="ok", identifier="fake", data=None)

    camera.gopro.http_command.set_date_time = set_date_time
    return sent


def test_delay_lands_just_after_the_next_whole_second():
    assert gc.delay_to_next_second(100.0) == pytest.approx(1.02)
    assert gc.delay_to_next_second(100.99) == pytest.approx(0.03)
    assert gc.delay_to_next_second(100.5) == pytest.approx(0.52)


def test_fast_answer_is_accepted_at_the_first_attempt(waits, clock):
    camera = _camera()
    sent = _record_dates(camera)
    clock.epochs.extend([100.0, 100.02])
    clock.ticks.extend([0.0, 0.040])  # 40 ms
    sync = asyncio.run(camera._sync_clock())
    assert sync is not None
    assert sync.ok and sync.attempts == 1 and sync.rtt_ms == 40.0
    assert sync.lead_ms is not None and sync.lead_ms < 150
    assert camera.clock is sync
    assert len(waits) == 1 and 0 < waits[0] <= 1.02
    assert len(sent) == 1
    assert sent[0].microsecond == 0  # the whole second that was just passed


def test_a_command_woken_late_is_not_sent_and_the_next_second_is_used(waits, clock):
    camera = _camera()
    sent = _record_dates(camera)
    # First wait ends 0.5 s after the second: skipped. Second wait ends 30 ms after.
    clock.epochs.extend([100.0, 100.5, 100.5, 101.03])
    clock.ticks.extend([0.0, 0.040])
    sync = asyncio.run(camera._sync_clock())
    assert len(sent) == 1  # the late one was never sent
    assert sent[0].microsecond == 0
    assert sync.ok and sync.attempts == 2
    assert sync.lead_ms == pytest.approx(30.0)
    assert len(waits) == 2


def test_slow_answer_is_sent_again_at_the_next_second(waits, clock):
    camera = _camera()
    sent = _record_dates(camera)
    clock.epochs.extend([100.0, 100.02, 101.0, 101.02])
    clock.ticks.extend([0.0, 0.200, 10.0, 10.050])  # 200 ms, then 50 ms
    sync = asyncio.run(camera._sync_clock())
    assert sync.ok and sync.attempts == 2 and sync.rtt_ms == 50.0
    assert len(sent) == 2
    assert len(waits) == 2


def test_clock_that_never_answers_fast_is_kept_but_not_trusted(waits, clock):
    camera = _camera()
    _record_dates(camera)
    clock.epochs.extend([100.0, 100.02, 101.0, 101.02, 102.0, 102.02])
    clock.ticks.extend([0.0, 0.3, 10.0, 10.3, 20.0, 20.3])
    sync = asyncio.run(camera._sync_clock())
    assert sync.attempts == gc.CLOCK_MAX_ATTEMPTS
    assert sync.ok is False


def test_a_refused_clock_command_leaves_no_clock(waits, clock):
    camera = _camera()
    clock.epochs.extend([100.0, 100.02])
    clock.ticks.append(0.0)

    async def refuse(**kwargs):
        raise RuntimeError("camera busy")

    camera.gopro.http_command.set_date_time = refuse
    assert asyncio.run(camera._sync_clock()) is None
    assert camera.clock is None
