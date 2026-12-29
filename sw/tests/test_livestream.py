import json
import queue
from pathlib import Path

import pytest

from sw import livestream as l
from sw.camera import gopro_camera


@pytest.mark.parametrize("name", ["", ".", "..", "a/b", "a\\b"])
def test_folder_error(name):
    assert l.folder_error(name)


def test_validation_helpers_and_config(tmp_path):
    assert l.folder_error("good") is None
    assert l.image_error("") is None
    assert l.image_error("dir/x.png")
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps({"folder": "clips", "image": "logo.png", "extra": 1}))
    assert l.load_config(cfg)[:2] == ("clips", "logo.png")
    l.save_config(cfg, "new", "", "in.png", "out.png")
    data = json.loads(cfg.read_text())
    assert data["extra"] == 1 and data["folder"] == "new"
    cfg.write_text("not json")
    assert l.load_config(cfg) == ("default", "", "", "")
    cfg.write_text(json.dumps({"folder": "../bad", "image": "dir/x"}))
    assert l.load_config(cfg) == ("default", "", "", "")


def test_effect_toggles_round_trip_in_shared_config(tmp_path):
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps({"flash_enabled": False, "fades_enabled": True}))
    assert l.load_effects(cfg) == (False, True)
    l.save_config(cfg, "clips", "", "", "", False, False)
    data = json.loads(cfg.read_text())
    assert data["flash_enabled"] is False
    assert data["fades_enabled"] is False


def test_check_and_postprocessor(monkeypatch):
    class Response:
        ok = False
        identifier = "x"
        status = "bad"

    with pytest.raises(RuntimeError, match="x failed"):
        gopro_camera._check(Response())
    events = queue.Queue()
    done = []
    errors = []
    monkeypatch.setattr(l.shotcut_watermark, "add_watermark", lambda *a, **k: None)
    monkeypatch.setattr(
        l.shotcut_watermark, "settings_for_recording", lambda *a, **k: None
    )
    pp = l.PostProcessor(False, events, done.append, lambda c, e: errors.append(e))
    clip = l.Clip(Path("a"), Path("b"), Path("q"), "k", [], None, None)
    pp.submit(clip)
    pp.stop()
    pp._thread.join(2)
    callback = events.get(timeout=1)
    callback()
    assert done[0].video == clip.watermarked and not errors


def test_postprocessor_error_and_upload(monkeypatch):
    events = queue.Queue()
    done = []
    errors = []
    monkeypatch.setattr(
        l.shotcut_watermark, "settings_for_recording", lambda *a, **k: None
    )
    monkeypatch.setattr(
        l.shotcut_watermark,
        "add_watermark",
        lambda *a, **k: (_ for _ in ()).throw(ValueError("bad edit")),
    )
    pp = l.PostProcessor(False, events, done.append, lambda c, e: errors.append((c, e)))
    clip = l.Clip(Path("a"), Path("b"), Path("q"), "k", [], None, None)
    pp.submit(clip)
    pp.stop()
    pp._thread.join(2)
    events.get(timeout=1)()
    assert isinstance(errors[0][1], ValueError)


def test_camera_property_and_check_success(tmp_path):
    gopro_camera._check(type("Response", (), {"ok": True})())
    camera = object.__new__(gopro_camera.GoProCamera)
    camera._gopro = "camera"
    assert camera.gopro == "camera"
    camera._gopro = None
    camera.spec = type("Spec", (), {"label": "FPV camera"})()
    with pytest.raises(AssertionError):
        camera.gopro


def test_preview_reader_latest_frame(monkeypatch):
    reader = l.PreviewReader(8554)
    reader._frame = "frame"
    assert reader.latest_frame() == "frame"
    assert reader.latest_frame() is None


def test_preview_frames_reach_the_display_and_other_readers(monkeypatch):
    from sw.robot.pose_observer import FrameHub

    reader = l.PreviewReader(8554)
    reader.hub = FrameHub("fpv", "preview", 0.0)

    class Capture:
        def __init__(self, *args):
            self.left = ["old", "new"]

        def read(self):
            if not self.left:
                reader.stop()
                return False, None
            return True, self.left.pop(0)

        def release(self):
            pass

    monkeypatch.setattr(l.cv2, "VideoCapture", Capture)
    reader._run()
    assert reader.latest_frame() == "new"
    assert reader.hub.wait_newer(0, 0).image == "new"
    assert reader.hub.wait_newer(0, 0).image == "new"  # not taken away


@pytest.mark.parametrize(
    ("width", "height", "expected"),
    [
        (1600, 450, "row"),  # wide: side by side
        (960, 540, "row"),  # 16:9 window: side by side shows bigger frames
        (700, 800, "column"),  # tall: stacked
        (480, 540, "column"),
        (0, 0, "row"),  # not laid out yet: any choice is fine
    ],
)
def test_preview_arrangement_picks_the_bigger_frames(width, height, expected):
    assert l.preview_arrangement(width, height) == expected
