"""Scoped, optional project preparation before either Shotcut renderer starts.

The normal app path has no transform. An experiment can supply one in its
post-processing thread without monkeypatching camera or renderer functions.
Failures preserve the original project so optional effects cannot lose an edit.
"""

import logging
import os
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from xml.etree import ElementTree as ET

ProjectTransform = Callable[[Path, str], str]
_transform: ContextVar[ProjectTransform | None] = ContextVar(
    "shotcut_transform", default=None
)
logger = logging.getLogger(__name__)


@contextmanager
def project_transform(transform: ProjectTransform) -> Iterator[None]:
    token = _transform.set(transform)
    try:
        yield
    finally:
        _transform.reset(token)


def prepare_project(path: Path) -> None:
    transform = _transform.get()
    if transform is None:
        return
    temporary = path.with_name(path.name + ".prepared.tmp")
    try:
        original = path.read_text(encoding="utf-8")
        # Do not recursively transform projects rendered by the preparation itself.
        token = _transform.set(None)
        try:
            modified = transform(path, original)
        finally:
            _transform.reset(token)
        if modified == original:
            return
        before, after = ET.fromstring(original), ET.fromstring(modified)
        for selector in ("profile", "tractor[@id='tractor0']"):
            a, b = before.find(selector), after.find(selector)
            if a is None or b is None or a.attrib != b.attrib:
                raise ValueError(
                    "project preparation must preserve profile and duration"
                )
        temporary.write_text(modified, encoding="utf-8")
        os.replace(temporary, path)
    except Exception:
        logger.exception(
            "Optional Shotcut project preparation failed; keeping base edit"
        )
    finally:
        temporary.unlink(missing_ok=True)
