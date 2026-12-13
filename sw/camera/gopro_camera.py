"""One GoPro on the wired (USB) interface, as used by the livestream rig.

`GoProCamera` wraps a WiredGoPro: connect (with a model check), video mode,
preview on/off, shutter on/off with host-side timing, media listing and
download, and a keep-alive. It has no thread of its own: its coroutines run on
the loop of whoever owns it (the FPV controller's loop, or the TPV worker's).
Any supported model (sw/camera/models.py) can fill either role.

Two cameras on USB: each wired GoPro gets its own network interface, addressed
by the last three digits of its serial. Without a serial, the SDK takes the
first camera mDNS finds, which is ambiguous with two cameras attached;
`discover_serials` and `pick_serial` find "the one that is not the other".

Preview pause: on HERO10 firmware H21.01.01.62.00, starting a recording while
the USB preview runs kills the preview until a power cycle, so the preview is
stopped around recordings when `pause_preview_while_recording` is set (the
default, and the safe choice for a model that has not been tested). The default
comes from the model profile; a role's config can override it.
"""

from __future__ import annotations

import asyncio
import logging
import math
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import zeroconf
import zeroconf.asyncio
from open_gopro import WiredGoPro
from open_gopro.api.builders import HttpSetting
from open_gopro.models import constants, proto

from sw.camera.clip_time import ClockSync
from sw.camera.gopro_backend import GoProBackend
from sw.camera.models import ANTI_FLICKER_OPTIONS, ANTI_FLICKER_SETTING, CameraModel
from sw.camera.modes import ModeCatalog, VideoMode
from sw.camera.take import ShutterTimes

logger = logging.getLogger(__name__)

MDNS_SERVICE = "_gopro-web._tcp.local."
KEEP_ALIVE_PERIOD_S = 3.0
# Consecutive keep-alive failures after which the connection counts as lost.
KEEP_ALIVE_FAILURES_LOST = 3


@dataclass(frozen=True)
class CameraSpec:
    """How to reach and run one camera of the rig.

    Attributes:
        role: "fpv" or "tpv" (sw/camera/take.py).
        model: The camera's model profile.
        label: Name shown in the window and the manifest.
        serial: Serial number, or at least its last 3 digits. None: discover.
        port: Local UDP port the camera streams its preview to.
        preview: Start the preview when connecting.
        pause_preview_while_recording: Stop the preview around each recording.
            None: the model's default.
        beeps: Beep volume set at connect, one of models.BEEP_LEVELS. None:
            keep the camera's own setting.
        anti_flicker: Mains frequency set at connect, a key of
            models.ANTI_FLICKER_OPTIONS. None: keep the camera's own setting.
    """

    role: str
    model: CameraModel
    label: str
    serial: str | None
    port: int
    preview: bool = True
    pause_preview_while_recording: bool | None = None
    beeps: str | None = None
    anti_flicker: str | None = None

    @property
    def pauses_preview(self) -> bool:
        if self.pause_preview_while_recording is None:
            return self.model.pause_preview_while_recording
        return self.pause_preview_while_recording


def same_camera(a: str, b: str) -> bool:
    """True if two serials (or serial suffixes) address the same wired camera.

    The wired IP comes from the last three digits, so that is what must differ.
    """
    return a[-3:] == b[-3:]


def pick_serial(found: list[str], exclude: str) -> str:
    """The single discovered serial that is not `exclude`.

    Raises:
        RuntimeError: none or several candidates; the message says what to set.
    """
    others = [s for s in found if not same_camera(s, exclude)]
    if len(others) == 1:
        return others[0]
    if not found:
        raise RuntimeError(
            "no GoPro found on USB; is the FPV camera plugged in and on?"
        )
    if not others:
        raise RuntimeError(
            f"only the TPV camera ({exclude}) was found on USB; is the FPV "
            "camera plugged in and on?"
        )
    raise RuntimeError(
        f"several cameras found ({', '.join(others)}); set the FPV camera's "
        "serial (--fpv-serial)"
    )


