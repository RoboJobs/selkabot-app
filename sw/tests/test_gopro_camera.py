"""Tests for GoProCamera (one wired GoPro) and serial discovery helpers."""

import asyncio
from types import SimpleNamespace

import pytest
from open_gopro.models.constants import constants

from sw.camera import gopro_camera as gc
from sw.camera import hero10_table as table
from sw.camera.models import model_by_name

HERO10 = model_by_name("hero10")


class Resp:
    def __init__(self, ok=True, data=None):
        self.ok = ok
        self.status = "ok" if ok else "bad"
        self.identifier = "fake"
        self.data = data


class FakeWired:
    """Logs commands; settings are accepted and read back as set."""

    def __init__(self, serial):
        self.identifier = serial or "C3461324698034"
        self.log: list[str] = []
        self.state: dict = {}
        self.files = {"GX010001.MP4"}
        self.http_command = SimpleNamespace(
            get_camera_info=self._camera_info,
            set_preview_stream=self._preview,
            set_date_time=self._ok("set_date_time"),
            load_preset_group=self._ok("load_preset"),
            set_shutter=self._shutter,
            get_media_list=self._media,
            download_file=self._download,
            set_keep_alive=self._ok("keep_alive"),
            set_digital_zoom=self._ok("zoom"),
            get_camera_state=self._state,
        )
        self.http_setting = SimpleNamespace(
            video_resolution=SimpleNamespace(set=self._ok("resolution")),
            frames_per_second=SimpleNamespace(set=self._ok("fps")),
            video_lens=SimpleNamespace(set=self._ok("lens")),
        )

    async def open(self, timeout=None, retries=None):
        self.log.append("open")

    async def _get_json(self, message, **kwargs):
        # Raw settings (HttpSetting) go through here.
        self.log.append(message.build_url(**kwargs))
        return Resp(self.setting_ok)

    setting_ok = True

    async def close(self):
        self.log.append("close")

    def _ok(self, name):
        async def command(*args, **kwargs):
            self.log.append(name)
            return Resp()

        return command

    async def _camera_info(self):
        return Resp(False)  # the HERO10 answers 404

    async def _preview(self, mode, port=None):
        self.log.append(
            "preview_on" if mode == constants.Toggle.ENABLE else "preview_off"
        )
        return Resp()

    async def _shutter(self, shutter):
        on = shutter == constants.Toggle.ENABLE
        self.log.append("shutter_on" if on else "shutter_off")
        if not on:
            self.files.add("GX010002.MP4")
        return Resp()

    async def _media(self):
        files = [SimpleNamespace(filename=f) for f in sorted(self.files)]
        return Resp(data=SimpleNamespace(files=files))

    async def _download(self, camera_file, local_file):
        self.log.append(f"download {camera_file}")
        return Resp()

    async def _state(self):
        return Resp(data={})


@pytest.fixture(autouse=True)
def fake_wired(monkeypatch):
    monkeypatch.setattr(gc, "WiredGoPro", FakeWired)


def _camera(**kw) -> gc.GoProCamera:
    spec = dict(role="tpv", model=HERO10, label="TPV camera", serial="123", port=8556)
    spec.update(kw)
    return gc.GoProCamera(gc.CameraSpec(**spec))


def run(coro):
    return asyncio.run(coro)


def commands(camera):
    return [c for c in camera.gopro.log if c not in ("open", "set_date_time")]


# -- serial helpers -------------------------------------------------------------


def test_same_camera_compares_the_last_three_digits():
    assert gc.same_camera("C3461324698123", "123")
    assert not gc.same_camera("C3461324698123", "124")


def test_pick_serial_returns_the_one_that_is_not_excluded():
    assert gc.pick_serial(["C346000000123", "C353000000456"], "456") == "C346000000123"


def test_pick_serial_explains_when_only_the_excluded_camera_is_found():
    with pytest.raises(RuntimeError, match="only the TPV camera"):
        gc.pick_serial(["C353000000456"], "456")


def test_pick_serial_refuses_to_guess_between_several():
    with pytest.raises(RuntimeError, match="--fpv-serial"):
        gc.pick_serial(["A000000111", "B000000222", "C000000456"], "456")


# -- spec -----------------------------------------------------------------------


def test_preview_pause_defaults_to_the_model_and_can_be_overridden():
    assert _camera().spec.pauses_preview is HERO10.pause_preview_while_recording
    assert _camera(pause_preview_while_recording=False).spec.pauses_preview is False


# -- connect ----------------------------------------------------------------------


