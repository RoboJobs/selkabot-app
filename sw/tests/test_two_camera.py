"""The two-camera video in the app: settings, waiting for the TPV clip, and the
fallback to the FPV clip alone whenever the two-camera step fails."""

import queue
from fractions import Fraction
from pathlib import Path

import pytest

from sw import livestream as live
from sw import shotcut_watermark
from sw import two_camera as tc
from sw.camera.clip_time import ClipTime, ClockSync
from sw.camera.take import (
    FPV,
    TPV,
    CameraTake,
    Outcome,
    ShutterTimes,
    Take,
    TakeFile,
)


def _take(
    tmp_path,
    *,
    tpv_complete=True,
    tpv_outcome=Outcome.RECORDED,
    tpv_error=None,
    sync_timecode=True,
) -> Take:
    clock = ClockSync("2026-12-10T02:45:00.000+01:00", 40.0, 1, True)
    fpv = CameraTake(
        role=FPV,
        model="hero10",
        label="FPV camera",
        outcome=Outcome.RECORDED,
        start=ShutterTimes(100.0, 100.2),
        stop=ShutterTimes(115.0, 115.4),
        clock=clock,
        timecode=ClipTime("02:45:33:25", Fraction(120000, 1001), 1000.0),
        files=[TakeFile("100GOPRO/GX010123.MP4", tmp_path / "fpv_original.mp4", True)],
    )
    tpv = CameraTake(
        role=TPV,
        model="hero13",
        label="TPV camera",
        outcome=tpv_outcome,
        preroll=True,
        start=ShutterTimes(90.6, 91.0),
        stop=ShutterTimes(116.0, 116.3),
        clock=clock,
        timecode=ClipTime("02:45:23:02", Fraction(60000, 1001), 990.0),
        download_error=tpv_error,
        files=[
            TakeFile(
                "100GOPRO/GX010045.MP4", tmp_path / "tpv_original.mp4", tpv_complete
            )
        ],
    )
    take = Take(
        stamp="20261210_024533",
        started_at="2026-12-10T02:45:33+01:00",
        clip_dir=tmp_path,
        preroll_keep_s=2.5,
        cameras={FPV: fpv, TPV: tpv},
        motion="updownup_land",
        motion_offset_s=0.49,
    )
    if not sync_timecode:
        tpv.timecode = None  # no timecode: the offset cannot be checked
    return take


def _manifest(tmp_path, take: Take) -> Path:
    take.finish()
    take.apply_timecode_sync()
    take.write()
    return take.manifest_path


# -- settings -------------------------------------------------------------------


def test_defaults_match_the_design():
    s = tc.two_camera_settings(None)
    assert (s.enabled, s.intro_motion_s, s.cutaway_s, s.max_cutaways) == (
        True,
        0.5,
        1.0,
        2,
    )
    assert (s.max_tpv_share, s.min_shot_s, s.min_cut_spacing_s) == (0.15, 0.4, 3.0)
    assert (s.tpv_exposure, s.tpv_wait_s) == (0.0, 300.0)


def test_configured_values_are_read(caplog):
    s = tc.two_camera_settings({"enabled": False, "max_cutaways": 1, "tpv_wait_s": 5})
    assert s.enabled is False and s.max_cutaways == 1 and s.tpv_wait_s == 5.0


def test_invalid_values_keep_their_defaults_and_are_logged(caplog):
    with caplog.at_level("WARNING"):
        s = tc.two_camera_settings({"max_tpv_share": 7, "enabled": "yes", "bogus": 1})
    assert s.max_tpv_share == 0.15 and s.enabled is True
    assert "max_tpv_share" in caplog.text and "bogus" in caplog.text


# -- waiting for the TPV clip ---------------------------------------------------


def test_a_complete_tpv_clip_is_returned_at_once(tmp_path):
    manifest = _manifest(tmp_path, _take(tmp_path))
    assert tc.wait_for_tpv(manifest, timeout_s=0).tpv.complete


