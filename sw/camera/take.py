"""One recording ("take") across the rig's cameras, and its manifest.

The manifest, `<clip_dir>/<stamp>_take.json`, is the only handoff from recording
to the renderer. It is a versioned contract; see
docs/design/feature/double-camera-recording.md, section "Take manifest".

Roles are "fpv" (the camera on the robot, the reference) and "tpv" (the
optional camera on a tripod). In memory, shutter times are time.monotonic()
values; in the file they are seconds relative to the FPV start answer.

Source data (shutter times, preroll_keep_s, files, errors) is stored as is.
Everything under "sync" is derived and recomputed on every save: tpv_trim_s
always follows from the final TPV offset and preroll_keep_s.
"""

from __future__ import annotations

import enum
import json
import logging
import os
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from sw.camera.clip_time import ClipTime, ClockSync, timecode_offset_s

SCHEMA = "selkabot.take"
VERSION = 1
FPV = "fpv"
TPV = "tpv"
ROLES = (FPV, TPV)
SYNC_SHUTTER_TIMES = "shutter_times"
# The TPV offset from the cameras' clock timecodes (see clip_time.py).
SYNC_TIMECODE = "timecode"
# How far a timecode offset may lie outside the shutter-time window and still be
# trusted. The window is the answer times of the two start commands. Set to the
# 0.1 s accuracy target: a wider margin lets through errors larger than the target.
# On the 2026-12-10 takes, every good offset lies inside the window, and the take
# with a 0.66 s clock error lies 0.17 s outside it, so it is rejected at 0.1 s.
TIMECODE_MARGIN_S = 0.1
DEFAULT_PREROLL_KEEP_S = 2.5
PREROLL_KEEP_RANGE_S = (0.0, 10.0)

logger = logging.getLogger(__name__)


def clip_base(stamp: str, role: str, camera_file: str) -> str:
    """Local file name stem for one camera file of a take, e.g.
    "20261209_152951_fpv_GX010123". Originals add "_original.mp4", the
    watermarked FPV copy "_watermarked.mp4"."""
    return f"{stamp}_{role}_{Path(camera_file).stem}"


def is_role_file(name: str, role: str) -> bool:
    """True if a local file name belongs to `role` (has its "_<role>_" marker)."""
    return f"_{role}_" in name


class Outcome(enum.Enum):
    RECORDED = "recorded"  # start confirmed by the camera
    FAILED = "failed"  # start or connection definitely failed
    UNKNOWN = "unknown"  # no answer in time: the camera may or may not have recorded
    NOT_STARTED = "not_started"


class Status(enum.Enum):
    DOWNLOADING = "downloading"
    COMPLETE = "complete"  # every camera that recorded is complete
    INCOMPLETE = "incomplete"


@dataclass(frozen=True)
class ShutterTimes:
    """time.monotonic() just before a shutter command was sent and just after the
    camera answered it. The camera acted somewhere in between."""

    sent: float
    ok: float

    @property
    def mid(self) -> float:
        return (self.sent + self.ok) / 2

    def shifted(self, origin: float) -> ShutterTimes:
        return ShutterTimes(self.sent - origin, self.ok - origin)


@dataclass
class TakeFile:
    """One media file the camera wrote for this take (long takes have chapters)."""

    camera_file: str
    local_file: Path | None = None
    downloaded: bool = False


@dataclass
class CameraTake:
    """What one camera did in a take. Errors are kept per operation."""

    role: str
    model: str
    label: str
    serial: str | None = None
    outcome: Outcome = Outcome.NOT_STARTED
    preroll: bool = False  # started by "Pre-roll start"
    start: ShutterTimes | None = None
    stop: ShutterTimes | None = None
    start_error: str | None = None
    stop_error: str | None = None
    download_error: str | None = None
    files: list[TakeFile] = field(default_factory=list)
    # How this camera's clock was set this session, and the start time of its
    # first clip from the clip's timecode (None until read).
    clock: ClockSync | None = None
    timecode: ClipTime | None = None

    @property
    def complete(self) -> bool:
        """Confirmed stop and every file downloaded."""
        return (
            self.outcome is Outcome.RECORDED
            and self.stop is not None
            and bool(self.files)
            and all(f.downloaded for f in self.files)
        )

    @property
    def local_files(self) -> list[Path]:
        return [f.local_file for f in self.files if f.local_file and f.downloaded]


