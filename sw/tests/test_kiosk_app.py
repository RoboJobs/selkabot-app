"""The customer screen's controller, window and its wiring into the livestream app.

The controller tests run without a display (fake timers). The window and app
tests build real Tk widgets and are skipped without a display.
"""

from __future__ import annotations

import gc
import queue
import tkinter as tk
from pathlib import Path

import pytest

from sw import livestream as l
from sw.kiosk import consent
from sw.kiosk import journal as j
from sw.kiosk import state as st
from sw.kiosk.controller import KioskConfig, KioskController, kiosk_config

STAMP = "20261211_143005"
ALL_REQUIRED = {"recording": True, "overseas_transfer": True, "age_14": True}


class Timers:
    def __init__(self):
        self.pending = {}
        self.next_id = 0

    def schedule(self, ms, fn):
        self.next_id += 1
        self.pending[self.next_id] = (ms, fn)
        return self.next_id

    def cancel(self, timer_id):
        self.pending.pop(timer_id, None)

    def fire(self):
        (timer_id, (_, fn)), *_ = self.pending.items()
        del self.pending[timer_id]
        fn()


@pytest.fixture
def ctl(tmp_path):
    timers = Timers()
    released = []
    controller = KioskController(
        j.Journal(tmp_path / "data"),
        KioskConfig(enabled=True, data_dir=tmp_path / "data"),
        timers.schedule,
        timers.cancel,
        released.append,
    )
    controller.timers = timers
    controller.released = released
    return controller


def journal_events(tmp_path):
    return [line["ev"] for line in j.read_all([tmp_path / "data"])]


# Config ------------------------------------------------------------------------


def test_kiosk_config_defaults_and_values(tmp_path):
    assert not kiosk_config(None).enabled
    cfg = kiosk_config(
        {"enabled": True, "data_dir": "~/x", "qr_timeout_s": 30, "idle_timeout_s": -1}
    )
    assert cfg.enabled and cfg.data_dir == Path.home() / "x"
    assert cfg.qr_timeout_s == 30 and cfg.idle_timeout_s == 60


# Controller --------------------------------------------------------------------


def test_controller_journals_writes_consent_and_releases(ctl, tmp_path):
    clip_dir = tmp_path / "videos"
    ctl.write_consent(clip_dir, STAMP, consent.PENDING)
    ctl.event(st.Ev.RECORDING_STARTED, {"id": "s1", "stamp": STAMP,
                                        "clip_dir": clip_dir})  # fmt: skip
    ctl.event(st.Ev.RECORDING_STOPPED)
    assert ctl.state.screen is st.Screen.TERMS
    ctl.event(st.Ev.TERMS_ACCEPT, ALL_REQUIRED)
    data = consent.read_consent(consent.consent_path(clip_dir, STAMP))
    assert data["status"] == consent.ACCEPTED
    assert data["consent"]["recording"] is True
    assert ctl.released == [STAMP]
    events = journal_events(tmp_path)
    assert events[0] == "app_started"
    assert "terms_answered" in events


def test_idle_timer_declines_and_returns_to_welcome(ctl, tmp_path):
    clip_dir = tmp_path / "videos"
    ctl.event(st.Ev.RECORDING_STARTED, {"id": "s1", "stamp": STAMP,
                                        "clip_dir": clip_dir})  # fmt: skip
    assert not ctl.timers.pending  # no timer while filming
    ctl.event(st.Ev.RECORDING_STOPPED)
    assert [ms for ms, _ in ctl.timers.pending.values()] == [60000]
    ctl.touched()
    assert len(ctl.timers.pending) == 1  # restarted, not doubled
    ctl.timers.fire()
    assert ctl.state.screen is st.Screen.WELCOME
    data = consent.read_consent(consent.consent_path(clip_dir, STAMP))
    assert data["status"] == consent.DECLINED


