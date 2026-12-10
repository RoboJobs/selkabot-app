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


NTSC_30 = Fraction(30000, 1001)


def test_non_drop_frame_label_counts_real_frames_at_the_exact_rate():
    # 10:58:00:018 at 119.88 fps is frame 39480 * 120 + 18 since midnight; at the
    # exact rate that is 10:58:39.63, not 10:58:00.15 (the label runs 0.1 % slow).
    assert parse_timecode("10:58:00:018", NTSC_120) == pytest.approx(
        (39480 * 120 + 18) * 1001 / 120000
    )
    assert parse_timecode("10:58:00:018", NTSC_120) == pytest.approx(
        10 * 3600 + 58 * 60 + 39.63, abs=0.01
    )


def test_drop_frame_label_stays_on_the_clock():
    # Drop-frame labels skip frame numbers so the label keeps wall-clock time to
    # within a few frames: 10:58:30;20 at 29.97 fps is 10:58:30.60 (label .67).
    assert parse_timecode("10:58:30;20", NTSC_30) == pytest.approx(
        10 * 3600 + 58 * 60 + 30 + 20 / 30, abs=0.1
    )


def test_integer_rates_are_read_directly():
    assert parse_timecode("10:00:00:15", Fraction(30)) == pytest.approx(36000.5)


@pytest.mark.parametrize(
    "fpv_label, tpv_label, shutter_offset",
    [
        # Hardware takes of 2026-12-10, HERO10 FPV at 119.88 fps (non-drop),
        # HERO13 TPV at 29.97 fps (drop-frame). Read at the nominal rate they
        # disagreed by -30.5 s and -33.5 s and the takes fell back to FPV-only.
        ("10:58:00:018", "10:58:30;20", 8.852),
        ("11:08:56:026", "11:09:29;21", 7.183),
    ],
)
def test_mixed_label_types_agree_with_the_shutter_times(
    fpv_label, tpv_label, shutter_offset
):
    fpv = ClipTime(fpv_label, NTSC_120, parse_timecode(fpv_label, NTSC_120))
    tpv = ClipTime(tpv_label, NTSC_30, parse_timecode(tpv_label, NTSC_30))
    # The shutter estimate is good to about +/-0.75 s on these takes.
    assert timecode_offset_s(tpv, fpv) == pytest.approx(shutter_offset, abs=0.5)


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
    assert clip.start_s == pytest.approx((3311 * 60 + 57) * 1001 / 60000)


def test_a_clip_without_timecode_or_stream_is_an_error():
    with pytest.raises(ClipTimeError):
        clip_time_from_probe({"streams": [{"r_frame_rate": "30/1"}]}, "x.mp4")
    with pytest.raises(ClipTimeError):
        clip_time_from_probe({"streams": []}, "x.mp4")


def test_tpv_offset_matches_the_hardware_take():
    # The take checked on 2026-12-10: TPV 02:45:32:22 at 59.94 fps, FPV
    # 02:45:33:25 at 119.88 fps, both non-drop. TPV started 0.842 s first.
    fpv = ClipTime("02:45:33:25", NTSC_120, parse_timecode("02:45:33:25", NTSC_120))
    tpv = ClipTime("02:45:32:22", NTSC_60, parse_timecode("02:45:32:22", NTSC_60))
    assert timecode_offset_s(tpv, fpv) == pytest.approx(0.842, abs=0.001)


def test_offset_is_wrapped_across_midnight():
    fpv = ClipTime("00:00:01:00", Fraction(30), 1.0)
    tpv = ClipTime("23:59:59:00", Fraction(30), 86399.0)
    assert timecode_offset_s(tpv, fpv) == pytest.approx(2.0)


def test_clip_time_round_trips_through_its_dict():
    start = parse_timecode("02:45:33:025", NTSC_120)
    clip = ClipTime("02:45:33:025", NTSC_120, start)
    assert ClipTime.from_dict(clip.to_dict()) == clip


def test_an_old_manifest_start_time_is_recomputed_from_its_label():
    # Manifests written before the exact-rate fix stored the nominal reading.
    old = {"value": "10:58:00:018", "fps": "120000/1001", "start_s": 39480.15}
    clip = ClipTime.from_dict(old)
    assert clip.start_s == pytest.approx(parse_timecode("10:58:00:018", NTSC_120))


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