@dataclass
class Take:
    """A recording across the rig's cameras. FPV is the reference camera."""

    stamp: str  # prefixes every local file of the take, e.g. "20261209_152951"
    started_at: str  # ISO wall clock of the first start (pre-roll or Start)
    clip_dir: Path
    preroll_keep_s: float
    cameras: dict[str, CameraTake]
    status: Status = Status.DOWNLOADING
    motion: str | None = None
    motion_offset_s: float | None = None  # robot motion start within the FPV clip
    # What the robot played and how it ended (ROS backend; has its own "version").
    execution: dict[str, Any] | None = None
    # A refined TPV offset (e.g. from audio) replaces the shutter-time estimate.
    sync_method: str = SYNC_SHUTTER_TIMES
    sync_offset_s: float | None = None
    # Camera parts still downloading (not serialized); the final status is set
    # once this is empty. See TakeRecorder.
    pending: set[str] = field(default_factory=set, compare=False, repr=False)

    reference = FPV

    @property
    def fpv(self) -> CameraTake:
        return self.cameras[FPV]

    @property
    def tpv(self) -> CameraTake | None:
        return self.cameras.get(TPV)

    @property
    def manifest_path(self) -> Path:
        return self.clip_dir / f"{self.stamp}_take.json"

    # Derived sync values ------------------------------------------------------

    def tpv_offset_window_s(self) -> tuple[float, float] | None:
        """Host-side bounds on how many seconds the TPV clip starts before the FPV
        clip (positive: TPV started first). None without both starts."""
        tpv = self.tpv
        ref, other = self.fpv.start, tpv.start if tpv else None
        if ref is None or other is None:
            return None
        return ref.sent - other.ok, ref.ok - other.sent

    def tpv_offset_s(self) -> float | None:
        """Final TPV offset: the refined one if set, otherwise the middle of the
        shutter window. Camera-side latency is not covered; it is similar for
        two GoPros, so it mostly cancels."""
        if self.sync_method != SYNC_SHUTTER_TIMES and self.sync_offset_s is not None:
            return self.sync_offset_s
        tpv = self.tpv
        ref, other = self.fpv.start, tpv.start if tpv else None
        if ref is None or other is None:
            return None
        return ref.mid - other.mid

    def timecode_offset_s(self) -> float | None:
        """Seconds the TPV clip starts before the FPV clip, from the two clips'
        timecodes. None unless both clips have one."""
        tpv = self.tpv
        if tpv is None or self.fpv.timecode is None or tpv.timecode is None:
            return None
        return timecode_offset_s(tpv.timecode, self.fpv.timecode)

    def timecode_usable(self) -> bool:
        """Whether the timecode offset may line up the clips: both clocks were set
        and answered in time, and the offset lies within the shutter-time window
        widened by TIMECODE_MARGIN_S. Anything else means the video is FPV-only."""
        tpv = self.tpv
        offset = self.timecode_offset_s()
        window = self.tpv_offset_window_s()
        if tpv is None or offset is None or window is None:
            return False
        clocks_ok = bool(
            self.fpv.clock and self.fpv.clock.ok and tpv.clock and tpv.clock.ok
        )
        low, high = window
        return (
            clocks_ok and low - TIMECODE_MARGIN_S <= offset <= high + TIMECODE_MARGIN_S
        )

    def apply_timecode_sync(self) -> None:
        """Use the timecode offset as the refined TPV offset when it is usable; the
        shutter-time estimate stays in the manifest either way, for diagnosis."""
        if self.timecode_usable():
            self.sync_method = SYNC_TIMECODE
            self.sync_offset_s = self.timecode_offset_s()
        elif self.sync_method == SYNC_TIMECODE:
            self.sync_method = SYNC_SHUTTER_TIMES
            self.sync_offset_s = None

    def tpv_trim_s(self) -> float | None:
        """Seconds to cut from the start of the TPV clip so exactly
        preroll_keep_s of it remains before the FPV start."""
        offset = self.tpv_offset_s()
        if offset is None:
            return None
        return max(0.0, offset - self.preroll_keep_s)

    def finish(self) -> None:
        """Set the final status once every download has ended."""
        recorded = [
            c for c in self.cameras.values() if c.outcome is not Outcome.NOT_STARTED
        ]
        ok = all(c.complete for c in recorded) and self.fpv.complete
        self.status = Status.COMPLETE if ok else Status.INCOMPLETE

    # Serialization ------------------------------------------------------------

    def to_dict(self) -> dict[str, Any]:
        """The manifest. Requires the FPV start, which every time is relative to."""
        if self.fpv.start is None:
            raise ValueError("a take manifest needs the FPV start time")
        origin = self.fpv.start.ok
        window = self.tpv_offset_window_s()
        offset = self.tpv_offset_s()
        trim = self.tpv_trim_s()
        return {
            "schema": SCHEMA,
            "version": VERSION,
            "stamp": self.stamp,
            "started_at": self.started_at,
            "status": self.status.value,
            "reference": self.reference,
            "motion": self.motion,
            "motion_offset_s": _round(self.motion_offset_s),
            **({} if self.execution is None else {"execution": self.execution}),
            "preroll_keep_s": self.preroll_keep_s,
            "cameras": {
                role: _camera_to_dict(cam, origin, self.clip_dir)
                for role, cam in self.cameras.items()
            },
            "sync": {
                "method": self.sync_method,
                "usable_for_cuts": self.sync_method != SYNC_SHUTTER_TIMES,
                "tpv_offset_s": _round(offset),
                "tpv_offset_window_s": (
                    None if window is None else [_round(w) for w in window]
                ),
                "tpv_trim_s": _round(trim),
                "checks": {
                    "shutter_offset_s": _round(
                        None if window is None else sum(window) / 2
                    ),
                    "timecode_offset_s": _round(self.timecode_offset_s()),
                    "timecode_margin_s": TIMECODE_MARGIN_S,
                    "timecode_usable": self.timecode_usable(),
                },
            },
        }

    @classmethod
    def from_dict(cls, data: Any, clip_dir: Path) -> Take:
        """Inverse of to_dict. Times come back relative to the FPV start answer.
        Unknown fields are ignored; derived "sync" values are recomputed, except a
        refined offset (method other than shutter_times), which is source data.

        Raises:
            ValueError: not a take manifest, an unsupported version, or a missing
                required field.
        """
        if not isinstance(data, dict) or data.get("schema") != SCHEMA:
            raise ValueError("not a take manifest")
        version = data.get("version")
        if not isinstance(version, int) or version > VERSION:
            raise ValueError(f"unsupported take manifest version {version!r}")
        try:
            cameras = {
                role: _camera_from_dict(role, raw, clip_dir)
                for role, raw in data["cameras"].items()
            }
            if FPV not in cameras:
                raise ValueError("take manifest has no fpv camera")
            sync = data.get("sync") or {}
            method = sync.get("method", SYNC_SHUTTER_TIMES)
            return cls(
                stamp=data["stamp"],
                started_at=data["started_at"],
                clip_dir=clip_dir,
                preroll_keep_s=float(data["preroll_keep_s"]),
                cameras=cameras,
                status=Status(data["status"]),
                motion=data.get("motion"),
                motion_offset_s=data.get("motion_offset_s"),
                execution=data.get("execution"),
                sync_method=method,
                sync_offset_s=(
                    None if method == SYNC_SHUTTER_TIMES else sync.get("tpv_offset_s")
                ),
            )
        except (KeyError, TypeError) as e:
            raise ValueError(f"invalid take manifest: missing or bad {e}") from e

    def write(self) -> Path:
        """Write the manifest atomically (temp file, fsync, rename) and return its
        path. A crash leaves the previous or the new version, never a torn file."""
        path = self.manifest_path
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        text = json.dumps(self.to_dict(), indent=2) + "\n"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
        return path