def test_consent_write_failure_is_reported(ctl, tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("x")
    assert not ctl.write_consent(blocker / "sub", STAMP, consent.PENDING)
    assert any("Consent file" in e for e in ctl.errors)
    assert "consent_write_failed" in journal_events(tmp_path)


def test_render_failure_never_raises(ctl):
    def broken(_k):
        raise RuntimeError("tk gone")

    ctl.render = broken
    ctl.event(st.Ev.NEW_CUSTOMER, "s9")
    assert ctl.state.screen is st.Screen.SURVEY


def test_status_text(ctl):
    ctl.event(st.Ev.NEW_CUSTOMER, "s9")
    assert ctl.status_text() == "Customer screen: survey 1 (s9)"


# Post-processor upload gate ------------------------------------------------------


def _postprocessor(monkeypatch, gate, uploads):
    monkeypatch.setattr(l.shotcut_watermark, "add_watermark", lambda *a, **k: None)
    monkeypatch.setattr(
        l.shotcut_watermark, "settings_for_recording", lambda *a, **k: None
    )
    monkeypatch.setattr(l, "upload_video", lambda path, key: uploads.append(key))
    monkeypatch.setattr(l, "public_url", lambda key: f"https://v/{key}")
    events = queue.Queue()
    held, done = [], []
    pp = l.PostProcessor(
        True, events, done.append, lambda c, e: None, upload_gate=gate,
        on_held=held.append,
    )  # fmt: skip
    return pp, events, held, done


def test_held_clip_uploads_only_after_consent(monkeypatch, tmp_path):
    uploads = []
    gate = lambda c: consent.upload_allowed(c.watermarked, False)  # noqa: E731
    pp, events, held, done = _postprocessor(monkeypatch, gate, uploads)
    clip = l.Clip(
        tmp_path / f"{STAMP}_fpv_GX01_original.mp4",
        tmp_path / f"{STAMP}_fpv_GX01_watermarked.mp4",
        tmp_path / "q.png", "event/x.mp4", [], None, None,
    )  # fmt: skip
    consent.write_consent(tmp_path, STAMP, consent.PENDING)
    pp.submit(clip)
    events.get(timeout=5)()
    assert held == [clip] and uploads == []
    pp.submit_upload(clip)  # released too early: still refused
    consent.write_consent(tmp_path, STAMP, consent.ACCEPTED)
    pp.submit_upload(clip)
    pp.stop()
    pp._thread.join(5)
    while not events.empty():
        events.get_nowait()()
    assert uploads == ["event/x.mp4"]
    assert done[0].url == "https://v/event/x.mp4"


def test_missing_consent_file_blocks_in_strict_mode(tmp_path):
    video = tmp_path / f"{STAMP}_fpv_GX01_watermarked.mp4"
    assert consent.upload_allowed(video)
    assert not consent.upload_allowed(video, False)


# Window and app (need a display) ----------------------------------------------------


@pytest.fixture
def root():
    try:
        tk_root = tk.Tk()
    except tk.TclError:
        pytest.skip("no display available for Tk")
    yield tk_root
    gc.collect()
    try:
        tk_root.destroy()
    except tk.TclError:
        pass


@pytest.mark.gui
def test_window_draws_every_screen_in_both_languages(root, ctl, tmp_path):
    from sw.kiosk.window import KioskWindow

    qr = tmp_path / "qr.png"
    l.make_qr("https://example.com/x.mp4", qr)
    window = KioskWindow(root, ctl.event, ctl.touched)
    ctl.render = window.render
    for lang in ("ko", "en"):
        ctl.state = st.initial()
        window._key = None
        window.render(ctl.state)
        ctl.event(st.Ev.RECORDING_STARTED, {"id": f"s_{lang}", "stamp": STAMP,
                                            "clip_dir": tmp_path})  # fmt: skip
        ctl.event(st.Ev.LANGUAGE, lang)
        ctl.event(st.Ev.RECORDING_STOPPED)
        root.update()
        ctl.event(st.Ev.TERMS_DECLINE, {})
        ctl.event(st.Ev.DECLINED_BACK)
        root.update()
        # The window's own "agree to all" + "continue" buttons.
        for var in window._ticks.values():
            var.set(True)
        window._accept()
        assert ctl.state.screen is st.Screen.SURVEY
        ctl.event(st.Ev.VIDEO_READY, {"stamp": STAMP, "url": "https://u",
                                      "qr": qr, "key": "k"})  # fmt: skip
        for _ in range(len(st.q.CHOICE_QUESTIONS)):
            root.update()
            ctl.event(st.Ev.ANSWER, (True, {}))
        assert ctl.state.screen is st.Screen.QR
        root.update()
        ctl.event(st.Ev.QR_DONE)
        root.update()
    window.destroy()


@pytest.mark.gui
def test_window_draws_the_loading_circle_and_the_preview(root, ctl, tmp_path):
    from sw.kiosk.window import KioskWindow

    window = KioskWindow(root, ctl.event, ctl.touched)
    ctl.render = window.render
    for lang in ("ko", "en"):
        ctl.state = st.initial(preview=True)
        window._key = None
        window.render(ctl.state)
        ctl.event(st.Ev.RECORDING_STARTED, {"id": f"s_{lang}", "stamp": STAMP,
                                            "clip_dir": tmp_path})  # fmt: skip
        ctl.event(st.Ev.LANGUAGE, lang)
        ctl.event(st.Ev.RECORDING_STOPPED)
        assert ctl.state.screen is st.Screen.PROCESSING
        for _ in range(3):  # the circle turns
            root.after(40)
            root.update()
        ctl.event(st.Ev.VIDEO_RENDERED, {"stamp": STAMP, "path": "/v/x.mp4"})
        ctl.event(st.Ev.PLAYER_EXITED)
        root.update()
        assert ctl.state.screen is st.Screen.PREVIEW
        continue_ = "계속" if lang == "ko" else "Continue"
        next(b for b in _buttons(window.window) if b.cget("text") == continue_).invoke()
        assert ctl.state.screen is st.Screen.TERMS
        root.update()
    window.destroy()


@pytest.mark.gui
def test_keypad_answers_the_price_question(root, ctl, tmp_path):
    from sw.kiosk.window import KioskWindow

    window = KioskWindow(root, ctl.event, ctl.touched)
    ctl.render = window.render
    ctl.event(st.Ev.NEW_CUSTOMER, "s1")
    root.update()
    buttons = _buttons(window.window)
    next(b for b in buttons if b.cget("text") == "기타").invoke()
    root.update()
    for key in ("7", "0", "0", "0"):
        next(b for b in _buttons(window.window) if b.cget("text") == key).invoke()
    next(b for b in _buttons(window.window) if b.cget("text") == "확인").invoke()
    answers = ctl.state.session.answers
    assert answers["fair_price_krw"] == 7000 and answers["fair_price_other"] is True
    window.destroy()


def _buttons(widget):
    found = []
    for child in widget.winfo_children():
        if isinstance(child, tk.Button):
            found.append(child)
        found.extend(_buttons(child))
    return found


@pytest.mark.gui
def test_app_flow_record_consent_upload(root, tmp_path, monkeypatch):
    from sw.tests.test_livestream_robot import FakeController, pump

    monkeypatch.setattr(
        l, "PreviewReader",
        lambda *a, **k: type("P", (), {"start": lambda s: None, "stop": lambda s: None,
                                       "latest_frame": lambda s: None})(),
    )  # fmt: skip
    monkeypatch.setattr(l, "sync_uploads", lambda *a, **k: None)
    monkeypatch.setattr(l, "public_url", lambda key: f"https://v/{key}")
    monkeypatch.setattr(l.shotcut_watermark, "add_watermark", lambda *a, **k: None)
    monkeypatch.setattr(
        l.shotcut_watermark, "settings_for_recording", lambda *a, **k: None
    )
    monkeypatch.setattr(l.two_camera, "render_two_camera", lambda *a, **k: None)
    uploads = []
    monkeypatch.setattr(l, "upload_video", lambda path, key: uploads.append(key))
    log: list = []
    controller = FakeController(tmp_path, log)
    ui = l.LivestreamApp(
        root, controller, upload=True, folder="default", image="",
        fadein_image="", fadeout_image="", config_file=tmp_path / "config.json",
        kiosk=KioskConfig(enabled=True, data_dir=tmp_path / "data"),
    )  # fmt: skip
    try:
        controller.resolve("connect", "GP-TEST")
        pump(ui)
        ui._on_record()
        stamp = ui._takes.take.stamp
        clip_dir = tmp_path / "default"
        path = consent.consent_path(clip_dir, stamp)
        assert consent.read_consent(path)["status"] == consent.PENDING
        assert ui.kiosk.state.screen is st.Screen.RECORDING
        controller.resolve("start_recording", None)
        pump(ui)
        ui._on_record()
        controller.resolve("stop_recording", l.StoppedRecording(["GX010001.MP4"]))
        pump(ui)
        assert ui.kiosk.state.screen is st.Screen.TERMS
        base = f"{stamp}_fpv_GX010001"
        clip = l.Clip(
            clip_dir / f"{base}_original.mp4", clip_dir / f"{base}_watermarked.mp4",
            clip_dir / f"{base}_qr.png", f"default/{base}_watermarked.mp4", [],
            None, None,
        )  # fmt: skip
        controller.resolve("download", [clip])
        pump(ui)
        assert ui._qr_window is None  # the QR goes to the customer screen instead
        # Not before the upload: an early scan would get the bucket's 404 page.
        assert ui.kiosk.state.session.video is None
        ui.postprocessor.submit_job(lambda: None)
        for _ in range(50):
            pump(ui)
            if ui._held:
                break
        assert uploads == [] and stamp in ui._held
        ui.kiosk.event(st.Ev.TERMS_ACCEPT, ALL_REQUIRED)
        assert consent.read_consent(path)["status"] == consent.ACCEPTED
        ui.postprocessor.stop()
        ui.postprocessor._thread.join(5)
        pump(ui)
        assert uploads == [clip.key]
        assert ui.kiosk.state.session.video.key == clip.key  # QR once uploaded
        events = journal_events(tmp_path)
        assert "session_opened" in events and "video" in events
    finally:
        ui._on_close()


@pytest.mark.gui
def test_window_opens_only_when_the_recording_stops(root, ctl, tmp_path):
    from sw.kiosk.window import KioskWindow

    window = KioskWindow(root, ctl.event, ctl.touched)
    ctl.render = window.render
    window.render(ctl.state)
    root.update()
    assert window.window.state() == "withdrawn"
    ctl.event(st.Ev.RECORDING_STARTED, {"id": "s1", "stamp": STAMP,
                                        "clip_dir": tmp_path})  # fmt: skip
    root.update()
    assert window.window.state() == "withdrawn"
    ctl.event(st.Ev.RECORDING_STOPPED)
    root.update()
    assert window.window.state() == "normal"
    # The close button ends the session and hides the window.
    window.window.protocol("WM_DELETE_WINDOW")  # still set
    ctl.event(st.Ev.WINDOW_CLOSED)
    root.update()
    assert window.window.state() == "withdrawn"
    assert ctl.state.session is None
    window.destroy()


@pytest.mark.gui
def test_min_height_follows_the_window_width(root, tmp_path, monkeypatch):
    """With the customer row added, the minimum for the narrowest width is
    taller than a 1280x800 screen. The window's minimum is for its current
    width instead, so a wide window can still be fitted to that screen."""
    from sw.tests.test_livestream_robot import FakeController, pump

    monkeypatch.setattr(
        l, "PreviewReader",
        lambda *a, **k: type("P", (), {"start": lambda s: None, "stop": lambda s: None,
                                       "latest_frame": lambda s: None})(),
    )  # fmt: skip
    ui = l.LivestreamApp(
        root, FakeController(tmp_path, []), upload=False, folder="default",
        image="", fadein_image="", fadeout_image="",
        config_file=tmp_path / "config.json",
        kiosk=KioskConfig(enabled=True, data_dir=tmp_path / "data"),
    )  # fmt: skip
    try:
        pump(ui)
        narrow = ui._min_width
        ui._update_minimum_size(narrow)
        narrow_min = root.minsize()[1]
        ui._update_minimum_size(1280)
        wide_min = root.minsize()[1]
        assert wide_min < narrow_min
        assert root.minsize()[0] == narrow  # the width limit itself stays
        # Under the 1280x800 screen's room for the window's contents.
        assert wide_min < 700
    finally:
        ui._on_close()


def _app_after_download(root, tmp_path, monkeypatch, kiosk: bool):
    """An app whose take is recorded and downloaded; nothing is processed."""
    from sw.tests.test_livestream_robot import FakeController, pump

    monkeypatch.setattr(
        l, "PreviewReader",
        lambda *a, **k: type("P", (), {"start": lambda s: None, "stop": lambda s: None,
                                       "latest_frame": lambda s: None})(),
    )  # fmt: skip
    monkeypatch.setattr(l, "sync_uploads", lambda *a, **k: None)
    monkeypatch.setattr(l, "public_url", lambda key: f"https://v/{key}")
    controller = FakeController(tmp_path, [])
    ui = l.LivestreamApp(
        root, controller, upload=True, folder="default", image="",
        fadein_image="", fadeout_image="", config_file=tmp_path / "config.json",
        kiosk=KioskConfig(enabled=True, data_dir=tmp_path / "data") if kiosk else None,
    )  # fmt: skip
    ui.postprocessor.submit = lambda clip: None  # processed by hand below
    controller.resolve("connect", "GP-TEST")
    pump(ui)
    ui._on_record()
    stamp = ui._takes.take.stamp
    controller.resolve("start_recording", None)
    pump(ui)
    ui._on_record()
    controller.resolve("stop_recording", l.StoppedRecording(["GX010001.MP4"]))
    pump(ui)
    base = f"{stamp}_fpv_GX010001"
    clip_dir = tmp_path / "default"
    clip = l.Clip(
        clip_dir / f"{base}_original.mp4", clip_dir / f"{base}_watermarked.mp4",
        clip_dir / f"{base}_qr.png", f"default/{base}_watermarked.mp4", [],
        None, None,
    )  # fmt: skip
    controller.resolve("download", [clip])
    pump(ui)
    return ui, clip


@pytest.mark.gui
def test_failed_processing_ends_the_wait(root, tmp_path, monkeypatch):
    ui, clip = _app_after_download(root, tmp_path, monkeypatch, kiosk=True)
    try:
        ui.kiosk.event(st.Ev.TERMS_ACCEPT, ALL_REQUIRED)
        while ui.kiosk.state.screen is st.Screen.SURVEY:
            ui.kiosk.event(st.Ev.SKIP)
        assert ui.kiosk.state.screen is st.Screen.WAIT
        ui._on_process_error(clip, RuntimeError("upload refused"))
        assert ui.kiosk.state.screen is st.Screen.NO_VIDEO
        assert ui.kiosk.state.session.video is None
    finally:
        ui._on_close()


@pytest.mark.gui
def test_qr_window_opens_once_uploaded(root, tmp_path, monkeypatch):
    ui, clip = _app_after_download(root, tmp_path, monkeypatch, kiosk=False)
    try:
        assert clip.qr_file.exists() and ui._qr_window is None
        ui._on_processed(
            l.Shared(video=clip.watermarked, url=f"https://v/{clip.key}",
                     qr=clip.qr_file)
        )  # fmt: skip
        assert ui._qr_window is not None and ui._qr_window.winfo_exists()
    finally:
        ui._on_close()
