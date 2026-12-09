"""Tests for the take manifest contract (sw/camera/take.py)."""

import json

import pytest

from sw.camera.take import (
    FPV,
    TPV,
    CameraTake,
    Outcome,
    ShutterTimes,
    Status,
    Take,
    TakeFile,
    read_take,
)


def _fpv(tmp_path, **kw) -> CameraTake:
    defaults = dict(
        role=FPV,
        model="hero10",
        label="FPV camera",
        serial="C3461324698034",
        outcome=Outcome.RECORDED,
        start=ShutterTimes(100.0, 100.2),
        stop=ShutterTimes(115.0, 115.4),
        files=[
            TakeFile(
                "100GOPRO/GX010123.MP4",
                tmp_path / "20261209_152951_fpv_GX010123_original.mp4",
                True,
            )
        ],
    )
    defaults.update(kw)
    return CameraTake(**defaults)


def _tpv(tmp_path, **kw) -> CameraTake:
    defaults = dict(
        role=TPV,
        model="hero13",
        label="TPV camera",
        serial="C3531324698123",
        outcome=Outcome.RECORDED,
        preroll=True,
        start=ShutterTimes(90.6, 91.0),
        stop=ShutterTimes(116.0, 116.3),
        files=[
            TakeFile(
                "100GOPRO/GX010045.MP4",
                tmp_path / "20261209_152951_tpv_GX010045_original.mp4",
                True,
            )
        ],
    )
    defaults.update(kw)
    return CameraTake(**defaults)


def _take(tmp_path, tpv=True, **kw) -> Take:
    cameras = {FPV: _fpv(tmp_path)}
    if tpv:
        cameras[TPV] = _tpv(tmp_path)
    defaults = dict(
        stamp="20261209_152951",
        started_at="2026-12-09T15:29:51+01:00",
        clip_dir=tmp_path,
        preroll_keep_s=2.5,
        cameras=cameras,
        motion="updownup_port",
        motion_offset_s=0.42,
    )
    defaults.update(kw)
    return Take(**defaults)


def test_tpv_offset_is_the_midpoint_difference_and_window_bounds_it(tmp_path):
    take = _take(tmp_path)
    # FPV mid 100.1, TPV mid 90.8
    assert take.tpv_offset_s() == pytest.approx(9.3)
    lo, hi = take.tpv_offset_window_s()
    assert (lo, hi) == (pytest.approx(100.0 - 91.0), pytest.approx(100.2 - 90.6))
    assert lo <= take.tpv_offset_s() <= hi


def test_trim_leaves_exactly_preroll_keep_s(tmp_path):
    take = _take(tmp_path)
    assert take.tpv_trim_s() == pytest.approx(9.3 - 2.5)


def test_trim_is_zero_when_less_preroll_was_recorded(tmp_path):
    take = _take(tmp_path)
    take.cameras[TPV].start = ShutterTimes(99.5, 99.9)  # ~0.45 s lead
    assert take.tpv_trim_s() == 0.0


def test_trim_follows_a_refined_offset(tmp_path):
    take = _take(tmp_path, sync_method="audio", sync_offset_s=8.0)
    assert take.tpv_offset_s() == 8.0
    assert take.tpv_trim_s() == pytest.approx(5.5)


def test_no_tpv_means_no_sync_values(tmp_path):
    take = _take(tmp_path, tpv=False)
    assert take.tpv_offset_s() is None and take.tpv_trim_s() is None
    data = take.to_dict()
    assert "tpv" not in data["cameras"]
    assert data["sync"]["tpv_offset_s"] is None


def test_tpv_without_start_has_no_offset(tmp_path):
    take = _take(tmp_path)
    take.cameras[TPV] = _tpv(
        tmp_path, outcome=Outcome.FAILED, start=None, stop=None, files=[],
        start_error="camera busy",
    )  # fmt: skip
    assert take.tpv_offset_s() is None
    cam = take.to_dict()["cameras"]["tpv"]
    assert cam["start_error"] == "camera busy" and cam["complete"] is False


