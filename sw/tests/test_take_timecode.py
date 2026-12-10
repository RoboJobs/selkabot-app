"""The timecode sync of a take: when its offset may line the clips up, and how the
manifest records the checks."""

import json
from fractions import Fraction

import pytest

from sw.camera.clip_time import ClipTime, ClockSync
from sw.camera.take import (
    FPV,
    SYNC_SHUTTER_TIMES,
    SYNC_TIMECODE,
    TPV,
    CameraTake,
    Outcome,
    ShutterTimes,
    Take,
)

FPS = Fraction(120000, 1001)
OK = ClockSync("2026-12-10T02:45:00.000+01:00", 40.0, 1, True)
SLOW = ClockSync("2026-12-10T02:45:00.000+01:00", 260.0, 3, False)
# The shutter-time window of the cameras below is (9.0, 9.6): offsets from 8.5
# to 10.1 s are inside it, widened by the margin (TIMECODE_MARGIN_S).
FPV_START = 1000.0


def _take(
    tmp_path,
    *,
    tpv_start_s=FPV_START - 9.25,
    fpv_clock=OK,
    tpv_clock=OK,
    with_timecodes=True,
) -> Take:
    fpv = CameraTake(
        role=FPV,
        model="hero10",
        label="FPV camera",
        outcome=Outcome.RECORDED,
        start=ShutterTimes(100.0, 100.2),
        stop=ShutterTimes(115.0, 115.4),
        clock=fpv_clock,
        timecode=ClipTime("02:45:33:25", FPS, FPV_START) if with_timecodes else None,
    )
    tpv = CameraTake(
        role=TPV,
        model="hero13",
        label="TPV camera",
        outcome=Outcome.RECORDED,
        preroll=True,
        start=ShutterTimes(90.6, 91.0),
        stop=ShutterTimes(116.0, 116.3),
        clock=tpv_clock,
        timecode=ClipTime("02:45:23:02", FPS, tpv_start_s) if with_timecodes else None,
    )
    return Take(
        stamp="20261210_024533",
        started_at="2026-12-10T02:45:33+01:00",
        clip_dir=tmp_path,
        preroll_keep_s=2.5,
        cameras={FPV: fpv, TPV: tpv},
        motion="updownup_land",
        motion_offset_s=0.49,
    )


def test_timecode_offset_is_the_difference_of_the_start_times(tmp_path):
    take = _take(tmp_path)
    assert take.timecode_offset_s() == pytest.approx(9.25)


def test_a_usable_timecode_offset_becomes_the_refined_offset(tmp_path):
    take = _take(tmp_path)
    take.apply_timecode_sync()
    assert take.sync_method == SYNC_TIMECODE
    assert take.tpv_offset_s() == pytest.approx(9.25)
    data = take.to_dict()["sync"]
    assert data["method"] == SYNC_TIMECODE
    assert data["usable_for_cuts"] is True
    assert data["checks"]["timecode_usable"] is True
    assert data["checks"]["timecode_offset_s"] == pytest.approx(9.25)


@pytest.mark.parametrize(
    "kwargs",
    [
        dict(fpv_clock=SLOW),  # the FPV clock answer was too slow
        dict(tpv_clock=None),  # the TPV clock was never set
        dict(with_timecodes=False),  # a clip has no timecode
        dict(tpv_start_s=FPV_START - 12.0),  # 12 s is far outside the window
    ],
    ids=["slow-fpv-clock", "no-tpv-clock", "no-timecode", "outside-window"],
)
def test_anything_unusual_keeps_the_shutter_estimate(tmp_path, kwargs):
    take = _take(tmp_path, **kwargs)
    take.apply_timecode_sync()
    assert take.timecode_usable() is False
    assert take.sync_method == SYNC_SHUTTER_TIMES
    data = take.to_dict()["sync"]
    assert data["usable_for_cuts"] is False
    # The shutter estimate is still written, for diagnosis.
    assert data["tpv_offset_s"] == pytest.approx(9.3)


def test_a_timecode_that_stops_being_usable_is_withdrawn(tmp_path):
    take = _take(tmp_path)
    take.apply_timecode_sync()
    take.fpv.clock = SLOW
    take.apply_timecode_sync()
    assert take.sync_method == SYNC_SHUTTER_TIMES
    assert take.sync_offset_s is None


def test_a_timecode_sync_survives_a_round_trip(tmp_path):
    take = _take(tmp_path)
    take.apply_timecode_sync()
    data = json.loads(json.dumps(take.to_dict()))
    again = Take.from_dict(data, tmp_path)
    assert again.sync_method == SYNC_TIMECODE
    assert again.tpv_offset_s() == pytest.approx(9.25)
    assert again.fpv.clock == OK
    assert again.tpv.timecode.timecode == "02:45:23:02"
    assert again.fpv.timecode.fps == FPS


def test_a_version_1_manifest_without_the_new_fields_still_loads(tmp_path):
    take = _take(tmp_path, with_timecodes=False)
    data = take.to_dict()
    for cam in data["cameras"].values():
        cam.pop("clock")
        cam.pop("timecode")
    data["sync"].pop("usable_for_cuts")
    data["sync"].pop("checks")
    again = Take.from_dict(data, tmp_path)
    assert again.fpv.clock is None
    assert again.fpv.timecode is None
    assert again.sync_method == SYNC_SHUTTER_TIMES
    assert again.timecode_usable() is False


def test_a_malformed_optional_field_does_not_stop_the_manifest_loading(tmp_path):
    data = _take(tmp_path).to_dict()
    data["cameras"]["fpv"]["clock"] = {"set_at": 5}
    data["cameras"]["fpv"]["timecode"] = "garbage"
    again = Take.from_dict(data, tmp_path)
    assert again.fpv.clock is None
    assert again.fpv.timecode is None


def test_margin_rejects_an_offset_just_outside_the_window(tmp_path):
    """Measured 2026-12-10: a clock error of 0.66 s put the offset 0.17 s past the
    window's upper edge. The 0.1 s margin must reject that; good offsets sit inside
    the window and pass."""
    from sw.camera.take import TIMECODE_MARGIN_S

    assert TIMECODE_MARGIN_S == 0.1
    window_high = 9.6  # the window of _take(): (9.0, 9.6)
    just_outside = _take(tmp_path, tpv_start_s=FPV_START - (window_high + 0.17))
    assert just_outside.timecode_usable() is False
    inside = _take(tmp_path, tpv_start_s=FPV_START - 9.25)
    assert inside.timecode_usable() is True
