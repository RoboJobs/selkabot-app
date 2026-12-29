"""GoPro livestream recorder — preview, record and download over USB.

Connects to a GoPro HERO10 over the wired (USB) interface with the Open GoPro SDK, shows
the camera's preview stream in a Tkinter window and lets the user start/stop video
recording. Each recorded clip is downloaded to the local computer as soon as recording
stops, into the folder named in the "Folder" text box (a subfolder of the output
directory, created if missing). The last folder and watermark image used are stored in
sw/livestream_config.json and restored on startup; without that file the folder is
"default" and no extra watermark image is used.

Threading model: - Main thread: Tkinter UI. Only this thread touches widgets. - Asyncio
thread: owns the WiredGoPro client; all camera commands run here. - Post-process thread:
watermarks (and optionally uploads) clips one at a time,   in the order they were
downloaded, so the camera is free to record meanwhile. - Frame thread: reads the UDP
preview stream with OpenCV, keeps latest frame. Results from the asyncio thread reach
the UI through a queue polled by Tk.

Notes:
- The preview stream is a low resolution live view; the recorded file is in
  the selected video mode (2.7K 16:9 at 60 fps, no zoom, Wide lens by default).
  Modes come from sw/camera/hero10_table.py and are chosen with the cascading
  ratio / resolution / fps / lens / zoom rows.
- The mode can only be changed while not recording or downloading. The
  preview stream is restarted around the change. The last accepted mode is
  saved in livestream_config.json.
- The preview is paused while recording. On HERO10 firmware H21.01.01.62.00,
  starting a recording while the USB preview is running kills the preview
  until the camera is power cycled. Stopping the preview first, and starting
  it again once the clip is written, avoids this.
- The SDK's StreamFeature uses BLE to start the preview stream, which is not
  available on WiredGoPro, so the HTTP preview command is used directly.

Usage:     uv run python -m sw.livestream [--output-dir videos] [--port 8554] [--no-
upload]
"""

from __future__ import annotations

import argparse
import asyncio
import concurrent.futures
import dataclasses
import functools
import json
import logging
import math
import os
import queue
import threading
import time
import tkinter as tk
from collections.abc import Callable, Coroutine
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from tkinter import messagebox, ttk
from typing import Any

import cv2
import numpy as np
from PIL import Image, ImageTk

from sw import shotcut_watermark, two_camera
from sw.camera import take
from sw.camera.clip_time import ClipTime, ClipTimeError, read_clip_time
from sw.camera.gopro_camera import (
    CameraSpec,
    GoProCamera,
    discover_serials,
    pick_serial,
)
from sw.camera.mode_persistence import load_mode, save_mode
from sw.camera.mode_picker import ModePicker
from sw.camera.models import DEFAULT_FPV_MODEL, MODELS, CameraModel, model_by_name
from sw.camera.modes import AXES, ModeCatalog, VideoMode
from sw.camera.rig_config import Overrides, TpvConfig, load_rig_config
from sw.camera.tpv_coordinator import TpvCoordinator
from sw.camera.tpv_state import Cmd as TpvCmd
from sw.camera.tpv_state import Ev as TpvEv
from sw.camera.tpv_state import (
    TpvState,
    can_cancel_preroll,
    can_preroll,
    can_reconnect,
    can_reset,
    can_set_preview,
    fpv_suffix,
)
from sw.camera.tpv_worker import Kind as ReportKind
from sw.camera.tpv_worker import Report
from sw.kiosk import consent as kiosk_consent
from sw.kiosk import state as ks
from sw.kiosk.controller import KioskConfig, KioskController, kiosk_config
from sw.kiosk.journal import Journal
from sw.kiosk.window import KioskWindow
from sw.robot import ui_state as us
from sw.robot.motion_runner import MotionRunner, RunnerState
from sw.robot.schema import (
    MotionConfig,
    RobotSettings,
    SchemaError,
    load_motion_config,
    robot_settings_from_dict,
)
from sw.sync_uploads import sync_uploads
from sw.uploader import make_qr, public_url, upload_video

logger = logging.getLogger(__name__)

# Silence ffmpeg's h264 decoder warnings (missing PPS/references) that are
# expected while joining the UDP stream mid-GOP. Read on first VideoCapture.
os.environ.setdefault("OPENCV_FFMPEG_LOGLEVEL", "-8")

DISCRETE_AXES: tuple[str, ...] = AXES[:-1]  # zoom is a slider, not buttons
ZOOM_MAX_PERCENT = 100

MODE_AXIS_TITLES: dict[str, str] = {
    "ratio": "Ratio",
    "resolution": "Resolution",
    "fps": "FPS",
    "lens": "Lens",
    "zoom": "Zoom",
}

DEFAULT_OUTPUT_DIR = Path(__file__).resolve().parents[1] / "videos"
DEFAULT_FOLDER = "default"
NO_UPLOAD_REASON = "uploads are off (--no-upload)"
DEFAULT_IMAGE = (
    ""  # Optional watermark, a file name in the current directory; "" means none
)
CONFIG_FILE = Path(__file__).resolve().parent / "livestream_config.json"
MOTIONS_DIR = Path(__file__).resolve().parent / "robot" / "motions"
ROBOT_CHECK_TIMEOUT_S = 20.0  # startup check; the SDK can hang on a dead link
ROBOT_REFRESH_TICKS = 30  # re-evaluate "at start" every ~0.5 s of _poll
# How long closing the window waits for the TPV camera before leaving it.
TPV_CLOSE_TIMEOUT_S = 5.0
TPV_STATUS_TICKS = 15  # refresh the TPV status (pre-roll timer) every ~0.25 s
DISPLAY_WIDTH = 960
VIDEO_MIN_HEIGHT = (
    180  # the preview never shrinks below this, so the controls stay visible
)
FLOW_PAD = 6  # gap between widgets in a _Flow
WINDOW_GUTTER = 8  # outer padding of the window's rows (padx=8)
# Narrowest the window may go: at this width every control row is at most two rows
# tall, which leaves room for the preview on a 480 px high screen.
MIN_WINDOW_WIDTH = 560


def _clip_start(path: Path) -> ClipTime | None:
    """The clip's start time from its timecode, or None (logged) if it has none.
    A missing timecode only means the TPV clip cannot be lined up by timecode."""
    try:
        return read_clip_time(path)
    except ClipTimeError as e:
        logger.warning("No clock timecode in %s: %s", path.name, e)
        return None


@dataclass
class Shared:
    """A downloaded clip after watermarking, upload and QR code creation."""

    video: Path
    url: str | None = None  # None when uploading is disabled
    qr: Path | None = None


@dataclass
class Clip:
    """A downloaded original waiting to be watermarked."""

    original: Path
    watermarked: Path
    qr_file: Path
    key: str  # Bucket key of the watermarked file, e.g. "<folder>/<name>.mp4"
    watermarks: list[tuple[Path, tuple[str, ...]]]
    fadein_image: Path | None
    fadeout_image: Path | None
    motion: str | None = None
    motion_offset_s: float = 0.0
    slow_motion_percent: float | None = None  # None: use the config file
    exposure: float | None = None  # stops; None: use the config file
    take_manifest: Path | None = None  # <stamp>_take.json of this clip's take


class PostProcessor:
    """Watermarks, and optionally uploads, clips one at a time on a background thread.

    Clips are handled in the order they were submitted, so recording and downloading can
    continue while earlier clips are still being processed. Results reach the UI through
    `events`, so the callbacks run on the Tk thread.
    """

    def __init__(
        self,
        upload: bool,
        events: queue.Queue[Callable[[], None]],
        on_done: Callable[[Shared], None],
        on_error: Callable[[Clip, Exception], None],
        upload_gate: Callable[[Clip], bool] | None = None,
        on_held: Callable[[Clip], None] | None = None,
        on_rendered: Callable[[Clip], None] | None = None,
    ) -> None:
        self.upload = upload
        self._events = events
        self._on_done = on_done
        self._on_error = on_error
        # With the customer screen on, a clip is uploaded only once its customer
        # accepted the terms; until then it is handed to on_held (Tk thread).
        self._upload_gate = upload_gate
        self._on_held = on_held
        # Told (Tk thread) as soon as clip.watermarked is rendered, before the
        # upload: the customer screen plays it.
        self._on_rendered = on_rendered
        self._jobs: queue.Queue[Callable[[], Any] | None] = queue.Queue()
        # Not a daemon thread: the process waits for queued jobs to finish before
        # exiting.
        self._thread = threading.Thread(target=self._run, name="postprocess")
        self._thread.start()

    def submit(self, clip: Clip) -> None:
        self._jobs.put(functools.partial(self._process, clip))

    def submit_upload(self, clip: Clip) -> None:
        """Upload an already rendered clip (one held until its customer consented)."""
        self._jobs.put(functools.partial(self._upload_only, clip))

    def submit_job(self, job: Callable[[], Any]) -> None:
        """Run `job` on the worker, after the jobs already queued."""
        self._jobs.put(job)

    def stop(self) -> None:
        """Queue a stop after the jobs already submitted.

        Returns without waiting for them.
        """
        logger.info("Finishing %d queued job(s) before exiting", self._jobs.qsize())
        self._jobs.put(None)

    def _run(self) -> None:
        while (job := self._jobs.get()) is not None:
            try:
                job()
            except Exception:  # pylint: disable=broad-except
                logger.exception("Background job failed")

    @staticmethod
    def _try_two_camera(clip: Clip, settings: Any) -> bool:
        """The protected two-camera step. Returns True when the two-camera video was
        written to clip.watermarked. Any failure, including a take that cannot be
        combined, returns False, and the FPV clip is then rendered alone as before."""
        if clip.take_manifest is None:
            return False
        try:
            two_camera.render_two_camera(
                clip.take_manifest,
                clip.watermarked,
                settings,
                watermarks=clip.watermarks,
                fpv_clip=clip.original,
            )
        except two_camera.TwoCameraUnavailable as e:
            logger.info("No two-camera video for %s: %s", clip.original.name, e.reason)
        except Exception:  # pylint: disable=broad-except
            logger.exception("Two-camera video failed for %s", clip.original.name)
        else:
            return True
        return False

    def _process(self, clip: Clip) -> None:
        try:
            settings = shotcut_watermark.settings_for_recording(
                clip.fadein_image,
                clip.fadeout_image,
                clip.motion,
                clip.motion_offset_s,
                slow_motion_percent=clip.slow_motion_percent,
                exposure=clip.exposure,
            )
            if not self._try_two_camera(clip, settings):
                shotcut_watermark.add_watermark(
                    clip.original, clip.watermarked, clip.watermarks, settings
                )
            if self._on_rendered is not None:
                self._events.put(functools.partial(self._on_rendered, clip))
            shared = Shared(video=clip.watermarked)
            if self.upload and not self._upload_allowed(clip):
                logger.info("Holding %s until its customer consents", clip.key)
                if self._on_held is not None:
                    self._events.put(functools.partial(self._on_held, clip))
                return
            if self.upload:
                # The URL and QR code were made from clip.key when the download finished
                # (see
                # LivestreamApp._on_recording_stopped), so they are not recomputed here.
                upload_video(clip.watermarked, clip.key)
                shared = Shared(
                    video=clip.watermarked, url=public_url(clip.key), qr=clip.qr_file
                )
        except Exception as e:  # pylint: disable=broad-except
            logger.exception("Post-processing %s failed", clip.original)
            self._events.put(functools.partial(self._on_error, clip, e))
        else:
            self._events.put(functools.partial(self._on_done, shared))

    def _upload_allowed(self, clip: Clip) -> bool:
        if self._upload_gate is None:
            return True
        try:
            return self._upload_gate(clip)
        except Exception:  # pylint: disable=broad-except
            logger.exception("Consent check failed for %s; not uploading", clip.key)
            return False

    def _upload_only(self, clip: Clip) -> None:
        try:
            if not self._upload_allowed(clip):
                logger.info("Not uploading %s: no consent", clip.key)
                return
            upload_video(clip.watermarked, clip.key)
            shared = Shared(
                video=clip.watermarked, url=public_url(clip.key), qr=clip.qr_file
            )
        except Exception as e:  # pylint: disable=broad-except
            logger.exception("Uploading %s failed", clip.watermarked)
            self._events.put(functools.partial(self._on_error, clip, e))
        else:
            self._events.put(functools.partial(self._on_done, shared))


class PreviewReader:
    """Reads the GoPro UDP preview stream in a background thread.

    Only the most recent frame is kept so the display never lags behind. The capture is
    reopened if the stream drops (e.g. while it is restarted after a resolution change).
    """

    def __init__(self, port: int) -> None:
        self._url = f"udp://127.0.0.1:{port}?overrun_nonfatal=1&fifo_size=50000000"
        self._frame: Any = None
        self.hub: Any = None  # pose_observer.FrameHub: other readers of the frames
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread = threading.Thread(
            target=self._run, name="preview-reader", daemon=True
        )

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def latest_frame(self) -> Any:
        with self._lock:
            frame, self._frame = self._frame, None
        return frame

    def _run(self) -> None:
        while not self._stop.is_set():
            cap = cv2.VideoCapture(self._url, cv2.CAP_FFMPEG)
            while not self._stop.is_set():
                ok, frame = cap.read()
                if not ok:
                    break
                with self._lock:
                    self._frame = frame
                if self.hub is not None:
                    self.hub.publish(frame)
            cap.release()
            if not self._stop.is_set():
                logger.debug("Preview stream read failed; reopening")
                time.sleep(0.5)


PAUSED_TEXT = "REC - preview paused while recording"
PAUSED_COLOR = (60, 60, 230)


