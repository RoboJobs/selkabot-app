"""Clip timecodes: reading them, and the offset between two cameras' clips."""

from fractions import Fraction

import pytest

from sw.camera.clip_time import (
    ClipTime,
    ClipTimeError,
    ClockSync,
    clip_time_from_probe,
    parse_fps,
    parse_timecode,
    timecode_offset_s,
)

NTSC_120 = Fraction(120000, 1001)
NTSC_60 = Fraction(60000, 1001)


def test_parse_timecode_counts_the_frame_at_the_nominal_rate():
    # 02:45:33:25 at 119.88 fps: 25 frames at the nominal 120 per second.
    assert parse_timecode("02:45:33:25", NTSC_120) == pytest.approx(
        2 * 3600 + 45 * 60 + 33 + 25 / 120
    )


def test_drop_frame_label_means_the_same_wall_clock_time():
    assert parse_timecode("02:45:33;25", NTSC_120) == parse_timecode(
        "02:45:33:25", NTSC_120
    )


@pytest.mark.parametrize(
    "label", ["02:45:33", "aa:bb:cc:dd", "02:45:33:120", "25:00:00:00", "02:60:00:00"]
)
def test_bad_labels_are_refused(label):
    with pytest.raises(ClipTimeError):
        parse_timecode(label, NTSC_120)


def test_fps_must_be_a_positive_rational():
    assert parse_fps("60000/1001") == NTSC_60
    with pytest.raises(ClipTimeError):
        parse_fps("0/0")
    with pytest.raises(ClipTimeError):
        parse_fps("fast")


def test_clip_time_is_read_from_the_video_stream_probe():
    probe = {
        "streams": [
            {
                "codec_type": "video",
                "r_frame_rate": "60000/1001",
                "tags": {"timecode": "00:55:11:57"},
            },
            {"codec_type": "data", "tags": {"timecode": "00:55:11:57"}},
        ]
    }
    clip = clip_time_from_probe(probe, "GX012298.MP4")
    assert clip.timecode == "00:55:11:57"
    assert clip.fps == NTSC_60
    assert clip.start_s == pytest.approx(55 * 60 + 11 + 57 / 60)


def test_a_clip_without_timecode_or_stream_is_an_error():
    with pytest.raises(ClipTimeError):
        clip_time_from_probe({"streams": [{"r_frame_rate": "30/1"}]}, "x.mp4")
    with pytest.raises(ClipTimeError):
        clip_time_from_probe({"streams": []}, "x.mp4")


def test_tpv_offset_matches_the_hardware_take():
    # The take checked on 2026-12-10: TPV 02:45:32:22 at 59.94 fps, FPV
    # 02:45:33:25 at 119.88 fps. TPV started 0.842 s first.
    fpv = ClipTime("02:45:33:25", NTSC_120, parse_timecode("02:45:33:25", NTSC_120))
    tpv = ClipTime("02:45:32:22", NTSC_60, parse_timecode("02:45:32:22", NTSC_60))
    assert timecode_offset_s(tpv, fpv) == pytest.approx(0.842, abs=0.001)


def test_offset_is_wrapped_across_midnight():
    fpv = ClipTime("00:00:01:00", Fraction(30), 1.0)
    tpv = ClipTime("23:59:59:00", Fraction(30), 86399.0)
    assert timecode_offset_s(tpv, fpv) == pytest.approx(2.0)


def test_clip_time_round_trips_through_its_dict():
    clip = ClipTime("02:45:33:25", NTSC_120, 9933.208)
    assert ClipTime.from_dict(clip.to_dict()) == ClipTime(
        "02:45:33:25", NTSC_120, pytest.approx(9933.208)
    )


@pytest.mark.parametrize("raw", [None, "x", {}, {"value": "02:00:00:00"}])
def test_malformed_clip_time_entries_are_ignored(raw):
    assert ClipTime.from_dict(raw) is None


def test_clock_sync_round_trips_and_ignores_malformed_entries():
    sync = ClockSync(
        set_at="2026-12-10T02:45:33.000+01:00", rtt_ms=42.0, attempts=1, ok=True
    )
    assert ClockSync.from_dict(sync.to_dict()) == sync
    assert ClockSync.from_dict({"set_at": "x"}) is None
    assert ClockSync.from_dict(None) is None