async def discover_serials(timeout_s: float = 3.0) -> list[str]:
    """Serials of every GoPro advertising its wired HTTP service over mDNS."""
    names: set[str] = set()

    class Listener(zeroconf.ServiceListener):
        def add_service(self, zc: Any, type_: str, name: str) -> None:
            names.add(name)

        def update_service(self, *_: Any) -> None:
            pass

        def remove_service(self, *_: Any) -> None:
            pass

    async with zeroconf.asyncio.AsyncZeroconf(unicast=True) as azc:
        browser = zeroconf.asyncio.AsyncServiceBrowser(
            azc.zeroconf, MDNS_SERVICE, listener=Listener()
        )
        await asyncio.sleep(timeout_s)
        await browser.async_cancel()
    return sorted(name.split(".")[0] for name in names)


def _check(response: Any) -> None:
    if not response.ok:
        raise RuntimeError(f"{response.identifier} failed: {response.status}")


# The clock command takes whole seconds, so it is sent just after a second boundary.
CLOCK_LEAD_S = 0.02
# An answer slower than this means the clock may be late: the command is sent again.
CLOCK_MAX_RTT_S = 0.150
# A command sent later than this after the second boundary would set the clock
# that much late, so it is not sent; the next second is used instead.
CLOCK_MAX_LEAD_S = 0.150
CLOCK_MAX_ATTEMPTS = 3
# A camera that is briefly busy (e.g. just after its preview stopped) refuses the
# shutter with an error. The start is tried this many times, this far apart.
SHUTTER_ATTEMPTS = 3
SHUTTER_RETRY_DELAY_S = 0.5


def delay_to_next_second(now: float) -> float:
    """Seconds from `now` (epoch time) to CLOCK_LEAD_S past the next whole second."""
    return math.floor(now) + 1 + CLOCK_LEAD_S - now


async def _wait(seconds: float) -> None:
    await asyncio.sleep(seconds)