def test_connect_without_mode_keeps_the_cameras_own_settings():
    camera = _camera()
    run(camera.connect(None))
    assert commands(camera) == ["preview_off", "load_preset", "preview_on"]


def test_connect_with_mode_applies_it_before_the_preview(monkeypatch):
    # The readback is covered in test_gopro_backend.py; only the order matters here.
    class Backend:
        def __init__(self, gopro, model, catalog):
            self.gopro = gopro

        async def apply_mode(self, mode):
            self.gopro.log.append(f"mode {mode.label}")

    monkeypatch.setattr(gc, "GoProBackend", Backend)
    camera = _camera()
    run(camera.connect(table.DEFAULT_MODE))
    assert commands(camera) == [
        "preview_off",
        "load_preset",
        f"mode {table.DEFAULT_MODE.label}",
        "preview_on",
    ]


def test_connect_without_preview_leaves_it_off():
    camera = _camera(preview=False)
    run(camera.connect(None))
    assert "preview_on" not in commands(camera)


# -- recording --------------------------------------------------------------------


def test_recording_pauses_and_resumes_the_preview():
    camera = _camera()

    async def take():
        await camera.connect(None)
        camera.gopro.log.clear()
        start = await camera.start_shutter()
        stop, files = await camera.stop_shutter()
        return start, stop, files

    start, stop, files = run(take())
    assert camera.gopro.log == [
        "preview_off",
        "shutter_on",
        "shutter_off",
        "preview_on",
    ]
    assert start.sent <= start.ok <= stop.sent <= stop.ok
    assert files == ["GX010002.MP4"]


def test_recording_keeps_the_preview_when_not_pausing():
    camera = _camera(pause_preview_while_recording=False)

    async def take():
        await camera.connect(None)
        camera.gopro.log.clear()
        await camera.start_shutter()
        await camera.stop_shutter()

    run(take())
    assert camera.gopro.log == ["shutter_on", "shutter_off"]


def test_preview_switched_off_during_a_paused_recording_stays_off_after():
    camera = _camera()

    async def take():
        await camera.connect(None)
        await camera.start_shutter()
        camera.gopro.log.clear()
        await camera.set_preview(False)  # deferred: the preview is paused
        await camera.stop_shutter()

    run(take())
    assert camera.gopro.log == ["shutter_off"]


def test_set_preview_when_idle_switches_the_stream():
    camera = _camera()

    async def toggle():
        await camera.connect(None)
        camera.gopro.log.clear()
        await camera.set_preview(False)
        await camera.set_preview(True)
        await camera.set_preview(True)  # already on: nothing sent

    run(toggle())
    assert camera.gopro.log == ["preview_off", "preview_on"]


def test_download_and_close():
    camera = _camera()

    async def go(tmp):
        await camera.connect(None)
        await camera.download("GX010002.MP4", tmp)
        await camera.close()

    run(go("x.mp4"))
    assert "download GX010002.MP4" in camera.gopro.log
    assert camera.gopro.log[-1] == "close"


def test_pick_serial_says_when_no_camera_is_found_at_all():
    with pytest.raises(RuntimeError, match="no GoPro found on USB"):
        gc.pick_serial([], "456")


# -- beeps --------------------------------------------------------------------------

HERO13 = model_by_name("hero13")


def test_connect_sets_the_beeps_before_selecting_video():
    camera = _camera(beeps="off")
    run(camera.connect(None))
    assert commands(camera) == [
        "preview_off",
        "gopro/camera/setting?setting=87&option=0",
        "load_preset",
        "preview_on",
    ]


def test_hero13_beeps_use_its_own_setting_at_full_volume():
    camera = _camera(model=HERO13, beeps="high")
    run(camera.connect(None))
    assert "gopro/camera/setting?setting=216&option=100" in commands(camera)


def test_a_model_that_cannot_mute_uses_its_quietest_level(caplog):
    camera = _camera(model=HERO13, beeps="off")
    run(camera.connect(None))
    assert "gopro/camera/setting?setting=216&option=70" in commands(camera)
    assert "cannot set its beeps to off; using low" in caplog.text


def test_no_beep_level_leaves_the_camera_alone():
    camera = _camera()
    run(camera.connect(None))
    assert not [c for c in commands(camera) if "setting=" in c]


def test_a_refused_beep_setting_does_not_stop_the_connect(monkeypatch, caplog):
    monkeypatch.setattr(FakeWired, "setting_ok", False)
    camera = _camera(beeps="off")
    run(camera.connect(None))
    assert camera.connected and commands(camera)[-1] == "preview_on"
    assert "Could not set the beeps of TPV camera" in caplog.text