def preview_arrangement(width: int, height: int, aspect: float = 16 / 9) -> str:
    """ "row" (side by side) or "column" (stacked) for two previews, whichever
    shows the bigger frames in a `width` x `height` area."""
    row = min(width / 2, height * aspect)  # each frame's width, side by side
    column = min(width, height / 2 * aspect)  # each frame's width, stacked
    return "row" if row >= column else "column"


class PreviewPane:
    """One camera's preview: a label showing its frames or a message.

    The PreviewReader runs only while the pane is started; stopping it ends the
    reader thread, and starting again makes a new one. While `paused` (the
    camera is recording and its preview is off), frames are drained, not shown.
    """

    def __init__(self, parent: tk.Misc, port: int, caption: str = "") -> None:
        self.port = port
        self.caption = caption
        self.show_caption = False
        self.frame = ttk.Frame(parent)
        self.label = ttk.Label(self.frame, anchor="center")
        self.label.place(x=0, y=0, relwidth=1, relheight=1)
        self.reader: PreviewReader | None = None
        self.hub: Any = None  # passed on to every reader
        self.last_frame: Any = None
        self.paused = False
        self._photo: ImageTk.PhotoImage | None = None
        # The message on show (text, color), redrawn when the pane is resized.
        self._message: tuple[str, tuple[int, int, int]] | None = None
        self.frame.bind("<Configure>", self._on_resize)

    @property
    def running(self) -> bool:
        return self.reader is not None

    def start(self) -> None:
        if self.reader is None:
            self.reader = PreviewReader(self.port)
            self.reader.hub = self.hub
            self.reader.start()

    def stop(self) -> None:
        if self.reader is not None:
            self.reader.stop()
            self.reader = None

    def poll(self) -> None:
        """Show the newest frame, unless paused (frames buffered from before a
        pause are dropped)."""
        if self.reader is None:
            return
        frame = self.reader.latest_frame()
        if frame is not None and not self.paused:
            self._message = None
            self.last_frame = frame
            self._show(self.fit(frame))

    def set_paused(self, paused: bool) -> None:
        if paused and not self.paused:
            self.paused = True
            self.show_message(PAUSED_TEXT, PAUSED_COLOR)
        elif not paused:
            self.paused = False

    def fit(self, frame: Any) -> Any:
        """Scale a frame to fill the pane, keeping its aspect ratio."""
        height, width = frame.shape[:2]
        avail_w, avail_h = self._size()
        scale = min(avail_w / width, avail_h / height)
        size = (max(1, int(width * scale)), max(1, int(height * scale)))
        return cv2.resize(frame, size)

    def show_message(
        self, text: str, color: tuple[int, int, int] = (220, 220, 220)
    ) -> None:
        """Show text over the dimmed last frame, or a black frame if none yet."""
        self._message = (text, color)
        self._render_message()

    def _size(self) -> tuple[int, int]:
        width, height = self.frame.winfo_width(), self.frame.winfo_height()
        if width <= 1 or height <= 1:  # not laid out yet
            return DISPLAY_WIDTH, DISPLAY_WIDTH * 9 // 16
        return width, height

    def _render_message(self) -> None:
        assert self._message is not None
        text, color = self._message
        if self.last_frame is None:
            width, height = self._size()
            width = max(1, min(width, int(height * 16 / 9)))
            frame = np.zeros((width * 9 // 16, width, 3), np.uint8)
        else:
            frame = (self.fit(self.last_frame) * 0.35).astype(np.uint8)
        font, font_scale, thickness = cv2.FONT_HERSHEY_SIMPLEX, 1.0, 2
        (text_w, text_h), _ = cv2.getTextSize(text, font, font_scale, thickness)
        if text_w > frame.shape[1] - 16:  # shrink to fit a narrow pane
            font_scale *= max(frame.shape[1] - 16, 1) / text_w
            (text_w, text_h), _ = cv2.getTextSize(text, font, font_scale, thickness)
        origin = ((frame.shape[1] - text_w) // 2, (frame.shape[0] + text_h) // 2)
        cv2.putText(
            frame, text, origin, font, font_scale, color, thickness, cv2.LINE_AA
        )
        self._show(frame)

    def _on_resize(self, _event: Any = None) -> None:
        if self._message is not None:
            self._render_message()
        elif self.last_frame is not None:
            self._show(self.fit(self.last_frame))

    def _show(self, frame: Any) -> None:
        if self.show_caption and self.caption:
            frame = frame.copy()
            cv2.putText(
                frame, self.caption, (10, 28), cv2.FONT_HERSHEY_SIMPLEX, 0.8,
                (255, 255, 255), 2, cv2.LINE_AA,
            )  # fmt: skip
        image = Image.fromarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
        self._photo = ImageTk.PhotoImage(image)  # keep a reference for Tk
        self.label.config(image=self._photo, text="")


@dataclass(frozen=True)
class StoppedRecording:
    """What GoProController.stop_recording found: the new camera files (long
    recordings are split into chapters) and when the stop took effect."""

    files: list[str]
    stop: take.ShutterTimes | None = None


class GoProController:
    """Runs the FPV camera (the one on the robot) on a dedicated asyncio loop thread.

    The optional TPV camera never runs here: it has its own worker thread and
    loop (sw/camera/tpv_worker.py), so nothing it does can block this loop.
    """

    def __init__(
        self,
        output_dir: Path,
        port: int,
        serial: str | None,
        model: CameraModel | None = None,
        exclude_serial: str | None = None,
        beeps: str | None = None,
        anti_flicker: str | None = None,
    ) -> None:
        self.output_dir = output_dir
        self.port = port
        self.fpv = GoProCamera(
            CameraSpec(
                role=take.FPV,
                model=model or model_by_name(DEFAULT_FPV_MODEL),
                label="FPV camera",
                serial=serial,
                port=port,
                beeps=beeps,
                anti_flicker=anti_flicker,
            )
        )
        # The TPV camera's serial: with no FPV serial, the FPV camera is the one
        # mDNS finds that is not the TPV camera.
        self._exclude_serial = exclude_serial
        self._clip_dir = output_dir  # Folder for the clips of the current recording
        self._watermarks = shotcut_watermark.watermarks_for(
            None
        )  # Watermarks of the current recording
        self._fadein_image: Path | None = None
        self._fadeout_image: Path | None = None
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(
            target=self._loop.run_forever, name="gopro-loop", daemon=True
        )
        self._thread.start()

    @property
    def catalog(self) -> ModeCatalog:
        """The FPV camera's modes: the window's mode rows show only these."""
        return self.fpv.catalog

    @property
    def fpv_model(self) -> CameraModel:
        return self.fpv.spec.model

    def submit(self, coro: Coroutine[Any, Any, Any]) -> concurrent.futures.Future:
        """Schedule a coroutine on the camera loop from any thread."""
        return asyncio.run_coroutine_threadsafe(coro, self._loop)

    async def connect(self, mode: VideoMode) -> str:
        """Connect over USB, configure video mode and start the preview stream.

        Returns:     The camera serial number.
        """
        serial = None
        if self.fpv.spec.serial is None and self._exclude_serial:
            serial = pick_serial(await discover_serials(), self._exclude_serial)
        return await self.fpv.connect(mode, serial)

    async def set_mode(self, mode: VideoMode) -> None:
        """Change the recording mode, restarting the preview around it."""
        await self.fpv.set_mode(mode)

    async def start_recording(
        self,
        clip_dir: Path,
        image: str | None,
        fadein_image: Path | None,
        fadeout_image: Path | None,
    ) -> tuple[float, float]:
        """Pause the preview and start recording (see module notes).

        Returns time.monotonic() just before the shutter command was sent and
        just after the camera answered it.

        The clips of this recording are downloaded to `clip_dir`, which is created if
        missing, and edited with Shotcut's engine: watermarked with `image` (a file name
        in the current directory) in addition to the always-used watermark, and faded
        in/out via `fadein_image`/`fadeout_image` (None for no fade on that side).
        """
        clip_dir.mkdir(parents=True, exist_ok=True)
        self._clip_dir = clip_dir
        self._watermarks = shotcut_watermark.watermarks_for(image)
        self._fadein_image = fadein_image
        self._fadeout_image = fadeout_image
        times = await self.fpv.start_shutter()
        return times.sent, times.ok

    async def stop_recording(self) -> StoppedRecording:
        """Stop recording, resume the preview and return the new media files on the
        camera, with the stop timing."""
        times, new_files = await self.fpv.stop_shutter()
        return StoppedRecording(new_files, times)

    async def download(
        self,
        camera_files: list[str],
        progress: Callable[[str], None],
        motion: str | None = None,
        motion_offset_s: float = 0.0,
        stamp: str | None = None,
        take_manifest: Path | None = None,
    ) -> list[Clip]:
        """Download each camera file and return the clips to post-process.

        Files are named `<stamp>_fpv_<camera file>_original.mp4`; the watermarked
        copy is `..._watermarked.mp4`, written later by the PostProcessor. `stamp`
        is the take's (default: now).
        """
        self._clip_dir.mkdir(parents=True, exist_ok=True)
        stamp = stamp or datetime.now().strftime("%Y%m%d_%H%M%S")
        clips: list[Clip] = []
        for i, camera_file in enumerate(camera_files, start=1):
            label = f"({i}/{len(camera_files)})"
            base = take.clip_base(stamp, take.FPV, camera_file)
            original = self._clip_dir / f"{base}_original.mp4"
            watermarked = self._clip_dir / f"{base}_watermarked.mp4"
            qr_file = self._clip_dir / f"{base}_qr.png"

            progress(f"Downloading {camera_file} {label}…")
            await self.fpv.download(camera_file, original)
            key = watermarked.relative_to(self.output_dir).as_posix()
            clips.append(
                Clip(
                    original=original,
                    watermarked=watermarked,
                    qr_file=qr_file,
                    key=key,
                    watermarks=self._watermarks,
                    fadein_image=self._fadein_image,
                    fadeout_image=self._fadeout_image,
                    motion=motion,
                    motion_offset_s=motion_offset_s,
                    take_manifest=take_manifest,
                )
            )
        return clips

    async def shutdown(self) -> None:
        """Stop any recording, the preview stream and the loop."""
        await self.fpv.close()
        self._loop.call_soon(self._loop.stop)


def _timing_print(message: str) -> None:
    """Recording/motion timing line, printed to the terminal for calibration."""
    print(f"[timing] {message}", flush=True)
    logger.debug("timing: %s", message)


def folder_error(name: str) -> str | None:
    """Return why `name` cannot be used as a recording folder, or None if it can."""
    if not name:
        return "enter a folder name."
    if name in (".", "..") or Path(name).name != name or "\\" in name:
        return "the folder name must be a single name, without / or \\."
    return None


def image_error(name: str) -> str | None:
    """Return why `name` cannot be used as the watermark image name, or None if the
    format is fine.

    An empty name is fine: it means no extra watermark image.
    """
    if not name:
        return None
    if Path(name).name != name or "\\" in name:
        return "the image name must be a single file name, without / or \\."
    return None


def image_missing(name: str) -> bool:
    """True if the watermark image `name` is set but is not a file in the current
    directory."""
    return bool(name) and not (Path.cwd() / name).is_file()


def _stored(
    data: dict, key: str, default: str, error: Callable[[str], str | None]
) -> str:
    value = data.get(key)
    if isinstance(value, str) and error(value.strip()) is None:
        return value.strip()
    if value is not None:
        logger.warning("Ignoring invalid %r in the config file; using %r", key, default)
    return default


def load_config(config_file: Path) -> tuple[str, str, str, str]:
    """Return (folder, image, fadein_image, fadeout_image) stored in the config file.

    A missing file, or a value that is missing or unusable, falls back to its default.
    fadein_image/fadeout_image name the stills used for the Shotcut edit pipeline's
    opening and closing fades; like `image`, "" means none and there is no UI box for
    them yet, so they are only ever set by editing the config file directly.
    """
    try:
        data = json.loads(config_file.read_text(encoding="utf-8"))
    except FileNotFoundError:
        data = {}
    except (OSError, ValueError):
        logger.warning("Ignoring unreadable config file %s", config_file, exc_info=True)
        data = {}
    if not isinstance(data, dict):
        data = {}
    return (
        _stored(data, "folder", DEFAULT_FOLDER, folder_error),
        _stored(data, "image", DEFAULT_IMAGE, image_error),
        _stored(data, "fadein_image", DEFAULT_IMAGE, image_error),
        _stored(data, "fadeout_image", DEFAULT_IMAGE, image_error),
    )


def _config_bool(data: dict, key: str, default: bool = True) -> bool:
    value = data.get(key)
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in {"1", "true", "yes", "on"}:
            return True
        if normalized in {"0", "false", "no", "off"}:
            return False
    if value is not None:
        logger.warning("Ignoring invalid %r in the config file; using %r", key, default)
    return default


def load_effects(config_file: Path) -> tuple[bool, bool]:
    """Return (flash_enabled, fades_enabled) from the shared config."""
    data = _read_config(config_file)
    return _config_bool(data, "flash_enabled"), _config_bool(data, "fades_enabled")


SLOW_MOTION_DEFAULT_PERCENT = 70.0
EXPOSURE_RANGE_STOPS = (-3.0, 3.0)  # what EditSettings accepts


def _config_number(data: dict, key: str, default: float, lo: float, hi: float) -> float:
    value = data.get(key, default)
    try:
        number = float(value)
    except (TypeError, ValueError):
        logger.warning("Ignoring invalid %r in the config file; using %r", key, default)
        return default
    if not lo <= number <= hi:
        logger.warning("%r %r is outside %g..%g; clamping", key, number, lo, hi)
    return min(max(number, lo), hi)


def load_edit_values(config_file: Path) -> tuple[float, float]:
    """Return (slow_motion_percent, exposure) for the edit sliders."""
    data = _read_config(config_file)
    return (
        _config_number(
            data, "slow_motion_percent", SLOW_MOTION_DEFAULT_PERCENT, 0.0, 100.0
        ),
        _config_number(data, "exposure", 0.0, *EXPOSURE_RANGE_STOPS),
    )


def save_config_values(config_file: Path, values: dict[str, Any]) -> None:
    """Merge `values` into the config file, keeping every other key."""
    config = _read_config(config_file)
    config.update(values)
    try:
        config_file.write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")
    except OSError:
        logger.exception("Could not save the config file %s", config_file)


def save_config(
    config_file: Path,
    folder: str,
    image: str,
    fadein_image: str,
    fadeout_image: str,
    flash_enabled: bool = True,
    fades_enabled: bool = True,
) -> None:
    """Store the recording folder, watermark image and fade stills in the config
    file."""
    try:
        # Merge into the existing file so keys this app does not edit (such as the
        # slowdown and
        # clip settings read by sw/shotcut_watermark.py) are kept.
        try:
            config = json.loads(config_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            config = {}
        if not isinstance(config, dict):
            config = {}
        config.update(
            {
                "folder": folder,
                "image": image,
                "fadein_image": fadein_image,
                "fadeout_image": fadeout_image,
                "flash_enabled": flash_enabled,
                "fades_enabled": fades_enabled,
            }
        )
        config_file.write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")
    except OSError:
        logger.exception("Could not save the config file %s", config_file)


def _read_config(config_file: Path) -> dict:
    try:
        data = json.loads(config_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def load_robot_config(config_file: Path) -> tuple[str, Any]:
    """Return (selected motion name or "", raw "robot" block or None)."""
    data = _read_config(config_file)
    motion = data.get("motion", "")
    if not isinstance(motion, str):
        logger.warning("Ignoring invalid 'motion' in the config file")
        motion = ""
    return motion, data.get("robot")


def save_motion(config_file: Path, motion: str) -> None:
    """Store the selected motion ("" for none), keeping every other key."""
    config = _read_config(config_file)
    config["motion"] = motion
    try:
        config_file.write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")
    except OSError:
        logger.exception("Could not save the config file %s", config_file)


def load_motions(motions_dir: Path) -> tuple[dict[str, MotionConfig], dict[str, str]]:
    """Published motions (folders with a motion.json), and the ones whose
    motion.json is unusable with the reason. Folders without one are skipped."""
    configs: dict[str, MotionConfig] = {}
    broken: dict[str, str] = {}
    if not motions_dir.is_dir():
        return configs, broken
    for folder in sorted(motions_dir.iterdir()):
        meta = folder / "motion.json"
        if not (folder.is_dir() and meta.exists()):
            continue
        try:
            config = load_motion_config(meta)
            if config.name != folder.name:
                raise SchemaError(meta, "name", "must equal the folder name")
            config.check_consistent()
        except (SchemaError, OSError, TypeError, KeyError) as e:
            broken[folder.name] = f"invalid motion.json: {e}"
            continue
        configs[config.name] = config
    return configs, broken


class _Flow(ttk.Frame):
    """Lays its children out left to right and wraps them onto a new row when the
    frame is too narrow.

    Each child keeps its natural size, so a narrow window wraps the controls
    instead of squeezing them into unreadable slivers.
    """

    def __init__(self, master: tk.Misc) -> None:
        super().__init__(master)
        self._items: list[tk.Widget] = []
        self.bind("<Configure>", lambda event: self._relayout(event.width))

    def add(self, widget: tk.Widget) -> None:
        self._items.append(widget)
        # A child that changes size (e.g. "Move to Start" -> "Stop robot") re-wraps.
        widget.bind(
            "<Configure>", lambda _e: self._relayout(self.winfo_width()), add="+"
        )
        self._relayout(self.winfo_width())

    def min_width(self) -> int:
        """The narrowest the frame can be: its widest child on a row of its own."""
        widest = max((w.winfo_reqwidth() for w in self._items), default=0)
        return widest + 2 * FLOW_PAD

    def height_for(self, width: int) -> int:
        return self._positions(width)[1]

    def _positions(self, width: int) -> tuple[list[tuple[tk.Widget, int, int]], int]:
        placed: list[tuple[tk.Widget, int, int]] = []
        x = y = row_height = 0
        for widget in self._items:
            w, h = widget.winfo_reqwidth(), widget.winfo_reqheight()
            if x > 0 and x + w > width:
                x, y, row_height = 0, y + row_height + FLOW_PAD, 0
            placed.append((widget, x, y))
            x += w + FLOW_PAD
            row_height = max(row_height, h)
        return placed, y + row_height

    def _relayout(self, width: int) -> None:
        if width <= 1:  # not mapped yet; the first real Configure lays it out
            return
        placed, height = self._positions(width)
        for widget, x, y in placed:
            widget.place(x=x, y=y)
        self.configure(height=height)


def _wrap_label(label: ttk.Label, container: tk.Misc) -> None:
    """Re-wrap a long status line whenever its container changes width."""
    container.bind(
        "<Configure>",
        lambda e: label.configure(wraplength=max(120, e.width - 2 * WINDOW_GUTTER)),
        add="+",
    )


class LivestreamApp:
    """Tkinter window with the live preview, resolution selector, folder box and record
    button."""

    def __init__(
        self,
        root: tk.Tk,
        controller: GoProController,
        upload: bool,
        folder: str,
        image: str,
        fadein_image: str,
        fadeout_image: str,
        config_file: Path,
        *,
        flash_enabled: bool = True,
        fades_enabled: bool = True,
        slow_motion_percent: float = SLOW_MOTION_DEFAULT_PERCENT,
        exposure: float = 0.0,
        motion_runner: MotionRunner | None = None,
        motions: dict[str, MotionConfig] | None = None,
        broken_motions: dict[str, str] | None = None,
        motion: str = "",
        robot_settings: RobotSettings | None = None,
        tpv: TpvConfig | None = None,
        preroll_keep_s: float = take.DEFAULT_PREROLL_KEEP_S,
        kiosk: KioskConfig | None = None,
    ) -> None:
        self.root = root
        self.controller = controller
        self.config_file = config_file
        # No UI box for these yet; preserved as-is whenever folder/image are saved.
        self.fadein_image = fadein_image
        self.fadeout_image = fadeout_image
        self.flash_enabled = flash_enabled
        self.fades_enabled = fades_enabled
        self._events: queue.Queue[Callable[[], None]] = queue.Queue()
        kiosk_on = kiosk is not None and kiosk.enabled
        self.postprocessor = PostProcessor(
            upload,
            self._events,
            self._on_processed,
            self._on_process_error,
            upload_gate=(
                (lambda c: kiosk_consent.upload_allowed(c.watermarked, False))
                if kiosk_on
                else None
            ),
            on_held=self._on_upload_held,
            on_rendered=self._on_clip_rendered,
        )
        # Rendered clips waiting for their customer's consent, by take stamp.
        self._held: dict[str, list[Clip]] = {}
        # Clips whose QR code is shown once their upload finishes, by watermarked
        # path, with the take stamp (None: show it in the QR window instead of on
        # the customer screen). The link is never shown before the video is in
        # the bucket: a phone that opens it early gets the bucket's 404 page,
        # saves it as "<name>.mp4.html", and the 404 stays in Cloudflare's cache.
        self._qr_after_upload: dict[Path, tuple[str | None, Shared, str]] = {}
        # Clips the customer screen plays once rendered (preview on), by
        # watermarked path, with the take stamp.
        self._preview_for: dict[Path, str] = {}
        # Check the bucket on startup only when uploads are enabled. In no-upload
        # mode, avoid requiring any R2 credentials at all.
        if upload:
            self.postprocessor.submit_job(
                functools.partial(sync_uploads, controller.output_dir, folder, upload)
            )
        self._recording = False
        self._busy = True  # Connecting
        self._record_started = 0.0
        # time.monotonic() around the shutter command of the current recording
        self._shutter_times: tuple[float, float] | None = None
        # Measured start of the motion in the clip (s); None = not measured.
        self._motion_offset_s: float | None = None
        # (slow_motion_percent, exposure) when the current recording started
        self._edit_snapshot: tuple[float, float] | None = None
        # The open take and its manifest (single writer, Tk thread only).
        self._takes = take.TakeRecorder()
        self._fpv_serial: str | None = None
        self.preroll_keep_s = preroll_keep_s
        self._init_tpv(tpv)
        self._qr_window: tk.Toplevel | None = None
        self._init_robot(motion_runner, motions, broken_motions, motion, robot_settings)

        root.title("GoPro Livestream")
        root.protocol("WM_DELETE_WINDOW", self._on_close)

        # The window is a grid: the preview row takes all spare height and shrinks
        # first, so the controls below always keep the room they need.
        root.columnconfigure(0, weight=1)
        root.rowconfigure(0, weight=1)
        self._video_host = ttk.Frame(
            root, width=DISPLAY_WIDTH, height=DISPLAY_WIDTH * 9 // 16
        )
        self._video_host.grid(row=0, column=0, sticky="nsew", padx=8, pady=8)
        self.fpv_pane = PreviewPane(self._video_host, controller.port, "FPV")
        self.fpv_pane.hub = self._aim_hub
        self.tpv_pane: PreviewPane | None = None
        self.tpv_preview_var: tk.BooleanVar | None = None
        if self.tpv is not None:
            self.tpv_pane = PreviewPane(
                self._video_host, self.tpv.config.spec.port, "TPV"
            )
            self.tpv_preview_var = tk.BooleanVar(value=self.tpv.preview_wanted)
        # Whether to make the two-camera video (the FPV clip alone otherwise).
        self.two_camera_var = tk.BooleanVar(
            value=two_camera.two_camera_settings(
                _read_config(self.config_file).get("two_camera")
            ).enabled
        )
        self._video_host.bind("<Configure>", lambda _e: self._layout_previews())
        self._layout_previews()
        self.fpv_pane.show_message("Connecting to GoPro...")

        self.picker = ModePicker(
            controller.catalog,
            load_mode(config_file, controller.catalog),
        )
        row = 1
        modes_frame = ttk.Frame(root)
        modes_frame.grid(row=row, column=0, sticky="ew", padx=8, pady=(0, 4))
        self._build_mode_rows(modes_frame)
        row += 1

        if self.motion_runner is not None:
            motion_frame = ttk.Frame(root)
            motion_frame.grid(row=row, column=0, sticky="ew", padx=8, pady=(0, 4))
            self._build_motion_row(motion_frame)
            row += 1

        controls = ttk.Frame(root)
        controls.grid(row=row, column=0, sticky="ew", padx=8, pady=(0, 8))
        controls_flow = _Flow(controls)
        controls_flow.pack(fill="x")
        row += 1

        # Wrapping rows: label + box pairs, then the buttons.
        self.image = tk.StringVar(value=image)
        image_box = ttk.Frame(controls_flow)
        ttk.Label(image_box, text="Image:").pack(side="left", padx=(0, 4))
        self.image_entry = ttk.Entry(image_box, textvariable=self.image, width=14)
        self.image_entry.pack(side="left")
        self.image_entry.bind("<Return>", self._on_config_commit)
        self.image_entry.bind("<FocusOut>", self._on_config_commit)
        controls_flow.add(image_box)

        self.folder = tk.StringVar(value=folder)
        folder_box = ttk.Frame(controls_flow)
        ttk.Label(folder_box, text="Folder:").pack(side="left", padx=(0, 4))
        self.folder_entry = ttk.Entry(folder_box, textvariable=self.folder, width=16)
        self.folder_entry.pack(side="left")
        self.folder_entry.bind("<Return>", self._on_config_commit)
        self.folder_entry.bind("<FocusOut>", self._on_config_commit)
        controls_flow.add(folder_box)

        if self.motion_runner is not None:
            self.robot_button = tk.Button(
                controls_flow,
                text="Move to Start",
                width=14,
                command=self._on_robot_button,
            )
            controls_flow.add(self.robot_button)
            # Plays the motion with no recording, upload or customer screen.
            self.test_button = tk.Button(
                controls_flow,
                text="Test motion",
                width=12,
                command=self._on_test_button,
            )
            controls_flow.add(self.test_button)
            if self._observe is not None:
                self.aim_button = tk.Button(
                    controls_flow,
                    text="Aim at people",
                    width=14,
                    command=self._on_aim_button,
                )
                controls_flow.add(self.aim_button)
        self.preroll_button: tk.Button | None = None
        if self.tpv is not None:
            self.preroll_button = tk.Button(
                controls_flow,
                text="Pre-roll start",
                width=14,
                command=self._on_preroll_button,
            )
            controls_flow.add(self.preroll_button)
        self.record_button = tk.Button(
            controls_flow, text="Start recording", width=16, command=self._on_record
        )
        controls_flow.add(self.record_button)

        self.tpv_status = tk.StringVar(master=root)
        self.tpv_button: tk.Button | None = None
        if self.tpv is not None:
            tpv_frame = ttk.Frame(root)
            tpv_frame.grid(row=row, column=0, sticky="ew", padx=8, pady=(0, 4))
            row += 1
            self._build_tpv_row(tpv_frame)

        effects = ttk.Frame(root)
        effects.grid(row=row, column=0, sticky="ew", padx=8, pady=(0, 4))
        effects_flow = _Flow(effects)
        effects_flow.pack(fill="x")
        row += 1
        self.flash_enabled_var = tk.BooleanVar(value=flash_enabled)
        self.fades_enabled_var = tk.BooleanVar(value=fades_enabled)
        self._flash_checkbutton = ttk.Checkbutton(
            effects_flow,
            text="Enable camera flash effect",
            variable=self.flash_enabled_var,
            command=self._on_config_commit,
        )
        effects_flow.add(self._flash_checkbutton)
        self._fades_checkbutton = ttk.Checkbutton(
            effects_flow,
            text="Enable image fade effects",
            variable=self.fades_enabled_var,
            command=self._on_config_commit,
        )
        effects_flow.add(self._fades_checkbutton)
        self._saved_config = (folder, image, flash_enabled, fades_enabled)

        self.slow_motion_var = tk.DoubleVar(value=slow_motion_percent)
        self._slow_motion_scale = self._edit_slider(
            effects_flow, "Slow motion (% of each move)", self.slow_motion_var,
            0, 100, 5, "slow_motion_percent",
        )  # fmt: skip
        self.exposure_var = tk.DoubleVar(value=exposure)
        self._exposure_scale = self._edit_slider(
            effects_flow, "Brightness (stops)", self.exposure_var,
            *EXPOSURE_RANGE_STOPS, 0.1, "exposure",
        )  # fmt: skip

        self.kiosk: KioskController | None = None
        self.kiosk_window: KioskWindow | None = None
        self.kiosk_status = tk.StringVar(master=root)
        self.kiosk_error = tk.StringVar(master=root)
        if kiosk_on:
            assert kiosk is not None
            kiosk_frame = ttk.Frame(root)
            kiosk_frame.grid(row=row, column=0, sticky="ew", padx=8, pady=(0, 4))
            row += 1
            self._init_kiosk(kiosk, kiosk_frame)

        self.status = tk.StringVar()
        status_label = ttk.Label(root, textvariable=self.status, anchor="w")
        status_label.grid(row=row, column=0, sticky="ew", padx=8, pady=(0, 8))
        _wrap_label(status_label, root)

        self._update_controls()
        self._run(
            controller.connect(self.picker.mode),
            "Connecting to GoPro over USB…",
            self._on_connected,
        )
        if self.motion_runner is not None:
            self._start_robot_check()
        if self.tpv is not None:
            self.tpv.start()
        self._set_minimum_size()
        root.after(15, self._poll)

    def _set_minimum_size(self) -> None:
        """Stop the window shrinking below what the controls need. The preview can
        shrink to VIDEO_MIN_HEIGHT; everything else stays fully visible.

        The minimum height is worked out for the window's current width, and again
        whenever the width changes: a wide window wraps fewer control rows, so it
        may be much shorter than a narrow one. A single minimum for the narrowest
        width would be taller than a small screen, and the window manager then
        stops fitting the window to that screen."""
        self.root.update_idletasks()
        self._flows = [w for w in self._all_children(self.root) if isinstance(w, _Flow)]
        self._min_width = max(
            MIN_WINDOW_WIDTH,
            max((f.min_width() for f in self._flows), default=0) + 2 * WINDOW_GUTTER,
        )
        self.root.bind("<Configure>", self._on_root_configure, add="+")
        self._update_minimum_size(self.root.winfo_reqwidth())

    def _on_root_configure(self, event: tk.Event) -> None:
        # Bound on the toplevel, so every child's Configure comes here too.
        if event.widget is self.root:
            self._update_minimum_size(event.width)

    def _update_minimum_size(self, width: int) -> None:
        width = max(width, self._min_width)
        flow_width = width - 2 * WINDOW_GUTTER
        # Everything but the preview and the flows keeps its requested height.
        flows_now = sum(f.winfo_reqheight() for f in self._flows)
        other = self.root.winfo_reqheight() - self._video_host.winfo_reqheight()
        min_h = (
            VIDEO_MIN_HEIGHT
            + other
            - flows_now
            + sum(f.height_for(flow_width) for f in self._flows)
        )
        if self.root.minsize() != (self._min_width, min_h):
            self.root.minsize(self._min_width, min_h)

    @classmethod
    def _all_children(cls, widget: tk.Misc) -> list[tk.Misc]:
        found: list[tk.Misc] = []
        for child in widget.winfo_children():
            found.append(child)
            found.extend(cls._all_children(child))
        return found

    # Camera operations ------------------------------------------------------

    def _run(
        self,
        coro: Coroutine[Any, Any, Any],
        status: str,
        on_done: Callable[[Any], None] | None = None,
        on_error: Callable[[Exception], None] | None = None,
    ) -> None:
        """Run a camera coroutine; callbacks are invoked on the Tk thread."""
        self._busy = True
        self.status.set(status)
        self._update_controls()

        def done(future: concurrent.futures.Future) -> None:
            def finish() -> None:
                self._busy = False
                try:
                    result = future.result()
                except Exception as e:  # pylint: disable=broad-except
                    logger.exception("GoPro operation failed")
                    self.status.set(f"Error: {e}")
                    if on_error:
                        on_error(e)
                else:
                    if on_done:
                        on_done(result)
                self._update_controls()

            self._events.put(finish)

        self.controller.submit(coro).add_done_callback(done)

    def _on_connected(self, serial: str) -> None:
        self._fpv_serial = serial
        # ffmpeg needs several seconds to probe the stream before the first frame.
        self.fpv_pane.show_message("Starting preview...")
        self.fpv_pane.start()
        self.status.set(
            f"Connected to GoPro {serial}. Ready to record at {self.picker.mode.label}."
        )

    def _build_mode_rows(self, parent: ttk.Frame) -> None:
        """Create one row per discrete cascade axis, then a zoom slider.

        Options that the committed mode rules out are disabled, not hidden.
        Zoom is continuous: the slider moves freely, and the camera is only
        changed when the user lets go of it.
        """
        # Each axis is a labelled group with its options side by side; the groups
        # wrap onto a second row on a narrow screen.
        flow = _Flow(parent)
        flow.pack(fill="x")
        self._mode_vars: dict[str, tk.StringVar] = {}
        self._mode_buttons: dict[str, list[ttk.Radiobutton]] = {}
        for axis in DISCRETE_AXES:
            group = ttk.LabelFrame(
                flow, text=MODE_AXIS_TITLES[axis], padding=(6, 0, 6, 4)
            )
            var = tk.StringVar(value=self.picker.selected_text(axis))
            self._mode_vars[axis] = var
            self._mode_buttons[axis] = []
            for opt in self.picker.options(axis):
                button = ttk.Radiobutton(
                    group,
                    text=opt.text,
                    value=opt.text,
                    variable=var,
                    command=functools.partial(self._on_mode_pick, axis),
                )
                button.pack(side="left", padx=2)
                self._mode_buttons[axis].append(button)
            flow.add(group)

        zoom_group = ttk.LabelFrame(
            flow, text=MODE_AXIS_TITLES["zoom"], padding=(6, 0, 6, 4)
        )
        self._zoom_var = tk.DoubleVar(value=self.picker.mode.zoom)
        self._zoom_scale = ttk.Scale(
            zoom_group,
            from_=0,
            to=ZOOM_MAX_PERCENT,
            variable=self._zoom_var,
            command=self._on_zoom_drag,
            length=200,
        )
        self._zoom_scale.pack(side="left", padx=2)
        self._zoom_scale.bind("<ButtonRelease-1>", self._on_zoom_release)
        self._zoom_scale.bind("<KeyRelease>", self._on_zoom_release)
        self._zoom_label = ttk.Label(
            zoom_group, text=f"{self.picker.mode.zoom}%", width=6
        )
        self._zoom_label.pack(side="left", padx=2)
        flow.add(zoom_group)
        self._update_mode_states()

    def _on_mode_pick(self, axis: str) -> None:
        try:
            target = self.picker.preview(axis, self._mode_vars[axis].get())
        except ValueError:
            self._refresh_mode_controls()
            return
        self._apply_pick(target)

    def _on_zoom_drag(self, _value: str = "") -> None:
        """While the slider moves, show the value only.
        The camera is not changed yet."""
        self._zoom_label.config(text=f"{round(self._zoom_var.get())}%")

    def _on_zoom_release(self, _event: Any = None) -> None:
        """The slider was let go: apply the zoom the user chose."""
        try:
            target = self.picker.preview_zoom(round(self._zoom_var.get()))
        except ValueError:
            self._refresh_mode_controls()
            return
        self._apply_pick(target)

    def _apply_pick(self, target: VideoMode) -> None:
        """Send a picked mode to the camera; commit it only if the camera accepts it."""
        if target == self.picker.mode:
            self._refresh_mode_controls()
            return

        def done(_: None) -> None:
            self.picker.commit(target)
            save_mode(self.config_file, target)
            self._refresh_mode_controls()
            self.status.set(f"Mode set to {target.label}.")

        def failed(_: Exception) -> None:
            self._refresh_mode_controls()

        self._run(
            self.controller.set_mode(target),
            f"Switching to {target.label}…",
            done,
            failed,
        )

    def _refresh_mode_controls(self) -> None:
        """Show the committed mode on every axis and enable
        only the options it allows."""
        for axis in DISCRETE_AXES:
            self._mode_vars[axis].set(self.picker.selected_text(axis))
        self._zoom_var.set(self.picker.mode.zoom)
        self._zoom_label.config(text=f"{self.picker.mode.zoom}%")
        self._update_mode_states()

    def _update_mode_states(self) -> None:
        locked = self._busy or self._recording
        for axis in DISCRETE_AXES:
            for opt, button in zip(self.picker.options(axis), self._mode_buttons[axis]):
                button.config(
                    state="normal" if opt.enabled and not locked else "disabled"
                )
        _, zoom_max = self.picker.zoom_range()
        self._zoom_scale.config(
            state="normal" if zoom_max > 0 and not locked else "disabled"
        )

    def _folder_name(self) -> str | None:
        """The folder typed in the box, or None (with the reason in the status line) if
        it is unusable."""
        name = self.folder.get().strip()
        error = folder_error(name)
        if error is not None:
            self.status.set(f"Folder: {error}")
            return None
        return name

    def _image_name(self) -> str | None:
        """The watermark image typed in the box, or None (with the reason in the status
        line) if its name is unusable."""
        name = self.image.get().strip()
        error = image_error(name)
        if error is not None:
            self.status.set(f"Image: {error}")
            return None
        return name

    def _edit_slider(
        self,
        parent: _Flow,
        title: str,
        var: tk.DoubleVar,
        lo: float,
        hi: float,
        step: float,
        key: str,
    ) -> tk.Scale:
        """A labelled slider for a watermarking setting, saved to `key` in the
        config file when it is let go. Used for the next recording."""
        group = ttk.LabelFrame(parent, text=title, padding=(6, 0, 6, 4))
        scale = tk.Scale(
            group,
            variable=var,
            from_=lo,
            to=hi,
            resolution=step,
            orient="horizontal",
            length=200,
            showvalue=True,
        )
        scale.pack(side="left")

        commit = functools.partial(self._commit_edit_value, key, var)
        scale.bind("<ButtonRelease-1>", commit)
        scale.bind("<KeyRelease>", commit)
        parent.add(group)
        return scale

    def _commit_edit_value(
        self, key: str, var: tk.DoubleVar, _event: Any = None
    ) -> None:
        save_config_values(self.config_file, {key: round(var.get(), 2)})

    def _edit_values(self) -> tuple[float, float]:
        return (
            round(self.slow_motion_var.get(), 2),
            round(self.exposure_var.get(), 2),
        )

    def _on_config_commit(self, _event: Any = None) -> None:
        """Remember changed folder and image names in the config file, so the next start
        uses them."""
        folder = self._folder_name()
        image = self._image_name()
        if folder is None or image is None:
            return
        flash_enabled = self.flash_enabled_var.get()
        fades_enabled = self.fades_enabled_var.get()
        if (folder, image, flash_enabled, fades_enabled) == self._saved_config:
            return
        save_config(
            self.config_file,
            folder,
            image,
            self.fadein_image,
            self.fadeout_image,
            flash_enabled,
            fades_enabled,
        )
        self._saved_config = (folder, image, flash_enabled, fades_enabled)
        if image_missing(image):
            self.status.set(
                f"Image {image!r} not found in {
                    Path.cwd()
                }. Only selkabot.png will be used."
            )
        else:
            self.status.set(
                f"Recordings will be saved in {self.controller.output_dir / folder}"
            )

    def _fade_image_path(self, name: str) -> Path | None:
        """Resolve a fadein_image/fadeout_image config value to a path, or None to skip
        that fade.

        A missing file is treated the same as an empty name (skip), logged rather than
        shown in the UI, since there is no textbox for these yet to show an error in.
        """
        if not name:
            return None
        if image_missing(name):
            logger.warning(
                "Fade image %r not found in %s; skipping that fade", name, Path.cwd()
            )
            return None
        return Path.cwd() / name

    def _on_record(self) -> None:
        if not self._recording:
            if (
                self._motion is not None
                and self._ui_state is not us.UiState.UNAVAILABLE
            ):
                self._robot_event(us.Ev.RECORD_PRESSED)
                return
            self._start_recording()
        elif self._ui_state in us.MOTION_STATES:
            self._robot_event(us.Ev.STOP_PRESSED)
        else:
            self._stop_recording()

    def _start_recording(
        self,
        on_started: Callable[[], None] | None = None,
        on_failed: Callable[[Exception], None] | None = None,
    ) -> bool:
        """Start the GoPro recording. False (status set) if the folder or
        image name is unusable, in which case nothing was started."""
        name = self._folder_name()
        if name is None:
            return False
        image = self._image_name()
        if image is None:
            return False
        self._on_config_commit()
        clip_dir = self.controller.output_dir / name
        if image_missing(image):
            # The image is not used, so the recording only gets the always-used
            # watermarks.
            status = f"Image {image!r} not found in {
                Path.cwd()
            }; only selkabot.png is used. Starting recording…"
            watermark_image = None
        else:
            status = "Starting recording…"
            watermark_image = image or None
        fadein_path = self._fade_image_path(self.fadein_image)
        fadeout_path = self._fade_image_path(self.fadeout_image)
        # The TPV camera starts now too, if it is ready; never awaited.
        self._tpv_event(TpvEv.FPV_START_REQUESTED)
        self._begin_take(clip_dir)
        self._kiosk_recording_started(clip_dir)

        def started(result: None) -> None:
            self._on_recording_started(result)
            self._tpv_event(TpvEv.FPV_STARTED)
            if on_started:
                on_started()

        def failed(error: Exception) -> None:
            if not self._preroll_running():
                self._takes.discard()  # nothing was recorded
                self._tpv_take = None
            # else: the pre-roll goes on; the operator may press Start again.
            self._tpv_event(TpvEv.FPV_START_FAILED)
            self._kiosk_event(ks.Ev.RECORDING_FAILED, str(error))
            if on_failed:
                on_failed(error)

        self._run(
            self.controller.start_recording(
                clip_dir, watermark_image, fadein_path, fadeout_path
            ),
            status,
            started,
            failed,
        )
        return True

    def _begin_take(self, clip_dir: Path) -> None:
        """Open the take that this recording belongs to: the pre-roll's, if a
        pre-roll is running, else a new one."""
        if self._preroll_running() and self._takes.take is not None:
            if self._takes.take is self._tpv_take:
                return  # Start joins the pre-roll take (same folder: locked)
        model = self.controller.fpv_model
        fpv = take.CameraTake(
            role=take.FPV,
            model=model.name,
            label="FPV camera",
            serial=self._fpv_serial,
            clock=self.controller.fpv.clock,
        )
        current = self._takes.begin(clip_dir, self.preroll_keep_s, {take.FPV: fpv})
        # A TPV camera can only join when idle, so the previous take's TPV part
        # (if any) is finished by then; otherwise keep that take for its results.
        if self.tpv is not None and self.tpv.tpv.in_take:
            spec = self.tpv.config.spec
            self._takes.join(
                current,
                take.CameraTake(
                    role=take.TPV,
                    model=spec.model.name,
                    label=spec.label,
                    serial=self.tpv.serial,
                    preroll=self.tpv.tpv.preroll,
                    clock=self.tpv.clock,
                ),
            )
            self._tpv_take = current

    def _stop_recording(self) -> None:
        """Stop the GoPro recording, at most once per recording."""
        if self._stop_recording_requested:
            return
        self._stop_recording_requested = True
        self._run(
            self.controller.stop_recording(),
            "Stopping recording…",
            self._on_recording_stopped,
            self._on_stop_recording_failed,
        )

    def _on_stop_recording_failed(self, _error: Exception) -> None:
        self._stop_recording_requested = False  # let the operator press Stop again
        if self._ui_state is us.UiState.STOPPING:
            self._robot_event(us.Ev.RECORDING_STOPPED)

    def _on_recording_started(self, result: Any) -> None:
        self._recording = True
        self._stop_recording_requested = False
        self._record_started = time.monotonic()
        self._motion_offset_s = None
        self._execution = None
        self._shutter_times = None
        self._edit_snapshot = self._edit_values()
        if isinstance(result, tuple) and len(result) == 2:
            self._shutter_times = result
            sent, ok = result
            if self._takes.take is not None:
                fpv = self._takes.take.fpv
                fpv.start = take.ShutterTimes(sent, ok)
                fpv.outcome = take.Outcome.RECORDED
            _timing_print(
                f"shutter sent {sent:.3f}, camera answered {ok:.3f} "
                f"(took {(ok - sent) * 1000:.0f} ms); times below are "
                "relative to the answer"
            )
        self.fpv_pane.set_paused(True)

    def _on_recording_stopped(self, stopped: StoppedRecording) -> None:
        self._recording = False
        self.fpv_pane.set_paused(False)
        self._tpv_event(TpvEv.FPV_STOPPED)
        if self._ui_state is us.UiState.STOPPING:
            self._robot_event(us.Ev.RECORDING_STOPPED)
        camera_files = stopped.files
        self._kiosk_event(ks.Ev.RECORDING_STOPPED)
        offset = self._motion_offset_s
        if offset is None:
            offset = self.robot_settings.pre_roll_s
            logger.info(
                "Motion start not measured; assuming the pre-roll %.3f s", offset
            )
        current = self._takes.take
        if current is not None:
            current.fpv.stop = stopped.stop
            current.fpv.files = [take.TakeFile(f) for f in camera_files]
            current.motion = self._motion
            current.motion_offset_s = offset
            current.execution = self._execution
            self._takes.save()
        if not camera_files:
            if current is not None:
                current.fpv.download_error = "no new file was found on the camera"
            self._takes.close()
            self._maybe_download_tpv()
            self._kiosk_no_video(current, "no new file on the camera")
            self.status.set(
                "Recording stopped, but no new file was found on the camera."
            )
            return

        def progress(message: str) -> None:
            self._events.put(lambda: self.status.set(message))

        percent, exposure = self._edit_snapshot or self._edit_values()

        def done(clips: list[Clip]) -> None:
            if current is not None and current is self._takes.take:
                for entry, clip in zip(current.fpv.files, clips):
                    entry.local_file = clip.original
                    entry.downloaded = True
                if clips and current.fpv.timecode is None:
                    current.fpv.timecode = _clip_start(clips[0].original)
                self._takes.close()
            self._maybe_download_tpv()
            link = ""
            clips = [
                dataclasses.replace(c, slow_motion_percent=percent, exposure=exposure)
                for c in clips
            ]
            preview = self.kiosk is not None and self.kiosk.config.preview
            for i, clip in enumerate(clips):
                if preview and i == 0 and current is not None:
                    self._preview_for[clip.watermarked] = current.stamp
                if self.postprocessor.upload:
                    # The link depends only on the bucket key, so the QR code is made
                    # now; it is shown once the upload finishes (after the
                    # customer's consent, when the customer screen is on).
                    url = public_url(clip.key)
                    make_qr(url, clip.qr_file)
                    shared = Shared(video=clip.watermarked, url=url, qr=clip.qr_file)
                    # Without the customer screen, every clip's QR gets a window.
                    stamp: str | None = None
                    if self.kiosk is not None and i == 0 and current is not None:
                        stamp = current.stamp
                    if self.kiosk is None or stamp is not None:
                        waiting = (stamp, shared, clip.key)
                        self._qr_after_upload[clip.watermarked] = waiting
                    link = f" Link (live after upload): {url}"
                self.postprocessor.submit(clip)
            if not self.postprocessor.upload and not (preview and clips):
                # With the preview, told once the video is rendered and shown.
                self._kiosk_no_video(current, NO_UPLOAD_REASON)
            if not clips:
                self._kiosk_no_video(current, "nothing was downloaded")
            self.status.set(f"Watermarking {len(clips)} clip(s) in background…{link}")

        def failed(error: Exception) -> None:
            if current is not None and current is self._takes.take:
                current.fpv.download_error = str(error)
                self._takes.close()
            self._maybe_download_tpv()
            self._kiosk_no_video(current, f"download failed: {error}")

        self._run(
            self.controller.download(
                camera_files,
                progress,
                self._motion,
                offset,
                stamp=current.stamp if current is not None else None,
                take_manifest=current.manifest_path if current is not None else None,
            ),
            "Transferring video from camera…",
            done,
            failed,
        )

    def _on_processed(self, shared: Shared) -> None:
        if shared.url is None:
            self.status.set(f"Saved: {shared.video.name}")
            logger.info("Video saved to %s", shared.video)
            return
        self.status.set(f"Uploaded: {shared.url}")
        logger.info(
            "Video %s available at %s (QR: %s)", shared.video, shared.url, shared.qr
        )
        waiting = self._qr_after_upload.pop(shared.video, None)
        if waiting is None:
            return
        stamp, qr, key = waiting
        if stamp is None:
            self._open_qr_window(qr)
        else:
            self._kiosk_event(
                ks.Ev.VIDEO_READY,
                {"stamp": stamp, "url": qr.url, "qr": qr.qr, "key": key},
            )

    def _on_process_error(self, clip: Clip, error: Exception) -> None:
        self.status.set(f"Error processing {clip.original.name}: {error}")
        waiting = self._qr_after_upload.pop(clip.watermarked, None)
        preview_stamp = self._preview_for.pop(clip.watermarked, None)
        stamp = waiting[0] if waiting is not None else None
        stamp = stamp or preview_stamp
        if stamp is not None:
            self._kiosk_event(
                ks.Ev.NO_VIDEO,
                {"stamp": stamp, "reason": f"processing failed: {error}"},
            )

    def _on_clip_rendered(self, clip: Clip) -> None:
        stamp = self._preview_for.pop(clip.watermarked, None)
        if stamp is None:
            return
        self._kiosk_event(
            ks.Ev.VIDEO_RENDERED, {"stamp": stamp, "path": clip.watermarked}
        )
        if not self.postprocessor.upload:
            self._kiosk_event(
                ks.Ev.NO_VIDEO, {"stamp": stamp, "reason": NO_UPLOAD_REASON}
            )

    # Customer screen ----------------------------------------------------------
    # Terms, questionnaire and QR after each recording (sw/kiosk). Its data is
    # journaled on its own; nothing here can stop the camera or robot flow.

    def _init_kiosk(self, config: KioskConfig, frame: ttk.Frame) -> None:
        journal = Journal(config.data_dir)
        self.kiosk = KioskController(
            journal,
            config,
            schedule=self.root.after,
            cancel=self.root.after_cancel,
            on_release_upload=self._release_upload,
            on_change=self._update_kiosk_row,
        )
        try:
            self.kiosk_window = KioskWindow(
                self.root,
                send=self.kiosk.event,
                touched=self.kiosk.touched,
            )
        except tk.TclError:
            logger.exception("The customer screen window could not be opened")
        else:
            self.kiosk.render = self.kiosk_window.render
            self.kiosk_window.render(self.kiosk.state)
        logger.info("Customer screen on; survey journal in %s", config.data_dir)

        # A wrapping row like the others, so it never makes the window wider or
        # taller than a small screen.
        flow = _Flow(frame)
        flow.pack(fill="x")
        flow.add(ttk.Label(flow, textvariable=self.kiosk_status))
        buttons: list[tuple[str, ks.Ev | None]] = [
            ("New customer", None),
            ("Reset screen", ks.Ev.RESET),
            ("Show QR again", ks.Ev.SHOW_QR),
        ]
        if config.preview:
            buttons += [("Play video", ks.Ev.PLAY), ("Stop video", ks.Ev.STOP_PLAYER)]
        for label, event in buttons:
            command = (
                self._on_new_customer
                if event is None
                else functools.partial(self._kiosk_event, event)
            )
            flow.add(ttk.Button(flow, text=label, command=command))
        flow.add(
            tk.Label(
                flow, textvariable=self.kiosk_error, fg="white", bg="#c62828",
                font=("TkDefaultFont", 11, "bold"),
            )
        )  # fmt: skip
        self._update_kiosk_row()

    def _update_kiosk_row(self) -> None:
        if self.kiosk is None:
            return
        self.kiosk_status.set(self.kiosk.status_text())
        self.kiosk_error.set("  ".join(self.kiosk.errors))

    def _kiosk_event(self, kind: ks.Ev, arg: Any = None) -> None:
        if self.kiosk is not None:
            self.kiosk.event(kind, arg)

    def _on_new_customer(self) -> None:
        self._kiosk_event(
            ks.Ev.NEW_CUSTOMER, f"s_{datetime.now():%Y%m%d_%H%M%S_%f}"[:-3]
        )

    def _kiosk_recording_started(self, clip_dir: Path) -> None:
        """Open the customer's session for the take that is starting. Its consent
        file is written as "pending" now, before the shutter, so the clip can
        never be uploaded unless the customer accepts the terms."""
        current = self._takes.take
        if self.kiosk is None or current is None:
            return
        self.kiosk.write_consent(clip_dir, current.stamp, kiosk_consent.PENDING)
        self.kiosk.event(
            ks.Ev.RECORDING_STARTED,
            {
                "id": f"s_{datetime.now():%Y%m%d_%H%M%S_%f}"[:-3],
                "stamp": current.stamp,
                "motion": self._motion,
                "clip_dir": clip_dir,
            },
        )

    def _kiosk_no_video(self, current: take.Take | None, reason: str) -> None:
        if current is not None:
            self._kiosk_event(
                ks.Ev.NO_VIDEO, {"stamp": current.stamp, "reason": reason}
            )

    def _on_upload_held(self, clip: Clip) -> None:
        """A rendered clip whose customer has not accepted the terms (yet)."""
        if kiosk_consent.upload_allowed(clip.watermarked, False):
            self.postprocessor.submit_upload(clip)  # accepted while it rendered
            return
        stamp = kiosk_consent.stamp_of(clip.watermarked.name) or ""
        self._held.setdefault(stamp, []).append(clip)
        self.status.set(f"Rendered {clip.watermarked.name}; not uploaded (no consent)")

    def _release_upload(self, stamp: str) -> None:
        for clip in self._held.pop(stamp, []):
            self.postprocessor.submit_upload(clip)

    # TPV camera ---------------------------------------------------------------
    # The optional tripod camera runs on its own worker thread
    # (sw/camera/tpv_worker.py), driven by sw/camera/tpv_state.py through a
    # TpvCoordinator. Nothing here waits for it: its results arrive through
    # self._events, and the FPV flow above never depends on them.

    def _init_tpv(self, config: TpvConfig | None) -> None:
        # The take the TPV camera is recording into, kept after the FPV part is
        # released so late TPV results and the TPV download still update it.
        self._tpv_take: take.Take | None = None
        self._tpv_download_ready = False
        self.tpv: TpvCoordinator | None = None
        if config is None:
            return
        self.tpv = TpvCoordinator(
            config,
            post=self._events.put,
            schedule=lambda s, fn: self.root.after(int(s * 1000), fn),
            cancel=self.root.after_cancel,
            on_report=self._on_tpv_report,
            on_settled=self._on_tpv_settled,
            on_change=self._on_tpv_change,
        )

    def _tpv_event(self, kind: TpvEv, arg: Any = None) -> None:
        if self.tpv is not None:
            self.tpv.event(kind, arg)

    def _on_tpv_change(self) -> None:
        self._update_controls()

    def _build_tpv_row(self, parent: ttk.Frame) -> None:
        """Status, Reconnect/Reset and the preview checkbox of the TPV camera."""
        assert self.tpv is not None and self.tpv_preview_var is not None
        flow = _Flow(parent)
        flow.pack(fill="x")
        status = ttk.Label(flow, textvariable=self.tpv_status, width=44, anchor="w")
        flow.add(status)
        self.tpv_button = tk.Button(
            flow, text="Reconnect TPV", width=14, command=self._on_tpv_button
        )
        flow.add(self.tpv_button)
        self._tpv_preview_checkbutton = ttk.Checkbutton(
            flow,
            text="TPV preview",
            variable=self.tpv_preview_var,
            command=self._on_tpv_preview_toggle,
        )
        flow.add(self._tpv_preview_checkbutton)
        flow.add(
            ttk.Checkbutton(
                flow,
                text="Two-camera video",
                variable=self.two_camera_var,
                command=self._on_two_camera_toggle,
            )
        )
        self._tpv_pane_state: TpvState | None = None

    def _tpv_unavailable(self) -> bool:
        """Not connected and no take or command under way: the preview setting
        can only be remembered for the next connect."""
        t = self.tpv.tpv if self.tpv is not None else None
        return (
            t is not None
            and t.state in (TpvState.FAILED, TpvState.UNKNOWN)
            and not t.in_take
            and not t.fpv_active
        )

    def _preroll_running(self) -> bool:
        """A pre-roll take is open (the TPV camera records before Start)."""
        return self.tpv is not None and self.tpv.tpv.in_take and self.tpv.tpv.preroll

    def _preroll_allowed(self) -> bool:
        return (
            self.tpv is not None
            and can_preroll(self.tpv.tpv)
            and not self._busy
            and not self._recording
            and self._takes.take is None  # the previous FPV take has finished
            and self._ui_state is not us.UiState.TESTING  # a test records nothing
        )

    def _tpv_status_text(self) -> str:
        if self.tpv is None:
            return ""
        text = self.tpv.status_text()
        current = self._tpv_take
        cam = current.tpv if current is not None else None
        if self.tpv.tpv.state is TpvState.RECORDING and cam and cam.start:
            elapsed = int(time.monotonic() - cam.start.ok)
            text += f" {elapsed // 60:02d}:{elapsed % 60:02d}"
        return text

    def _update_tpv_controls(self) -> None:
        if self.tpv is None or self.preroll_button is None:
            return
        t = self.tpv.tpv
        if can_cancel_preroll(t):
            self.preroll_button.config(
                text="Cancel pre-roll", state="normal", bg="#ef6c00", fg="white"
            )
        else:
            state = "normal" if self._preroll_allowed() else "disabled"
            self.preroll_button.config(
                text="Pre-roll start", state=state, bg="#1565c0", fg="white"
            )
        if self.tpv_button is not None:
            if t.state is TpvState.UNKNOWN:
                text, ok = "Reset TPV", can_reset(t)
            else:
                text, ok = "Reconnect TPV", can_reconnect(t)
            self.tpv_button.config(text=text, state="normal" if ok else "disabled")
        toggle_ok = can_set_preview(t) or self._tpv_unavailable()
        self._tpv_preview_checkbutton.config(
            state="normal" if toggle_ok else "disabled"
        )
        self.tpv_status.set(self._tpv_status_text())
        self._refresh_tpv_pane()

    def _refresh_tpv_pane(self) -> None:
        """Start, pause or label the TPV preview to match the camera's state."""
        pane, tpv = self.tpv_pane, self.tpv
        if pane is None or tpv is None or self.tpv_preview_var is None:
            return
        if not self.tpv_preview_var.get():
            pane.stop()
            return
        t = tpv.tpv
        changed = t.state is not self._tpv_pane_state
        self._tpv_pane_state = t.state
        if t.state is TpvState.CONNECTING and changed:
            pane.show_message("Connecting to TPV camera...")
        elif t.state is TpvState.FAILED and changed:
            pane.show_message("TPV camera not available")
        elif t.state is TpvState.UNKNOWN and changed and not t.in_take:
            pane.show_message("TPV camera not answering")
        elif t.state is TpvState.IDLE and not pane.running:
            # ffmpeg needs several seconds to probe the stream.
            pane.show_message("Starting preview...")
            pane.start()
        recording = t.in_take and t.state in (
            TpvState.STARTING, TpvState.RECORDING, TpvState.STOPPING,
            TpvState.UNKNOWN,
        )  # fmt: skip
        pane.set_paused(recording and tpv.config.spec.pauses_preview)

    def _layout_previews(self) -> None:
        """One pane fills the preview area; two go side by side or stacked,
        whichever shows bigger frames."""
        fpv, tpv = self.fpv_pane, self.tpv_pane
        two = tpv is not None and bool(
            self.tpv_preview_var and self.tpv_preview_var.get()
        )
        fpv.show_caption = two
        if tpv is not None:
            tpv.show_caption = two
        if not two:
            if tpv is not None:
                tpv.frame.place_forget()
            fpv.frame.place(relx=0, rely=0, relwidth=1, relheight=1)
            return
        assert tpv is not None
        host = self._video_host
        width, height = host.winfo_width(), host.winfo_height()
        if width <= 1 or height <= 1:
            width, height = DISPLAY_WIDTH, DISPLAY_WIDTH * 9 // 16
        if preview_arrangement(width, height) == "row":
            fpv.frame.place(relx=0, rely=0, relwidth=0.5, relheight=1)
            tpv.frame.place(relx=0.5, rely=0, relwidth=0.5, relheight=1)
        else:
            fpv.frame.place(relx=0, rely=0, relwidth=1, relheight=0.5)
            tpv.frame.place(relx=0, rely=0.5, relwidth=1, relheight=0.5)

    def _on_tpv_preview_toggle(self) -> None:
        """Turn the TPV camera's preview stream on or off (not just its pane)."""
        if self.tpv is None or self.tpv_preview_var is None:
            return
        enabled = self.tpv_preview_var.get()
        if can_set_preview(self.tpv.tpv):
            self.tpv.event(TpvEv.PREVIEW_REQUESTED, enabled)
        elif self._tpv_unavailable():
            # Nothing to tell the camera now: hide or show the pane, and the
            # next (re)connect starts the camera's preview accordingly.
            self.tpv.preview_wanted = enabled
        else:
            self.tpv_preview_var.set(not enabled)
            return
        self._save_tpv_value("preview", enabled)
        self._layout_previews()
        self._update_controls()

    def _on_two_camera_toggle(self) -> None:
        """Remember whether the next takes are made into two-camera videos."""
        block = _read_config(self.config_file).get("two_camera")
        block = dict(block) if isinstance(block, dict) else {}
        block["enabled"] = bool(self.two_camera_var.get())
        save_config_values(self.config_file, {"two_camera": block})

    def _save_tpv_value(self, key: str, value: Any) -> None:
        block = _read_config(self.config_file).get("tpv_camera")
        block = dict(block) if isinstance(block, dict) else {}
        block[key] = value
        save_config_values(self.config_file, {"tpv_camera": block})

    def _on_tpv_button(self) -> None:
        """Reconnect a failed TPV camera, or Reset one that stopped answering."""
        if self.tpv is None:
            return
        if self.tpv.tpv.state is TpvState.UNKNOWN:
            self.tpv.event(TpvEv.RESET_PRESSED)
        else:
            self.tpv.event(TpvEv.RECONNECT_PRESSED)

    def _on_preroll_button(self) -> None:
        """Start the TPV camera alone (the director prepares the scene), or
        cancel that pre-roll. Start recording then joins it."""
        if self.tpv is None:
            return
        if can_cancel_preroll(self.tpv.tpv):
            self.tpv.event(TpvEv.CANCEL_PRESSED)
            self.status.set("Cancelling the pre-roll…")
            return
        if not self._preroll_allowed():
            return
        name = self._folder_name()
        if name is None:
            return
        self._on_config_commit()
        clip_dir = self.controller.output_dir / name
        try:
            clip_dir.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            self.status.set(f"Cannot create the folder {clip_dir}: {e}")
            return
        self.tpv.event(TpvEv.PREROLL_PRESSED)
        if self.tpv.tpv.in_take:
            self._begin_take(clip_dir)
            self.status.set(
                "TPV pre-roll: press Start recording when the scene is ready."
            )
        self._update_controls()

    def _on_tpv_report(self, report: Report) -> None:
        """Record a TPV result in its take (also when it arrives late)."""
        current = self._tpv_take
        if current is None or take.TPV not in current.cameras:
            return
        cam = current.tpv
        assert cam is not None
        cmd, ok = report.cmd, report.kind is ReportKind.DONE
        failed = report.kind is ReportKind.FAILED
        if cmd is TpvCmd.START:
            if ok:
                cam.start = report.value
                cam.outcome = take.Outcome.RECORDED
                cam.start_error = None
            elif failed:
                cam.start_error = report.error
                if cam.outcome is not take.Outcome.RECORDED:
                    cam.outcome = take.Outcome.FAILED
            elif cam.outcome is take.Outcome.NOT_STARTED:
                cam.outcome = take.Outcome.UNKNOWN  # no answer yet
        elif cmd is TpvCmd.STOP:
            if ok:
                cam.stop, files = report.value
                cam.files = [take.TakeFile(f) for f in files]
                cam.stop_error = None
                if files:
                    cam.outcome = take.Outcome.RECORDED  # even if the start timed out
                    if take.TPV not in current.pending:
                        # A late answer after the take settled: fetch the files
                        # once the state machine has seen the result.
                        current.pending.add(take.TPV)
                        self._tpv_download_ready = True
                        self._events.put(self._maybe_download_tpv)
            elif failed:
                cam.stop_error = report.error
                cam.outcome = take.Outcome.UNKNOWN  # may still be recording
            elif cam.stop is None:  # deadline: a late answer replaces this
                cam.stop_error = "no answer from the camera to the stop command"
                cam.outcome = take.Outcome.UNKNOWN
        elif cmd is TpvCmd.DOWNLOAD and report.kind is not ReportKind.DEADLINE:
            done = set(report.value or [])
            for entry in cam.files:
                if entry.camera_file in done:
                    entry.downloaded = True
            first = cam.files[0] if cam.files else None
            if cam.timecode is None and first and first.downloaded and first.local_file:
                cam.timecode = _clip_start(first.local_file)
            if failed:
                cam.download_error = report.error
            self._release_tpv(current)
            return
        elif (
            report.kind is ReportKind.LOST
            and self.tpv is not None
            and (self.tpv.tpv.in_take)
        ):
            if cam.stop is None:
                cam.stop_error = f"connection lost: {report.error}"
            if cam.outcome is not take.Outcome.FAILED:
                cam.outcome = take.Outcome.UNKNOWN
        else:
            return
        if current.fpv.start is not None:
            self._takes.save(current)

    def _on_tpv_settled(self, discarded: bool) -> None:
        """The TPV part of the take is over: download its files once the FPV
        download is done, so the TPV transfer never delays the QR code."""
        current = self._tpv_take
        if current is None:
            return
        if discarded:
            # Only a take whose FPV recording never started is discarded: a
            # cancelled pre-roll, or one never joined by Start.
            if self._takes.take is current and current.fpv.start is None:
                self._takes.discard()
                if not self._recording:
                    self.status.set("Pre-roll cancelled; nothing was kept.")
            self._tpv_take = None
            return
        cam = current.tpv
        assert cam is not None
        if cam.files and self.tpv is not None and self.tpv.tpv.state is TpvState.IDLE:
            self._tpv_download_ready = True
            self._maybe_download_tpv()
            return
        if cam.files:
            cam.download_error = "the camera's state is unknown; not downloaded"
        self._release_tpv(current)

    def _maybe_download_tpv(self) -> None:
        current = self._tpv_take
        if current is None or not self._tpv_download_ready:
            return
        if take.FPV in current.pending or self.tpv is None:
            return  # the FPV download goes first
        self._tpv_download_ready = False
        cam = current.tpv
        assert cam is not None
        state = self.tpv.tpv
        if state.state is not TpvState.IDLE or state.in_take:
            cam.download_error = "the TPV camera was busy; not downloaded"
            self._release_tpv(current)
            return
        for entry in cam.files:
            base = take.clip_base(current.stamp, take.TPV, entry.camera_file)
            entry.local_file = current.clip_dir / f"{base}_original.mp4"
        files = [(e.camera_file, e.local_file) for e in cam.files]
        if not self.tpv.download(files):
            cam.download_error = "the TPV camera could not start the download"
            self._release_tpv(current)

    def _release_tpv(self, current: take.Take) -> None:
        # The take stays in self._tpv_take: a late TPV result still updates it.
        self._takes.release(take.TPV, current)

    # Robot motions ------------------------------------------------------------
    # The flow is driven by sw/robot/ui_state.py; these methods feed it events
    # and carry out the actions it returns. Robot results arrive on worker
    # threads and are posted to self._events, so widgets are only touched here.

    def _init_robot(
        self,
        runner: MotionRunner | None,
        motions: dict[str, MotionConfig] | None,
        broken: dict[str, str] | None,
        motion: str,
        settings: RobotSettings | None,
    ) -> None:
        self.motion_runner = runner
        self.motions = dict(motions or {})
        self.robot_settings = settings or RobotSettings()
        # Disabled motions and why (startup check, broken motion.json, load).
        self._motion_reasons: dict[str, str] = dict(broken or {})
        known = motion in self.motions or motion in self._motion_reasons
        self._motion: str | None = motion if runner is not None and known else None
        if runner is not None and motion and not known:
            logger.warning("Saved motion %r is not published; using none", motion)
        self._ui_state = (
            us.UiState.CHECKING if runner is not None else us.UiState.UNAVAILABLE
        )
        self._robot_op = 0
        self._timers: list[str] = []
        self._stop_recording_requested = False
        self._poll_ticks = 0
        self.motion_buttons: dict[str | None, tk.Button] = {}
        self.robot_button: tk.Button | None = None
        self.test_button: tk.Button | None = None
        self.aim_button: tk.Button | None = None
        self._observe: Any = None  # set when the backend can aim at people
        self._aim_hub: Any = None
        self._execution: dict[str, Any] | None = None  # of the current take
        if settings is not None and settings.backend == "ros" and runner is not None:
            from sw.robot.ros_motion_runner import camera_observer

            found = camera_observer(runner.service, settings)
            if found is not None:
                self._aim_hub, self._observe = found
        self.robot_status = tk.StringVar(master=self.root)

    def _build_motion_row(self, parent: ttk.Frame) -> None:
        """One button per motion plus "No motion"; disabled motions stay visible
        and show their reason on mouse-over."""
        flow = _Flow(parent)
        flow.pack(fill="x")
        flow.add(ttk.Label(flow, text="Motion", width=10, anchor="w"))
        names: list[str | None] = [None]
        names += sorted(set(self.motions) | set(self._motion_reasons))
        for name in names:
            button = tk.Button(
                flow,
                text=self._motion_label(name),
                command=functools.partial(self._on_motion_click, name),
            )
            button.bind("<Enter>", functools.partial(self._on_motion_hover, name))
            self.motion_buttons[name] = button
            flow.add(button)
        # The reason line sits under the buttons, wrapped to the window width.
        status = ttk.Label(parent, textvariable=self.robot_status, anchor="w")
        status.pack(fill="x", pady=(4, 0))
        _wrap_label(status, parent)

    def _motion_label(self, name: str | None) -> str:
        """Button text; portrait motions are marked (D11)."""
        if name is None:
            return "No motion"
        config = self.motions.get(name)
        if config is not None and config.format == "portrait":
            return f"{name} (portrait)"
        return name

    def _motion_ok(self, name: str | None) -> bool:
        return name is None or (
            name in self.motions and name not in self._motion_reasons
        )

    def _can_change_motion(self) -> bool:
        return self._ui_state is us.UiState.IDLE and not self._recording

    def _on_motion_hover(self, name: str | None, _event: Any = None) -> None:
        if name in self._motion_reasons:
            self.robot_status.set(f"'{name}' disabled: {self._motion_reasons[name]}")

    def _on_motion_click(self, name: str | None) -> None:
        if name == self._motion or not self._can_change_motion():
            return
        if not self._motion_ok(name):
            return
        label = name or "No motion"
        if not messagebox.askyesno("Change motion", f"Change the motion to '{label}'?"):
            return
        # The dialog runs a nested event loop: things may have changed meanwhile.
        if not (self._can_change_motion() and self._motion_ok(name)):
            self.robot_status.set("Motion not changed: the robot or camera got busy.")
            return
        self._motion = name
        save_motion(self.config_file, name or "")
        self._robot_event(us.Ev.SELECT_CONFIRMED, name)

    def _on_robot_button(self) -> None:
        """Move to Start, or Stop robot while moving, or Clear fault."""
        state = self._ui_state
        if state is us.UiState.IDLE:
            self._robot_event(us.Ev.MOVE_TO_START)
        elif state is us.UiState.MOVING_TO_START:
            self._robot_event(us.Ev.STOP_PRESSED)
        elif state is us.UiState.FAULT:
            self._robot_event(us.Ev.FAULT_CLEARED)

    def _on_test_button(self) -> None:
        """Test motion: play the selected motion with no recording; Stop test
        while it plays."""
        if self._ui_state is us.UiState.TESTING:
            self._robot_event(us.Ev.STOP_PRESSED)
        elif self._ui_state is us.UiState.IDLE and self._test_allowed():
            self._robot_event(us.Ev.TEST_PRESSED)

    def _on_aim_button(self) -> None:
        """Aim at people; while looking and planning: stop that; with an aimed
        shot: back to the published one."""
        runner = self.motion_runner
        if self._ui_state is us.UiState.AIMING:
            self._robot_event(us.Ev.STOP_PRESSED)
        elif self._ui_state is us.UiState.IDLE and self._test_allowed():
            if runner.aimed is not None:
                runner.use(None)
                self.robot_status.set(f"'{self._motion}' as published.")
                self._update_controls()
            else:
                self._robot_event(us.Ev.AIM_PRESSED)

    def _ask_aim(self, plan: Any) -> None:
        """Show the predicted picture; the shot is used only if approved."""
        window = tk.Toplevel(self.root)
        window.title(f"Predicted picture: {plan.motion}")
        if plan.preview is not None:
            image = ImageTk.PhotoImage(Image.open(plan.preview).convert("RGB"))
            label = tk.Label(window, image=image)
            label.image = image  # Keep a reference or Tk drops the image
            label.pack(padx=16, pady=16)
        count = len(plan.people.people)
        approved = messagebox.askyesno(
            "Use this shot?",
            f"'{plan.motion}' aimed at {count} "
            f"{'person' if count == 1 else 'people'}. Use it for the next take?",
            parent=window,
        )
        window.destroy()
        # The dialog runs a nested event loop: things may have changed meanwhile.
        if not (self._can_change_motion() and self._motion == plan.motion):
            self.robot_status.set("Not used: the robot or camera got busy.")
            return
        self.motion_runner.use(plan if approved else None)
        self.robot_status.set(
            f"'{plan.motion}' is aimed at the people. Press Move to Start."
            if approved
            else f"'{plan.motion}' as published."
        )
        self._update_controls()

    def _test_allowed(self) -> bool:
        """Nothing else is using the camera or the take."""
        return not (self._busy or self._recording or self._preroll_running())

    def _robot_context(self) -> us.Context:
        runner = self.motion_runner
        at_start, error = False, math.inf
        if runner is not None and self._motion in self.motions:
            at_start, error = runner.at_start(self._motion)
        return us.Context(
            motion=self._motion,
            at_start=at_start,
            start_error_deg=error,
            auto_stop=self.robot_settings.auto_stop_after_motion,
            runner_fault=runner is not None and runner.state is RunnerState.FAULT,
            move_speed_pct=self.robot_settings.move_to_start_speed_pct,
        )

    def _robot_event(self, kind: us.Ev, arg: Any = None) -> None:
        state = self._ui_state
        new, actions = us.transition(state, us.Event(kind, arg), self._robot_context())
        if new is state and not actions:
            logger.debug("Robot UI: %s ignored in %s", kind.value, state.value)
        else:
            logger.info("Robot UI: %s: %s -> %s", kind.value, state.value, new.value)
        self._ui_state = new
        for action in actions:
            self._do_robot_action(action)
        if new is not us.UiState.CLOSED:
            self._update_controls()

    def _do_robot_action(self, action: us.Action) -> None:
        kind, arg = action.kind, action.arg
        runner = self.motion_runner
        assert runner is not None
        ev = self._robot_event
        if kind is us.Act.STATUS:
            self.robot_status.set(arg)
        elif kind is us.Act.LOAD:
            self._run_robot(
                lambda: runner.load(arg),
                lambda _: ev(us.Ev.LOADED),
                lambda e: ev(us.Ev.LOAD_FAILED, e),
            )
        elif kind is us.Act.MOVE_TO_START:
            self._run_robot(
                lambda: runner.move_to_start(arg),
                lambda _: ev(us.Ev.MOVE_DONE),
                lambda e: ev(us.Ev.MOVE_FAILED, e),
            )
        elif kind is us.Act.AIM:
            self._run_robot(
                lambda: runner.aim(arg, self._observe),
                lambda plan: ev(us.Ev.AIMED, plan),
                lambda e: ev(us.Ev.AIM_FAILED, e),
            )
        elif kind is us.Act.SHOW_AIM:
            # After this event: the dialog runs its own event loop.
            self._events.put(functools.partial(self._ask_aim, arg))
        elif kind is us.Act.PREPARE:
            self._run_robot(
                lambda: runner.prepare(arg),
                lambda timing: (self._on_prepared(timing), ev(us.Ev.PREPARED)),
                lambda e: ev(us.Ev.PREPARE_FAILED, e),
            )
        elif kind is us.Act.RUN:
            requested = time.monotonic()
            self._timing_at("pre-roll elapsed, run requested", requested)
            self._run_robot(
                lambda: runner.run(arg),
                lambda timing: (self._on_motion_done(timing), ev(us.Ev.MOTION_DONE)),
                self._on_motion_failed,
            )
        elif kind is us.Act.TEST_RUN:
            # Like RUN, but no take: no timing prints, no clip offset.
            self._run_robot(
                lambda: runner.run(arg),
                lambda _: ev(us.Ev.MOTION_DONE),
                lambda e: ev(us.Ev.MOTION_FAILED, e),
            )
        elif kind is us.Act.START_RECORDING:
            started = self._start_recording(
                on_started=lambda: ev(us.Ev.RECORDING_STARTED),
                on_failed=lambda e: ev(us.Ev.RECORDING_FAILED, e),
            )
            if not started:  # bad folder/image name; the status says why
                self._events.put(
                    lambda: ev(us.Ev.RECORDING_FAILED, "check the folder and image")
                )
        elif kind is us.Act.SCHEDULE_PRE_ROLL:
            self._schedule(self.robot_settings.pre_roll_s, us.Ev.PRE_ROLL_ELAPSED)
        elif kind is us.Act.SCHEDULE_POST_ROLL:
            self._schedule(self.robot_settings.post_roll_s, us.Ev.POST_ROLL_ELAPSED)
        elif kind is us.Act.CANCEL_TIMERS:
            for handle in self._timers:
                self.root.after_cancel(handle)
            self._timers.clear()
        elif kind is us.Act.STOP_ROBOT:
            self._stop_robot()
        elif kind is us.Act.STOP_RECORDING:
            self._stop_recording()
        elif kind is us.Act.CLEAR_FAULT:
            runner.clear_fault()
        elif kind is us.Act.CLOSE_RUNNER:
            runner.close()
        elif kind is us.Act.MARK_INVALID:
            name, reason = arg
            if name is not None:
                self._motion_reasons[name] = reason
                if self._motion == name:
                    self._motion = None  # in memory only; the config keeps it

    def _timing_at(self, label: str, t: float | None) -> None:
        """Print one timing stamp, relative to the camera's shutter answer."""
        if t is None:
            _timing_print(f"{label}: not seen")
        elif self._shutter_times is None:
            _timing_print(f"{label}: {t:.3f} (no shutter time)")
        else:
            _timing_print(f"{label}: {t - self._shutter_times[1]:+.3f} s")

    def _on_prepared(self, timing: Any) -> None:
        if not isinstance(timing, dict):
            return
        _timing_print(
            f"prepare: auto mode {timing['auto'] - timing['start']:.3f} s, "
            f"check + ProgramLoad {timing['loaded'] - timing['auto']:.3f} s "
            "(both before the camera starts)"
        )

    def _on_motion_done(self, timing: Any) -> None:
        """Print the run's stamps and measure where the motion starts in the
        clip: arm first moving, minus the camera's first frame."""
        if not isinstance(timing, dict):
            return
        self._execution = timing.get("execution")
        self._timing_at("run job started", timing.get("start"))
        self._timing_at("ProgramRun sent", timing.get("run_sent"))
        self._timing_at("ProgramRun returned", timing.get("run_returned"))
        self._timing_at("program running (state cache)", timing.get("running"))
        self._timing_at("arm moving (state cache)", timing.get("moving"))
        start = timing.get("moving") or timing.get("run_returned")
        if self._shutter_times is None or start is None:
            return
        delay = self.robot_settings.camera_start_delay_s
        self._motion_offset_s = start - self._shutter_times[1] - delay
        _timing_print(
            f"motion offset in clip = {self._motion_offset_s:.3f} s "
            f"(camera_start_delay_s {delay:.3f}); pre_roll_s is "
            f"{self.robot_settings.pre_roll_s:.3f}"
        )

    def _on_motion_failed(self, error: Exception) -> None:
        cause = error.__cause__ or error
        self._execution = getattr(cause, "outcome", None)
        self._robot_event(us.Ev.MOTION_FAILED, error)

    def _stop_robot(self) -> None:
        # stop() never raises but can wait ~1 s for the RPC lock; keep the UI
        # responsive.
        runner = self.motion_runner
        assert runner is not None
        threading.Thread(target=runner.stop, name="robot-stop", daemon=True).start()

    def _schedule(self, seconds: float, kind: us.Ev) -> None:
        handle = ""

        def fire() -> None:
            if handle in self._timers:
                self._timers.remove(handle)
            self._robot_event(kind)

        handle = self.root.after(int(seconds * 1000), fire)
        self._timers.append(handle)

    def _run_robot(
        self,
        start: Callable[[], concurrent.futures.Future],
        on_done: Callable[[Any], None],
        on_error: Callable[[Exception], None],
    ) -> None:
        """Start a MotionRunner job; callbacks run on the Tk thread. A result
        from an operation older than the latest one is ignored."""
        self._robot_op += 1
        op = self._robot_op

        def deliver(future: concurrent.futures.Future | None, error: Exception | None):
            if op != self._robot_op:
                logger.info("Ignoring a stale robot result (op %d)", op)
                return
            if future is not None:
                error = future.exception()
            if error is not None:
                logger.warning("Robot operation failed: %s", error)
                on_error(error)
            else:
                assert future is not None
                on_done(future.result())

        try:
            future = start()
        except Exception as e:  # pylint: disable=broad-except
            self._events.put(functools.partial(deliver, None, e))
            return
        future.add_done_callback(
            lambda f: self._events.put(functools.partial(deliver, f, None))
        )

    def _start_robot_check(self) -> None:
        runner = self.motion_runner
        assert runner is not None
        self.robot_status.set("Checking robot…")
        self._run_robot(
            runner.connect_and_check, self._on_robot_checked, self._on_robot_unreachable
        )
        op = self._robot_op
        self.root.after(
            int(getattr(runner, "startup_timeout_s", ROBOT_CHECK_TIMEOUT_S) * 1000),
            lambda: self._robot_check_timeout(op),
        )

    def _robot_check_timeout(self, op: int) -> None:
        if self._ui_state is us.UiState.CHECKING and op == self._robot_op:
            self._robot_op += 1  # a late answer is now stale
            self._on_robot_unreachable(TimeoutError("no answer from the robot"))

    def _on_robot_unreachable(self, error: Exception) -> None:
        for name in self.motions:
            self._motion_reasons.setdefault(name, f"robot unreachable: {error}")
        self._motion = None
        self._robot_event(us.Ev.STARTUP_FAILED, error)

    def _on_robot_checked(self, reasons: dict[str, str | None]) -> None:
        for name, reason in reasons.items():
            if reason is not None:
                self._motion_reasons[name] = reason
        saved = self._motion
        if saved is not None and not self._motion_ok(saved):
            self._motion = None  # in memory only; the config keeps the saved value
        self._robot_event(us.Ev.STARTUP_CHECKED)
        if saved is not None and self._motion is None:
            self.robot_status.set(
                f"Saved motion '{saved}' is disabled ({self._motion_reasons[saved]}); "
                "using No motion."
            )
        elif self._motion is not None:
            self._robot_event(us.Ev.SELECT_CONFIRMED, self._motion)

    def _record_allowed_by_robot(self) -> bool:
        if self.motion_runner is None or self._motion is None:
            return True
        return self._ui_state in (
            us.UiState.IDLE,
            us.UiState.UNAVAILABLE,
            us.UiState.FAULT,
            *us.MOTION_STATES,
        )

    def _update_test_button(self) -> None:
        if self.test_button is None:
            return
        if self._ui_state is us.UiState.TESTING:
            self.test_button.config(
                text="Stop test", bg="#c62828", fg="white", state="normal"
            )
            return
        usable = (
            self._ui_state is us.UiState.IDLE
            and self._motion is not None
            and self._test_allowed()
            and self._robot_context().at_start
        )
        self.test_button.config(
            text="Test motion",
            bg="#6a1b9a" if usable else "#e0e0e0",
            fg="white" if usable else "black",
            state="normal" if usable else "disabled",
        )

    def _update_aim_button(self) -> None:
        if self.aim_button is None:
            return
        if self._ui_state is us.UiState.AIMING:
            self.aim_button.config(
                text="Stop aiming", bg="#c62828", fg="white", state="normal"
            )
            return
        usable = (
            self._ui_state is us.UiState.IDLE
            and self._motion is not None
            and self._test_allowed()
        )
        aimed = self.motion_runner.aimed is not None
        self.aim_button.config(
            text="Use published" if aimed else "Aim at people",
            bg="#00695c" if usable else "#e0e0e0",
            fg="white" if usable else "black",
            state="normal" if usable else "disabled",
        )

    def _update_robot_controls(self) -> None:
        if self.motion_runner is None or self._ui_state is us.UiState.CLOSED:
            return
        state = self._ui_state
        can_change = self._can_change_motion()
        for name, button in self.motion_buttons.items():
            active = name == self._motion
            ok = self._motion_ok(name)
            button.config(
                relief="sunken" if active else "raised",
                bg="#1565c0" if active else "#e0e0e0",
                fg="white" if active else "black",
                disabledforeground="#9e9e9e" if ok else "#c62828",
                state="normal" if can_change and ok else "disabled",
            )
        self._update_test_button()
        self._update_aim_button()
        if self.robot_button is None:
            return
        if state is us.UiState.MOVING_TO_START:
            self.robot_button.config(
                text="Stop robot", bg="#c62828", fg="white", state="normal"
            )
        elif state is us.UiState.FAULT:
            self.robot_button.config(
                text="Clear fault", bg="#f9a825", fg="black", state="normal"
            )
        else:
            usable = state is us.UiState.IDLE and self._motion is not None
            usable = usable and not self._recording
            at_start = usable and self._robot_context().at_start
            self.robot_button.config(
                text="Move to Start",
                bg="#ef6c00" if usable and not at_start else "#e0e0e0",
                fg="white" if usable and not at_start else "black",
                state="normal" if usable else "disabled",
            )

    # UI ---------------------------------------------------------------------

    def _update_controls(self) -> None:
        if self._recording:
            self.record_button.config(
                text="Stop recording",
                bg="#c62828",
                fg="white",
                activebackground="#b71c1c",
            )
        else:
            self.record_button.config(
                text="Start recording",
                bg="#2e7d32",
                fg="white",
                activebackground="#1b5e20",
            )
        record_ok = not self._busy and self._record_allowed_by_robot()
        self.record_button.config(state="normal" if record_ok else "disabled")
        self._update_mode_states()
        self._update_robot_controls()
        # The folder and image are fixed for the duration of a recording
        # and its download.
        locked = self._busy or self._recording or self._preroll_running()
        radio_state = "disabled" if locked else "normal"
        self.folder_entry.config(state=radio_state)
        self.image_entry.config(state=radio_state)
        self._flash_checkbutton.config(state=radio_state)
        self._fades_checkbutton.config(state=radio_state)
        self._update_tpv_controls()

    def _poll(self) -> None:
        while True:
            try:
                self._events.get_nowait()()
            except queue.Empty:
                break

        if self._recording and not self._busy:
            elapsed = int(time.monotonic() - self._record_started)
            suffix = fpv_suffix(self.tpv.tpv) if self.tpv is not None else ""
            self.status.set(
                f"● Recording {self.picker.mode.label} — \
                {elapsed // 60:02d}:{elapsed % 60:02d}{suffix}"
            )

        self._poll_ticks += 1
        if self._poll_ticks % ROBOT_REFRESH_TICKS == 0:
            self._update_robot_controls()

        self.fpv_pane.poll()
        if self.tpv_pane is not None:
            self.tpv_pane.poll()
            if self._poll_ticks % TPV_STATUS_TICKS == 0:
                self.tpv_status.set(self._tpv_status_text())

        self.root.after(15, self._poll)

    def _open_qr_window(self, item: Shared) -> None:
        """Show the QR code for a clip in its own window, until the user closes it."""
        if self._qr_window is not None and self._qr_window.winfo_exists():
            self._qr_window.destroy()
        window = tk.Toplevel(self.root)
        window.title("QR code")
        image = ImageTk.PhotoImage(Image.open(item.qr).convert("RGB"))
        label = tk.Label(window, image=image, bg="white")
        label.image = image  # Keep a reference or Tk drops the image
        label.pack(padx=16, pady=(16, 8))
        tk.Label(window, text=item.url, wraplength=420, justify="center").pack(
            padx=16, pady=(0, 16)
        )
        self._qr_window = window

    def _on_close(self) -> None:
        # Stop the robot first: the GoPro shutdown below can take seconds. The
        # shutdown also stops a recording in progress.
        if self.motion_runner is not None:
            self._robot_event(us.Ev.CLOSE)
        if self.kiosk is not None:
            self.kiosk.event(ks.Ev.CLOSE)
            self.kiosk.player.stop()
            self.kiosk.journal.append(None, "app_closed")
        self.fpv_pane.stop()
        if self.tpv_pane is not None:
            self.tpv_pane.stop()
        self.record_button.config(state="disabled")
        self.status.set("Closing…")
        self.root.update_idletasks()
        try:
            self.controller.submit(self.controller.shutdown()).result(timeout=15)
        except Exception:  # pylint: disable=broad-except
            logger.exception("Shutdown did not complete cleanly")
        if self.tpv is not None:
            self.tpv.close(timeout_s=TPV_CLOSE_TIMEOUT_S)
        self.postprocessor.stop()
        self.root.destroy()


def _make_runner(
    settings: RobotSettings,
    motions: dict[str, MotionConfig],
    args: argparse.Namespace,
) -> MotionRunner:
    """The runner for robot.backend. The ROS modules are only loaded when chosen."""
    if settings.backend == "lua":
        return MotionRunner.for_robot(settings, motions)
    if args.robot_ip:
        raise ValueError("--robot-ip is for backend 'lua': set robot.deployment")
    from sw.robot.ros_motion_runner import make_runner

    return make_runner(
        settings,
        motions,
        MOTIONS_DIR,
        operator_confirmed=args.confirm_real_robot,
        runs_dir=MOTIONS_DIR.parent / "logs" / "ros",
    )


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Live preview and record video from a GoPro over USB."
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=DEFAULT_OUTPUT_DIR,
        help=(
            "Base folder for downloaded videos; each recording goes into a "
            "subfolder of it"
        ),
    )
    parser.add_argument(
        "--port",
        type=int,
        default=None,
        help="UDP port for the FPV preview stream (default: fpv_camera.port, 8554)",
    )
    parser.add_argument(
        "--fpv-serial",
        "--serial",
        dest="fpv_serial",
        default=None,
        help=(
            "FPV (robot) camera serial, or its last 3 digits. Default: "
            "fpv_camera.serial, else auto-discovered via mDNS"
        ),
    )
    parser.add_argument(
        "--fpv-model",
        choices=sorted(MODELS),
        default=None,
        help="FPV camera model (default: fpv_camera.model, else hero10)",
    )
    parser.add_argument(
        "--tpv-serial",
        default=None,
        help="TPV (tripod) camera serial or its last 3 digits; enables the TPV camera",
    )
    parser.add_argument(
        "--tpv-model",
        choices=sorted(MODELS),
        default=None,
        help="TPV camera model (default: tpv_camera.model, else hero13)",
    )
    parser.add_argument(
        "--no-tpv",
        action="store_true",
        help="Run with the FPV camera only, ignoring the tpv_camera config block",
    )
    parser.add_argument(
        "--tpv-preroll-keep",
        type=float,
        default=None,
        metavar="SECONDS",
        help="TPV pre-roll kept in the rendered video (default: "
        "tpv_camera.preroll_keep_s, else 2.5; 0-10)",
    )
    parser.add_argument(
        "--no-upload",
        action="store_true",
        help="Only download and watermark; skip the upload and QR code",
    )
    parser.add_argument(
        "--robot-ip",
        default=None,
        help="Fairino controller IP (overrides 'robot.ip' in the config file)",
    )
    parser.add_argument(
        "--confirm-real-robot",
        action="store_true",
        help="Needed with robot.backend 'ros' and robot.deployment 'real'",
    )
    parser.add_argument(
        "--no-robot",
        action="store_true",
        help="Run without the robot: no motion buttons, recording only",
    )
    parser.add_argument(
        "--no-kiosk",
        action="store_true",
        help="No customer screen (terms, survey, QR); show the QR on this screen",
    )
    parser.add_argument("--verbose", action="store_true", help="Enable debug logging")
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    # The SDK logs every HTTP request/response at INFO; keep the console readable.
    logging.getLogger("open_gopro").setLevel(
        logging.DEBUG if args.verbose else logging.WARNING
    )

    folder, image, fadein_image, fadeout_image = load_config(CONFIG_FILE)
    flash_enabled, fades_enabled = load_effects(CONFIG_FILE)
    slow_motion_percent, exposure = load_edit_values(CONFIG_FILE)
    motion, robot_raw = load_robot_config(CONFIG_FILE)
    rig = load_rig_config(
        _read_config(CONFIG_FILE),
        Overrides(
            fpv_serial=args.fpv_serial,
            fpv_model=args.fpv_model,
            fpv_port=args.port,
            tpv_serial=args.tpv_serial,
            tpv_model=args.tpv_model,
            no_tpv=args.no_tpv,
            preroll_keep_s=args.tpv_preroll_keep,
        ),
    )
    if rig.tpv is None:
        logger.info("No TPV camera: recording with the FPV camera only")
    runner, settings, motions, broken = None, None, {}, {}
    if not args.no_robot:
        try:
            settings = robot_settings_from_dict(robot_raw)
        except (SchemaError, TypeError) as e:
            logger.error("Robot disabled: invalid 'robot' settings: %s", e)
        else:
            if args.robot_ip:
                settings = dataclasses.replace(settings, ip=args.robot_ip)
            motions, broken = load_motions(MOTIONS_DIR)
            try:
                runner = _make_runner(settings, motions, args)
            except (RuntimeError, ValueError) as e:
                logger.error("Robot disabled: %s", e)
    root = tk.Tk()
    LivestreamApp(
        root,
        GoProController(
            args.output_dir,
            rig.fpv_port,
            rig.fpv_serial,
            model=rig.fpv_model,
            exclude_serial=rig.tpv.spec.serial if rig.tpv else None,
            beeps=rig.fpv_beeps,
            anti_flicker=rig.fpv_anti_flicker,
        ),
        upload=not args.no_upload,
        folder=folder,
        image=image,
        fadein_image=fadein_image,
        fadeout_image=fadeout_image,
        config_file=CONFIG_FILE,
        flash_enabled=flash_enabled,
        fades_enabled=fades_enabled,
        slow_motion_percent=slow_motion_percent,
        exposure=exposure,
        motion_runner=runner,
        motions=motions,
        broken_motions=broken,
        motion=motion,
        robot_settings=settings,
        tpv=rig.tpv,
        preroll_keep_s=rig.preroll_keep_s,
        kiosk=None
        if args.no_kiosk
        else kiosk_config(_read_config(CONFIG_FILE).get("kiosk")),
    )
    root.mainloop()


if __name__ == "__main__":
    main()