def read_take(path: Path) -> Take:
    """Load a manifest written by Take.write."""
    return Take.from_dict(json.loads(path.read_text(encoding="utf-8")), path.parent)


def _round(value: float | None) -> float | None:
    return None if value is None else round(value, 4)


def _times_to_dict(t: ShutterTimes | None, origin: float) -> dict[str, float] | None:
    if t is None:
        return None
    s = t.shifted(origin)
    return {"sent": round(s.sent, 4), "ok": round(s.ok, 4)}


def _times_from_dict(raw: Any) -> ShutterTimes | None:
    return None if raw is None else ShutterTimes(float(raw["sent"]), float(raw["ok"]))


def _relative(path: Path, base: Path) -> str:
    try:
        return path.relative_to(base).as_posix()
    except ValueError:
        return path.as_posix()


def _camera_to_dict(cam: CameraTake, origin: float, clip_dir: Path) -> dict[str, Any]:
    return {
        "model": cam.model,
        "label": cam.label,
        "serial": cam.serial,
        "outcome": cam.outcome.value,
        "preroll": cam.preroll,
        "start": _times_to_dict(cam.start, origin),
        "stop": _times_to_dict(cam.stop, origin),
        "start_error": cam.start_error,
        "stop_error": cam.stop_error,
        "download_error": cam.download_error,
        "clock": None if cam.clock is None else cam.clock.to_dict(),
        "timecode": None if cam.timecode is None else cam.timecode.to_dict(),
        "files": [
            {
                "camera_file": f.camera_file,
                "local_file": (
                    None if f.local_file is None else _relative(f.local_file, clip_dir)
                ),
                "downloaded": f.downloaded,
            }
            for f in cam.files
        ],
        "complete": cam.complete,
    }


