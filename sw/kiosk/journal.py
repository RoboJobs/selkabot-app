"""Append-only survey journal: one JSON line per customer event, fsynced at once.

The survey answers are the most valuable data of an event, so they are written
the moment they happen and never rewritten:

- One file per local day: `<data_dir>/journal/YYYY-MM-DD.jsonl`, mode 600
  (it holds contact details).
- Each line is written with one `write`, then flushed and `os.fsync`ed. A
  crash or power cut loses at most the line being written.
- A line torn by a crash (no trailing newline) is closed with a newline before
  the next append, so it never corrupts the next line, and readers skip it.
- A failed write keeps the line in memory and retries it before the next one,
  so nothing is dropped while the disk is unavailable.

This module imports nothing from the camera, robot or upload code: a failure
there can never stop the journal.
"""

from __future__ import annotations

import json
import logging
import os
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

DEFAULT_DATA_DIR = Path.home() / "selkabot_data" / "kiosk"
JOURNAL_DIR = "journal"
FILE_MODE = 0o600


def _now() -> datetime:
    return datetime.now().astimezone()


def journal_dir(data_dir: Path) -> Path:
    return data_dir / JOURNAL_DIR


@dataclass
class Journal:
    """Writes journal lines. Call from one thread only (the Tk thread)."""

    data_dir: Path
    clock: Callable[[], datetime] = _now
    run: str = ""  # Identifies this app run; set from the clock when empty
    _seq: int = 0
    _unwritten: list[tuple[Path, str]] = field(default_factory=list)
    last_error: str | None = None

    def __post_init__(self) -> None:
        if not self.run:
            self.run = self.clock().isoformat(timespec="seconds")

    @property
    def ok(self) -> bool:
        """False while some line could not be written yet."""
        return not self._unwritten

    def path_for(self, when: datetime) -> Path:
        return journal_dir(self.data_dir) / f"{when.strftime('%Y-%m-%d')}.jsonl"

    def append(self, session: str | None, ev: str, **fields: Any) -> bool:
        """Write one event line. True if it, and every earlier line, is on disk."""
        when = self.clock()
        self._seq += 1
        line = {
            "seq": self._seq,
            "run": self.run,
            "t": when.isoformat(timespec="milliseconds"),
            "session": session,
            "ev": ev,
            **fields,
        }
        text = json.dumps(line, ensure_ascii=False, default=str) + "\n"
        self._unwritten.append((self.path_for(when), text))
        return self.flush()

    def flush(self) -> bool:
        """Write the lines kept after earlier failures, oldest first."""
        while self._unwritten:
            path, text = self._unwritten[0]
            try:
                _append_line(path, text)
            except OSError as e:
                # One retry: a transient error (e.g. a full buffer) often clears.
                try:
                    _append_line(path, text)
                except OSError:
                    self.last_error = f"{path}: {e}"
                    logger.error("Survey journal write failed: %s", self.last_error)
                    return False
            self._unwritten.pop(0)
        self.last_error = None
        return True


def _append_line(path: Path, text: str) -> None:
    """Append `text` (one line ending in a newline) to `path` and fsync it."""
    new_file = not path.exists()
    if new_file:
        path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_APPEND, FILE_MODE)
    try:
        data = text.encode("utf-8")
        size = os.fstat(fd).st_size
        if size and os.pread(fd, 1, size - 1) != b"\n":
            data = b"\n" + data  # close a line torn by a crash
        os.write(fd, data)
        os.fsync(fd)
    finally:
        os.close(fd)
    if new_file:
        _fsync_dir(path.parent)


def _fsync_dir(directory: Path) -> None:
    """Make a new directory entry durable (best effort; not all systems allow it)."""
    try:
        fd = os.open(directory, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


# Reading ---------------------------------------------------------------------


def read_lines(path: Path) -> list[dict[str, Any]]:
    """Every valid line of one journal file. Torn or garbled lines are skipped."""
    lines: list[dict[str, Any]] = []
    with path.open(encoding="utf-8", errors="replace") as f:
        for number, raw in enumerate(f, start=1):
            raw = raw.strip()
            if not raw:
                continue
            try:
                value = json.loads(raw)
            except json.JSONDecodeError:
                logger.warning("Skipping unreadable line %d of %s", number, path)
                continue
            if isinstance(value, dict):
                lines.append(value)
    return lines


def journal_files(data_dirs: Iterable[Path]) -> list[Path]:
    files: list[Path] = []
    for data_dir in data_dirs:
        files.extend(sorted(journal_dir(data_dir).glob("*.jsonl")))
    return files


def read_all(data_dirs: Iterable[Path]) -> list[dict[str, Any]]:
    """All lines of every journal in `data_dirs`, in time order, without duplicates
    (the same line found in two copies of a journal counts once)."""
    seen: set[tuple[Any, Any]] = set()
    lines: list[dict[str, Any]] = []
    for path in journal_files(data_dirs):
        for line in read_lines(path):
            key = (line.get("run"), line.get("seq"))
            if key in seen:
                continue
            seen.add(key)
            lines.append(line)
    lines.sort(key=lambda line: (str(line.get("t", "")), line.get("seq", 0)))
    return lines


def rebuild_sessions(lines: Iterable[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """One record per session, folded from its lines.

    A `session_closed` line carries the full record and wins; the other lines
    rebuild a session that never closed (e.g. the app was killed mid-survey).
    """
    sessions: dict[str, dict[str, Any]] = {}
    for line in lines:
        sid = line.get("session")
        if not sid:
            continue
        rec = sessions.setdefault(
            sid,
            {
                "session": sid,
                "started": line.get("t"),
                "outcome": "open",
                "answers": {},
                "screens": [],
            },
        )
        rec["last_event"] = line.get("t")
        ev = line.get("ev")
        if ev == "session_opened":
            for key in ("stamp", "motion", "kind"):
                if key in line:
                    rec[key] = line[key]
            rec["started"] = line.get("t")
        elif ev == "screen":
            rec["screens"].append({"screen": line.get("screen"), "t": line.get("t")})
        elif ev == "terms_answered":
            rec["consent"] = line.get("consent")
            rec["terms_version"] = line.get("terms_version")
            rec["terms_accepted"] = line.get("accepted")
            if line.get("language"):
                rec["language"] = line["language"]
        elif ev == "answer":
            rec["answers"][line.get("q")] = line.get("value")
            rec["answers"].update(line.get("extra") or {})
        elif ev == "contact":
            rec["contact"] = line.get("contact")
            rec["contact_consent"] = line.get("consent")
        elif ev == "language":
            rec["language"] = line.get("language")
        elif ev == "video":
            rec.setdefault("clip_keys", []).append(line.get("key"))
            rec["url"] = line.get("url")
        elif ev == "no_video":
            rec["no_video"] = line.get("reason")
        elif ev == "qr_shown":
            rec["qr_shown"] = line.get("t")
        elif ev == "session_closed":
            screens = rec["screens"]
            rec.update(line.get("record") or {})
            rec["screens"] = screens
            rec["outcome"] = line.get("outcome", rec.get("outcome"))
            rec["closed"] = line.get("t")
    return sessions