def test_manifest_times_are_relative_to_the_fpv_start_answer(tmp_path):
    data = _take(tmp_path).to_dict()
    assert data["schema"] == "selkabot.take" and data["version"] == 1
    assert data["reference"] == "fpv"
    assert data["cameras"]["fpv"]["start"] == {"sent": -0.2, "ok": 0.0}
    assert data["cameras"]["tpv"]["start"] == {"sent": -9.6, "ok": -9.2}
    assert data["preroll_keep_s"] == 2.5
    assert data["sync"]["tpv_trim_s"] == pytest.approx(6.8)


def test_paths_are_relative_to_the_manifest_folder(tmp_path):
    files = _take(tmp_path).to_dict()["cameras"]["tpv"]["files"]
    assert files[0]["local_file"] == "20261209_152951_tpv_GX010045_original.mp4"


def test_round_trip_keeps_source_data_and_recomputes_sync(tmp_path):
    take = _take(tmp_path)
    take.finish()
    path = take.write()
    assert path == tmp_path / "20261209_152951_take.json"
    loaded = read_take(path)
    assert loaded.to_dict() == take.to_dict()
    assert loaded.cameras[TPV].local_files == [
        tmp_path / "20261209_152951_tpv_GX010045_original.mp4"
    ]


def test_reader_ignores_unknown_fields_and_recomputes_a_stale_trim(tmp_path):
    take = _take(tmp_path)
    take.write()
    data = json.loads(take.manifest_path.read_text())
    data["future_field"] = {"x": 1}
    data["cameras"]["tpv"]["future_camera_field"] = 2
    data["sync"]["tpv_trim_s"] = 999  # derived: never trusted
    take.manifest_path.write_text(json.dumps(data))
    loaded = read_take(take.manifest_path)
    assert loaded.tpv_trim_s() == pytest.approx(6.8)


@pytest.mark.parametrize(
    "change",
    [
        lambda d: d.update(version=2),
        lambda d: d.update(schema="other"),
        lambda d: d.pop("stamp"),
        lambda d: d["cameras"].pop("fpv"),
    ],
)
def test_reader_refuses_bad_manifests(tmp_path, change):
    data = _take(tmp_path).to_dict()
    change(data)
    with pytest.raises(ValueError):
        Take.from_dict(data, tmp_path)


def test_write_is_atomic_and_leaves_no_temp_file(tmp_path):
    take = _take(tmp_path)
    take.write()
    take.status = Status.COMPLETE
    take.write()
    assert sorted(p.name for p in tmp_path.iterdir()) == ["20261209_152951_take.json"]
    assert read_take(take.manifest_path).status is Status.COMPLETE


def test_write_needs_the_fpv_start(tmp_path):
    take = _take(tmp_path)
    take.cameras[FPV].start = None
    with pytest.raises(ValueError, match="FPV start"):
        take.write()


def test_complete_needs_a_confirmed_stop_and_every_file(tmp_path):
    cam = _tpv(tmp_path)
    assert cam.complete
    cam.files.append(TakeFile("100GOPRO/GX020045.MP4"))  # chapter not downloaded
    assert not cam.complete
    assert not _tpv(tmp_path, stop=None).complete
    assert not _tpv(tmp_path, outcome=Outcome.UNKNOWN).complete


def test_finish_marks_a_failed_tpv_download_incomplete(tmp_path):
    take = _take(tmp_path)
    tpv = take.cameras[TPV]
    tpv.files[0].downloaded = False
    tpv.download_error = "connection reset"
    take.finish()
    assert take.status is Status.INCOMPLETE
    take.cameras[TPV] = _tpv(tmp_path)
    take.finish()
    assert take.status is Status.COMPLETE


def test_finish_ignores_a_tpv_that_never_started(tmp_path):
    take = _take(tmp_path)
    take.cameras[TPV] = _tpv(
        tmp_path, outcome=Outcome.NOT_STARTED, start=None, stop=None, files=[]
    )
    take.finish()
    assert take.status is Status.COMPLETE