def _camera_from_dict(role: str, raw: dict[str, Any], clip_dir: Path) -> CameraTake:
    return CameraTake(
        role=role,
        model=raw["model"],
        label=raw["label"],
        serial=raw.get("serial"),
        outcome=Outcome(raw["outcome"]),
        preroll=bool(raw.get("preroll", False)),
        start=_times_from_dict(raw.get("start")),
        stop=_times_from_dict(raw.get("stop")),
        start_error=raw.get("start_error"),
        stop_error=raw.get("stop_error"),
        download_error=raw.get("download_error"),
        clock=ClockSync.from_dict(raw.get("clock")),
        timecode=ClipTime.from_dict(raw.get("timecode")),
        files=[
            TakeFile(
                camera_file=f["camera_file"],
                local_file=None
                if f.get("local_file") is None
                else clip_dir / f["local_file"],
                downloaded=bool(f.get("downloaded", False)),
            )
            for f in raw.get("files", [])
        ],
    )


class TakeRecorder:
    """Holds the open take and writes its manifest.

    The single writer of the manifest: call it from one thread only (the Tk
    thread), and post results from camera threads to that thread first. A
    failed write is logged and never raised, so the manifest can never break
    the FPV recording flow.
    """

    def __init__(self) -> None:
        self.take: Take | None = None

    def begin(
        self,
        clip_dir: Path,
        preroll_keep_s: float,
        cameras: dict[str, CameraTake],
        now: datetime | None = None,
    ) -> Take:
        """Open a take; its stamp is the wall clock time of this first start.

        The FPV part is pending until `release(FPV)`; add others with `join`.
        """
        now = now or datetime.now().astimezone()
        self.take = Take(
            stamp=now.strftime("%Y%m%d_%H%M%S"),
            started_at=now.isoformat(timespec="seconds"),
            clip_dir=clip_dir,
            preroll_keep_s=preroll_keep_s,
            cameras=cameras,
            pending={FPV},
        )
        return self.take

    @staticmethod
    def join(take: Take, camera: CameraTake) -> None:
        """Add a camera to `take`; its part stays pending until released."""
        take.cameras[camera.role] = camera
        take.pending.add(camera.role)

    def discard(self) -> None:
        """Forget the open take without writing it (nothing was recorded)."""
        self.take = None

    def save(self, take: Take | None = None) -> Path | None:
        """Write `take`'s manifest (default: the open take); None (logged) if it
        cannot be written. With no part pending, the final status is set first,
        so a late result rewrites a finished take correctly."""
        take = take or self.take
        if take is None:
            return None
        if not take.pending:
            take.finish()
        take.apply_timecode_sync()
        try:
            return take.write()
        except (OSError, ValueError) as e:
            logger.warning("Take manifest not written: %s", e)
            return None

    def release(self, role: str = FPV, take: Take | None = None) -> Path | None:
        """Mark `role`'s part of `take` (default: the open take) as done and
        write the manifest. Releasing FPV also stops it being the open take, so
        the next Start begins a new one while the TPV part finishes."""
        take = take or self.take
        if take is None:
            return None
        take.pending.discard(role)
        if role == FPV and self.take is take:
            self.take = None
        return self.save(take)

    def close(self) -> Path | None:
        """Release the open take's FPV part (see `release`)."""
        return self.release(FPV)