class GoProCamera:
    """One wired GoPro. Only touch it from the controller's event loop."""

    def __init__(self, spec: CameraSpec) -> None:
        self.spec = spec
        self.catalog: ModeCatalog = spec.model.build_catalog()
        self.recording = False
        self.preview_wanted = spec.preview
        self._preview_on = False
        self._gopro: WiredGoPro | None = None
        self._backend: GoProBackend | None = None
        self._media_before: set[str] = set()
        self._keep_alive_task: asyncio.Task | None = None
        # The clock setting of the current session (None: not set).
        self.clock: ClockSync | None = None
        # Called (on the camera's loop) once the keep-alive keeps failing; again
        # only after it has succeeded in between.
        self.on_connection_lost: Callable[[str], None] | None = None

    @property
    def gopro(self) -> WiredGoPro:
        assert self._gopro is not None, f"{self.spec.label} is not connected"
        return self._gopro

    @property
    def connected(self) -> bool:
        return self._gopro is not None

    @property
    def serial(self) -> str:
        return self.gopro.identifier

    async def connect(self, mode: VideoMode | None, serial: str | None = None) -> str:
        """Open the camera, check its model, select video, apply `mode` (None:
        keep the camera's own) and start the preview if wanted. Returns the
        serial number.

        Raises:
            RuntimeError: the camera reports a model other than the configured one.
        """
        gopro = WiredGoPro(serial or self.spec.serial)
        await gopro.open(timeout=10, retries=3)
        self._gopro = gopro
        await self._check_model()
        # A previous session may have left the preview running, which blocks
        # setting changes.
        await self._stop_preview()
        await self._sync_clock()
        await self._set_beeps()
        await self._set_anti_flicker()
        _check(
            await gopro.http_command.load_preset_group(
                group=proto.EnumPresetGroup.PRESET_GROUP_ID_VIDEO
            )
        )
        self._backend = GoProBackend(gopro, self.spec.model, self.catalog)
        if mode is not None:
            await self._backend.apply_mode(mode)
        if self.preview_wanted:
            await self._start_preview()
        self._keep_alive_task = asyncio.get_running_loop().create_task(
            self._keep_alive()
        )
        # get_camera_name is not supported by HERO10 firmware (404)
        return gopro.identifier

    async def set_mode(self, mode: VideoMode) -> None:
        """Change the recording mode, stopping the preview around it."""
        await self._stop_preview()
        try:
            assert self._backend is not None, "connect() must run before set_mode()"
            await self._backend.apply_mode(mode)
        finally:
            if self.preview_wanted:
                await self._start_preview()

    async def set_preview(self, enabled: bool) -> None:
        """Turn the preview on or off. While a recording pauses the preview, the
        choice takes effect when the recording stops."""
        self.preview_wanted = enabled
        if self.recording and self.spec.pauses_preview:
            return
        if enabled and not self._preview_on:
            await self._start_preview()
        elif not enabled:
            await self._stop_preview()

    async def start_shutter(self) -> ShutterTimes:
        """Start recording; pauses the preview first if the spec says so."""
        self._media_before = await self._media_filenames()
        if self.spec.pauses_preview:
            await self._stop_preview()
        try:
            for attempt in range(1, SHUTTER_ATTEMPTS + 1):
                sent = time.monotonic()
                response = await self.gopro.http_command.set_shutter(
                    shutter=constants.Toggle.ENABLE
                )
                ok = time.monotonic()
                if response.ok or attempt == SHUTTER_ATTEMPTS:
                    _check(response)
                    break
                # Refused, not lost: the camera answered. Times come from the
                # attempt that succeeds, so the take's timing stays right.
                logger.warning(
                    "%s refused the start (%s); trying again",
                    self.spec.label,
                    response.status,
                )
                await _wait(SHUTTER_RETRY_DELAY_S)
        except Exception:
            if self.preview_wanted and not self._preview_on:
                await self._start_preview()
            raise
        self.recording = True
        return ShutterTimes(sent, ok)

    async def stop_shutter(self) -> tuple[ShutterTimes, list[str]]:
        """Stop recording and resume the preview. Returns the stop timing and the
        new media files on the camera (long recordings are split into chapters)."""
        sent = time.monotonic()
        _check(
            await self.gopro.http_command.set_shutter(shutter=constants.Toggle.DISABLE)
        )
        ok = time.monotonic()
        self.recording = False
        # Waits internally until the camera has finished encoding the file.
        new_files = sorted((await self._media_filenames()) - self._media_before)
        if self.preview_wanted and not self._preview_on:
            await self._start_preview()
        return ShutterTimes(sent, ok), new_files

    async def download(self, camera_file: str, local_file: Path) -> None:
        _check(
            await self.gopro.http_command.download_file(
                camera_file=camera_file, local_file=local_file
            )
        )

    async def close(self) -> None:
        """Stop the keep-alive, any recording and the preview, then disconnect."""
        if self._keep_alive_task is not None:
            self._keep_alive_task.cancel()
        if self._gopro is None:
            return
        try:
            if self.recording:
                await self.gopro.http_command.set_shutter(
                    shutter=constants.Toggle.DISABLE
                )
            await self._stop_preview()
            await self.gopro.close()
        except Exception:  # pylint: disable=broad-except
            logger.exception("Error while closing %s", self.spec.label)

    async def _stop_preview(self) -> None:
        # Not checked: the camera returns an error if no stream is running.
        await self.gopro.http_command.set_preview_stream(mode=constants.Toggle.DISABLE)
        self._preview_on = False

    async def _start_preview(self) -> None:
        # Starting while a stream is running fails, so callers stop it first.
        _check(
            await self.gopro.http_command.set_preview_stream(
                mode=constants.Toggle.ENABLE, port=self.spec.port
            )
        )
        self._preview_on = True

    async def _check_model(self) -> None:
        """Refuse a camera whose reported model differs from the configured one.

        Cameras that cannot report it (the HERO10 answers 404) are trusted.
        """
        try:
            response = await self.gopro.http_command.get_camera_info()
            reported = response.data.model_name if response.ok else None
        except Exception:  # pylint: disable=broad-except
            reported = None
        if not reported:
            logger.debug(
                "%s cannot report its model; trusting %s",
                self.spec.label,
                self.spec.model.display_name,
            )
            return
        if not self.spec.model.matches_reported(reported):
            raise RuntimeError(
                f"{self.spec.role}_camera.model is {self.spec.model.name} but the "
                f"camera on {self.gopro.identifier} is a {reported}"
            )

    async def _sync_clock(self) -> ClockSync | None:
        """Set the camera clock from the host, at a whole second, so the clocks of
        both cameras agree to about the time the camera takes to answer. An answer
        slower than CLOCK_MAX_RTT_S is sent again at the next second, up to
        CLOCK_MAX_ATTEMPTS times. Best effort: a failure is only logged. The result
        is kept in `self.clock`."""
        sync: ClockSync | None = None
        for attempt in range(1, CLOCK_MAX_ATTEMPTS + 1):
            await _wait(delay_to_next_second(time.time()))
            now_epoch = time.time()
            lead = now_epoch - math.floor(now_epoch)
            if lead > CLOCK_MAX_LEAD_S:
                logger.info(
                    "Clock command for %s woke %.0f ms late; using the next second",
                    self.spec.label,
                    lead * 1000,
                )
                continue
            sent = datetime.now().astimezone()
            offset = sent.utcoffset()
            started = time.monotonic()
            try:
                _check(
                    await self.gopro.http_command.set_date_time(
                        date_time=sent.replace(tzinfo=None, microsecond=0),
                        tz_offset=int(offset.total_seconds() // 60) if offset else 0,
                        is_dst=bool(time.localtime().tm_isdst > 0),
                    )
                )
            except Exception:  # pylint: disable=broad-except
                logger.warning("Could not set the clock of %s", self.spec.label)
                self.clock = None
                return None
            rtt = time.monotonic() - started
            sync = ClockSync(
                set_at=sent.isoformat(timespec="milliseconds"),
                rtt_ms=round(rtt * 1000, 1),
                lead_ms=round(lead * 1000, 1),
                attempts=attempt,
                ok=rtt <= CLOCK_MAX_RTT_S,
            )
            if sync.ok:
                break
            logger.info(
                "Clock answer from %s took %.0f ms; setting it again",
                self.spec.label,
                rtt * 1000,
            )
        self.clock = sync
        return sync

    async def _set_beeps(self) -> None:
        """Set the beep volume the spec asks for. Best effort: a failure is only
        logged, so it never stops the camera from connecting."""
        level, setting = self.spec.beeps, self.spec.model.beeps
        if level is None:
            return
        if setting is None:
            logger.warning(
                "The %s has no beep setting; %s beeps left as they are",
                self.spec.model.display_name,
                self.spec.label,
            )
            return
        used, option = setting.option_for(level)
        if used != level:
            logger.warning(
                "The %s cannot set its beeps to %s; using %s for the %s",
                self.spec.model.display_name,
                level,
                used,
                self.spec.label,
            )
        if await self._setting_value(setting.setting_id) == option:
            # The camera already has this volume. Writing the same value again is
            # refused with an error on the HERO10, which logged a warning at every
            # connect; the volume is already right, so nothing is sent.
            logger.info("%s beeps: %s (already set)", self.spec.label, used)
            return
        try:
            _check(await HttpSetting(self.gopro, setting.setting_id).set(option))
        except Exception:  # pylint: disable=broad-except
            logger.warning(
                "Could not set the beeps of %s", self.spec.label, exc_info=True
            )
        else:
            logger.info("%s beeps: %s", self.spec.label, used)

    async def _set_anti_flicker(self) -> None:
        """Set the anti-flicker frequency the spec asks for. Best effort, like
        the beeps: a failure is only logged."""
        frequency = self.spec.anti_flicker
        if frequency is None:
            return
        option = ANTI_FLICKER_OPTIONS[frequency]
        if await self._setting_value(ANTI_FLICKER_SETTING) == option:
            logger.info("%s anti-flicker: %s (already set)", self.spec.label, frequency)
            return
        try:
            _check(await HttpSetting(self.gopro, ANTI_FLICKER_SETTING).set(option))
        except Exception:  # pylint: disable=broad-except
            logger.warning(
                "Could not set the anti-flicker of %s", self.spec.label, exc_info=True
            )
        else:
            logger.info("%s anti-flicker: %s", self.spec.label, frequency)

    async def _setting_value(self, setting_id: int) -> Any:
        """The current value of a camera setting, or None if it cannot be read."""
        try:
            state = (await self.gopro.http_command.get_camera_state()).data
            return state.get(setting_id)
        except Exception:  # pylint: disable=broad-except
            return None

    async def _media_filenames(self) -> set[str]:
        return {
            item.filename
            for item in (await self.gopro.http_command.get_media_list()).data.files
        }

    async def _keep_alive(self) -> None:
        failures = 0
        while True:
            await asyncio.sleep(KEEP_ALIVE_PERIOD_S)
            # Commands block while encoding, and the camera stays awake while
            # recording anyway.
            if self.recording:
                continue
            try:
                _check(await self.gopro.http_command.set_keep_alive())
            except Exception as e:  # pylint: disable=broad-except
                failures += 1
                logger.warning(
                    "Keep alive of %s failed", self.spec.label, exc_info=True
                )
                if failures == KEEP_ALIVE_FAILURES_LOST and self.on_connection_lost:
                    self.on_connection_lost(f"no answer from the camera ({e})")
            else:
                failures = 0