def test_a_tpv_clip_still_downloading_times_out(tmp_path):
    manifest = _manifest(tmp_path, _take(tmp_path, tpv_complete=False))
    with pytest.raises(tc.TwoCameraUnavailable, match="did not arrive"):
        tc.wait_for_tpv(manifest, timeout_s=0)


@pytest.mark.parametrize(
    "kwargs, reason",
    [
        (dict(tpv_outcome=Outcome.FAILED), "TPV camera failed"),
        (dict(tpv_error="connection lost"), "download failed"),
    ],
)
def test_a_tpv_that_cannot_arrive_is_unavailable_at_once(tmp_path, kwargs, reason):
    manifest = _manifest(tmp_path, _take(tmp_path, tpv_complete=False, **kwargs))
    with pytest.raises(tc.TwoCameraUnavailable, match=reason):
        tc.wait_for_tpv(manifest, timeout_s=60)


def test_a_take_without_tpv_is_unavailable(tmp_path):
    take = _take(tmp_path)
    del take.cameras[TPV]
    manifest = _manifest(tmp_path, take)
    with pytest.raises(tc.TwoCameraUnavailable, match="no TPV"):
        tc.wait_for_tpv(manifest, timeout_s=0)


def test_a_take_not_synced_by_timecode_is_refused_before_any_render(tmp_path):
    manifest = _manifest(tmp_path, _take(tmp_path, sync_timecode=False))
    settings = shotcut_watermark.settings_for_recording(None, None)
    with pytest.raises(tc.TwoCameraUnavailable, match="timecode"):
        tc.render_two_camera(
            manifest, tmp_path / "out.mp4", settings, tc.TwoCameraSettings(tpv_wait_s=0)
        )


# -- the fallback in the post-processor -----------------------------------------


def _clip(tmp_path, manifest: Path | None) -> live.Clip:
    return live.Clip(
        original=tmp_path / "fpv_original.mp4",
        watermarked=tmp_path / "fpv_watermarked.mp4",
        qr_file=tmp_path / "fpv_qr.png",
        key="fpv_watermarked.mp4",
        watermarks=[],
        fadein_image=None,
        fadeout_image=None,
        take_manifest=manifest,
    )


def _processor():
    events: queue.Queue = queue.Queue()
    done: list = []
    return (
        live.PostProcessor(
            upload=False, events=events, on_done=done.append, on_error=lambda c, e: None
        ),
        events,
        done,
    )


@pytest.mark.parametrize(
    "failure",
    [
        RuntimeError("melt crashed"),
        tc.TwoCameraUnavailable("the TPV clip did not arrive"),
    ],
    ids=["render-error", "unavailable"],
)
def test_a_failing_two_camera_step_falls_back_to_the_fpv_clip(
    tmp_path, monkeypatch, failure
):
    manifest = _manifest(tmp_path, _take(tmp_path))
    watermarked_by = []

    def failing(*args, **kwargs):
        raise failure

    def fpv_only(original, output, watermarks, settings, **kwargs):
        watermarked_by.append(original)
        return output

    monkeypatch.setattr(tc, "render_two_camera", failing)
    monkeypatch.setattr(shotcut_watermark, "add_watermark", fpv_only)
    processor, events, done = _processor()
    try:
        processor._process(_clip(tmp_path, manifest))
    finally:
        processor.stop()
    assert watermarked_by == [tmp_path / "fpv_original.mp4"]
    # The FPV-only result reaches the UI as the usual done event.
    events.get_nowait()()
    assert done and done[0].video == tmp_path / "fpv_watermarked.mp4"


def test_without_a_take_only_the_fpv_clip_is_rendered(tmp_path, monkeypatch):
    called = []

    def spy(*args, **kwargs):
        called.append("two-camera")

    monkeypatch.setattr(tc, "render_two_camera", spy)
    monkeypatch.setattr(shotcut_watermark, "add_watermark", lambda *a, **k: None)
    processor, _, _ = _processor()
    try:
        processor._process(_clip(tmp_path, None))
    finally:
        processor.stop()
    assert called == []
