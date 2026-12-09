import argparse
import json
from pathlib import Path

import pytest

from sw import shotcut_watermark as w
from sw.shotcut_pipeline import EditSettings


def test_parse_flash_windows_and_format():
    assert w.parse_flash_windows("2-4, 8.5-10") == ((2.0, 4.0), (8.5, 10.0))
    assert w.parse_flash_windows("") == ()
    assert w.format_flash_windows(((2, 4.5),)) == "2-4.5"
    with pytest.raises(ValueError, match="flash window"):
        w.parse_flash_windows("4-4")


def test_format_and_optional_float():
    assert w._optional_float(" ", "x") is None
    assert w._optional_float(2, "x") == 2
    with pytest.raises(ValueError, match="x"):
        w._optional_float("no", "x")


def test_motion_slowdowns_cover_each_keyframe_interval(tmp_path):
    motion_dir = tmp_path / "motion"
    motion_dir.mkdir()
    (motion_dir / "design.yaml").write_text(
        "keyframes:\n- t: 0\n- t: 2\n- t: 6\n- t: 10\n"
    )
    (motion_dir / "motion.json").write_text(
        json.dumps({"duration_s": 12, "design_duration_s": 10})
    )
    actual = w.motion_slowdowns("motion", 70, tmp_path, 0.5)
    expected = ((0.86, 2.54), (3.62, 6.98), (8.42, 11.78))
    assert len(actual) == len(expected)
    for actual_window, expected_window in zip(actual, expected):
        assert actual_window == pytest.approx(expected_window)


def test_motion_slowdowns_reject_invalid_percent(tmp_path):
    with pytest.raises(ValueError, match="between 0 and 100"):
        w.motion_slowdowns("motion", 101, tmp_path)


def test_settings_for_recording_uses_the_slider_values(tmp_path, monkeypatch):
    motion_dir = tmp_path / "motion"
    motion_dir.mkdir()
    (motion_dir / "design.yaml").write_text("keyframes:\n- t: 0\n- t: 10\n")
    config = tmp_path / "config.json"
    config.write_text(json.dumps({"slow_motion_percent": 70, "exposure": 0.6}))
    monkeypatch.setattr(w, "CONFIG_FILE", config)
    monkeypatch.setattr(w, "load_config", lambda: w.json.loads(config.read_text()))

    stored = w.settings_for_recording(None, None, "motion", 0.0, tmp_path)
    assert stored.exposure == 0.6
    assert stored.slowdowns == (pytest.approx((1.5, 8.5)),)

    chosen = w.settings_for_recording(
        None, None, "motion", 0.0, tmp_path, slow_motion_percent=50, exposure=-1.2
    )
    assert chosen.exposure == -1.2
    assert chosen.slowdowns == (pytest.approx((2.5, 7.5)),)


def test_settings_from_defaults_and_custom_paths():
    assert w.settings_from({}) == EditSettings()
    s = w.settings_from(
        {
            "flash_windows": "3-4",
            "speed": "0.5",
            "chunks": "2",
            "fadein_image": "in.png",
            "fadeout_image": "out.png",
        }
    )
    assert s.slowdowns == () and s.fadein_image == Path("in.png")
    assert s.flash_windows == ((3.0, 4.0),)
    with pytest.raises(ValueError, match="smoothing"):
        w.settings_from({"smoothing": "bad"})
    with pytest.raises(ValueError, match="chunks"):
        w.settings_from({"chunks": "1.5"})


def test_settings_from_output_profile_and_effect_toggles():
    settings = w.settings_from(
        {
            "output_fps": "30",
            "output_width": "1920",
            "output_height": "1080",
            "flash_enabled": "false",
            "fades_enabled": False,
        }
    )
    assert (settings.output_fps, settings.output_width, settings.output_height) == (
        30,
        1920,
        1080,
    )
    assert not settings.flash_enabled and not settings.fades_enabled


def test_config_load_save_merges_and_tolerates_errors(tmp_path):
    cfg = tmp_path / "config.json"
    assert w.load_config(cfg) == {}
    cfg.write_text("not json")
    assert w.load_config(cfg) == {}
    cfg.write_text(json.dumps({"folder": "keep", "speed": 0.2}))
    w.save_config({"speed": 0.4}, cfg)
    assert json.loads(cfg.read_text()) == {"folder": "keep", "speed": 0.4}
    cfg.write_text("[]")
    assert w.load_config(cfg) == {}


@pytest.mark.parametrize(
    "original, expected",
    [
        ("x_original.mp4", "x_watermarked.mp4"),
        ("x.mp4", "x_watermarked.mp4"),
        (
            "20261209_152951_fpv_GX010123_original.mp4",
            "20261209_152951_fpv_GX010123_watermarked.mp4",
        ),
    ],
)
def test_watermarked_name(original, expected):
    assert w.watermarked_name(Path(original)).name == expected


def test_add_watermark_delegates(monkeypatch, tmp_path):
    called = {}
    monkeypatch.setattr(
        w,
        "edit_clip",
        lambda *args, **kwargs: called.update(args=args, kwargs=kwargs) or args[1],
    )
    monkeypatch.setattr(
        w, "load_config", lambda *a, **k: {}
    )  # No extra watermark image in the config
    out = w.add_watermark(tmp_path / "in.mp4", tmp_path / "out.mp4")
    assert out.name == "out.mp4" and called["args"][2] == w.watermarks_for(None)


def test_batch_skips_existing_and_supports_redo(monkeypatch, tmp_path):
    first = tmp_path / "a_original.mp4"
    first.touch()
    existing = tmp_path / "a_watermarked.mp4"
    existing.touch()
    second = tmp_path / "b_original.mp4"
    second.touch()
    calls = []
    monkeypatch.setattr(w, "add_watermark", lambda *args: calls.append(args) or args[1])
    assert w.batch(tmp_path, EditSettings(), jobs=1) == [
        second.with_name("b_watermarked.mp4")
    ]
    assert len(calls) == 1
    w.batch(tmp_path, EditSettings(), redo=True, jobs=2)
    assert len(calls) == 3


def test_batch_skips_tpv_originals(monkeypatch, tmp_path):
    fpv = tmp_path / "20261209_152951_fpv_GX010123_original.mp4"
    tpv = tmp_path / "20261209_152951_tpv_GX010045_original.mp4"
    fpv.touch()
    tpv.touch()
    calls = []
    monkeypatch.setattr(w, "add_watermark", lambda *args: calls.append(args) or args[1])
    assert w.batch(tmp_path, EditSettings(), jobs=1) == [w.watermarked_name(fpv)]
    assert [c[0] for c in calls] == [fpv]


def test_settings_values_only_overrides_explicit_flags():
    args = argparse.Namespace(
        **{
            name: None
            for name in (
                "exposure",
                "speed",
                "clip_start",
                "clip_length",
                "smoothing",
                "chunks",
                "fadein_image",
                "fadeout_image",
                "soundtrack",
                "soundtrack_start",
            )
        }
    )
    args.speed = 0.7
    assert w._settings_values(args, {"speed": 0.2, "chunks": 3}) == {
        "speed": 0.7,
        "chunks": 3,
    }


def test_save_config_write_failure_is_logged(monkeypatch, tmp_path):
    monkeypatch.setattr(
        Path, "write_text", lambda *a, **k: (_ for _ in ()).throw(OSError("nope"))
    )
    w.save_config({}, tmp_path / "config.json")
