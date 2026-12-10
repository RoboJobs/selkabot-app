"""Per-take consent file: decides whether a take's video may be uploaded.

`<clip_dir>/<stamp>_consent.json` is written with status "pending" before the
shutter starts, and rewritten as "accepted" or "declined" when the customer
answers the terms. Only "accepted" allows an upload. A take with no consent
file (recorded before this feature, or with the customer screen off) uploads
as before. An unreadable file blocks the upload: when in doubt, keep it local.
"""

from __future__ import annotations

import json
import logging
import os
import re
import tempfile
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

SCHEMA = "selkabot.consent"
VERSION = 1
PENDING = "pending"
ACCEPTED = "accepted"
DECLINED = "declined"
STATUSES = (PENDING, ACCEPTED, DECLINED)

_STAMP = re.compile(r"^(\d{8}_\d{6})_")


def consent_path(clip_dir: Path, stamp: str) -> Path:
    return clip_dir / f"{stamp}_consent.json"


def stamp_of(name: str) -> str | None:
    """The take stamp a clip file name starts with, e.g. "20261211_143005"."""
    match = _STAMP.match(name)
    return match.group(1) if match else None


def write_consent(clip_dir: Path, stamp: str, status: str, **fields: Any) -> Path:
    """Write the consent file atomically (temp file, fsync, rename). Raises OSError."""
    if status not in STATUSES:
        raise ValueError(f"unknown consent status {status!r}")
    path = consent_path(clip_dir, stamp)
    clip_dir.mkdir(parents=True, exist_ok=True)
    data = {"schema": SCHEMA, "version": VERSION, "stamp": stamp, "status": status}
    data.update(fields)
    fd, tmp = tempfile.mkstemp(dir=clip_dir, prefix=f".{stamp}_consent.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2, default=str)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    return path


def read_consent(path: Path) -> dict[str, Any] | None:
    """The file's content; None if there is no file. Raises ValueError if unreadable."""
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except OSError as e:
        raise ValueError(f"cannot read {path}: {e}") from e
    try:
        data = json.loads(text)
    except json.JSONDecodeError as e:
        raise ValueError(f"{path} is not valid JSON: {e}") from e
    if not isinstance(data, dict):
        raise ValueError(f"{path} is not a JSON object")
    return data


def upload_allowed(video: Path, missing_ok: bool = True) -> bool:
    """True if the video at `video` may be uploaded (see the module docstring).

    With missing_ok=False (the live app with the customer screen on, where every
    take gets a consent file), a missing file blocks the upload too.
    """
    stamp = stamp_of(video.name)
    if stamp is None:
        return missing_ok
    try:
        data = read_consent(consent_path(video.parent, stamp))
    except ValueError as e:
        logger.warning("Not uploading %s: %s", video.name, e)
        return False
    if data is None:
        return missing_ok
    return data.get("status") == ACCEPTED