def _state_with(value):
    async def get_camera_state():
        return SimpleNamespace(
            ok=True, status="ok", identifier="fake", data={87: value}
        )

    return get_camera_state


def test_a_beep_volume_already_set_is_not_written_again():
    camera = _camera(beeps="high")
    camera._gopro = FakeWired("C3461324698034")
    camera.gopro.http_command.get_camera_state = _state_with(100)
    run(camera._set_beeps())
    assert not [c for c in commands(camera) if "setting=87" in c]


def test_a_different_beep_volume_is_written(caplog):
    camera = _camera(beeps="high")
    camera._gopro = FakeWired("C3461324698034")
    camera.gopro.http_command.get_camera_state = _state_with(0)
    run(camera._set_beeps())
    assert "gopro/camera/setting?setting=87&option=100" in commands(camera)


def test_an_unreadable_beep_volume_is_written_as_before():
    camera = _camera(beeps="high")
    camera._gopro = FakeWired("C3461324698034")
    run(camera._set_beeps())  # FakeWired has no get_camera_state: unreadable
    assert "gopro/camera/setting?setting=87&option=100" in commands(camera)


def _refusing_shutter(camera, refusals):
    """The camera refuses the first `refusals` starts with an error, then accepts."""
    calls = []

    async def set_shutter(shutter):
        calls.append(shutter)
        ok = len(calls) > refusals
        return Resp(ok=ok)

    camera.gopro.http_command.set_shutter = set_shutter
    return calls


@pytest.fixture
def no_wait(monkeypatch):
    waits = []

    async def fake_wait(seconds):
        waits.append(seconds)

    monkeypatch.setattr(gc, "_wait", fake_wait)
    return waits


def test_a_refused_start_is_tried_again(no_wait):
    camera = _camera()
    run(camera.connect(None))
    no_wait.clear()  # the connect's clock sync waits too
    calls = _refusing_shutter(camera, refusals=1)
    times = run(camera.start_shutter())
    assert len(calls) == 2 and camera.recording
    assert no_wait == [gc.SHUTTER_RETRY_DELAY_S]
    assert times.ok >= times.sent


def test_a_start_refused_every_time_fails_and_restores_the_preview(no_wait):
    camera = _camera()
    run(camera.connect(None))
    calls = _refusing_shutter(camera, refusals=99)
    with pytest.raises(RuntimeError):
        run(camera.start_shutter())
    assert len(calls) == gc.SHUTTER_ATTEMPTS
    assert not camera.recording
    assert camera.gopro.log[-1] == "preview_on"  # the paused preview comes back


def test_a_lost_connection_is_not_retried(no_wait):
    camera = _camera()
    run(camera.connect(None))
    calls = []

    async def broken(shutter):
        calls.append(shutter)
        raise ConnectionError("no route to camera")

    camera.gopro.http_command.set_shutter = broken
    with pytest.raises(ConnectionError):
        run(camera.start_shutter())
    assert len(calls) == 1


# -- anti-flicker -------------------------------------------------------------------


def test_connect_sets_the_anti_flicker_before_selecting_video():
    camera = _camera(anti_flicker="60Hz")
    run(camera.connect(None))
    assert commands(camera) == [
        "preview_off",
        "gopro/camera/setting?setting=134&option=2",
        "load_preset",
        "preview_on",
    ]


def test_hero13_anti_flicker_50hz():
    camera = _camera(model=HERO13, anti_flicker="50Hz")
    run(camera.connect(None))
    assert "gopro/camera/setting?setting=134&option=3" in commands(camera)


def test_an_anti_flicker_already_set_is_not_written_again(caplog):
    caplog.set_level("INFO")
    camera = _camera(anti_flicker="60Hz")
    camera._gopro = FakeWired("C3461324698034")

    async def get_camera_state():
        return SimpleNamespace(ok=True, status="ok", identifier="f", data={134: 2})

    camera.gopro.http_command.get_camera_state = get_camera_state
    run(camera._set_anti_flicker())
    assert not [c for c in commands(camera) if "setting=134" in c]
    assert "anti-flicker: 60Hz (already set)" in caplog.text


def test_a_refused_anti_flicker_does_not_stop_the_connect(monkeypatch, caplog):
    monkeypatch.setattr(FakeWired, "setting_ok", False)
    camera = _camera(anti_flicker="60Hz")
    run(camera.connect(None))
    assert camera.connected and commands(camera)[-1] == "preview_on"
    assert "Could not set the anti-flicker of TPV camera" in caplog.text
