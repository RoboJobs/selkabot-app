"""Find people's landmarks in preview frames.

``observe_burst`` runs a detector in its own thread, so a slow or hung GPU ends in
a clear timeout and never delays the recording. The detector is replaceable and
its weights are given and pinned by the deployment: nothing is downloaded.
Ultralytics is AGPL-3.0 or commercial; see docs/runbooks/ros-motion.md.
"""

from __future__ import annotations

import hashlib
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any, Protocol

import numpy as np

from sw.robot.target_aware import (
    FrameSnapshot,
    LandmarkObservation,
    ObservationError,
    PersonObservation,
)

# COCO-17 keypoints -> our landmarks; pairs give their middle and need both.
LANDMARKS = {"nose": (0,), "shoulders": (5, 6), "hips": (11, 12), "feet": (15, 16)}
EDGE = 2.0  # px: a box this close to the border is cut off


class PoseObserver(Protocol):
    def observe(
        self, image: np.ndarray, timestamp: float
    ) -> tuple[PersonObservation, ...]: ...


class FrameHub:
    """Hands the newest frame to any number of readers without taking it away."""

    def __init__(self, camera_id: str, mode: str, latency: float) -> None:
        self.camera_id, self.mode, self.latency = camera_id, mode, latency
        self._latest: FrameSnapshot | None = None
        self._arrived = threading.Condition()

    def publish(self, image: Any) -> None:
        with self._arrived:
            number = self._latest.sequence + 1 if self._latest else 1
            self._latest = FrameSnapshot(
                self.camera_id,
                number,
                time.monotonic(),
                self.latency,
                self.mode,
                image,
            )
            self._arrived.notify_all()

    def wait_newer(self, sequence: int, timeout: float) -> FrameSnapshot | None:
        """The newest frame after ``sequence``; frames in between are skipped."""
        with self._arrived:
            self._arrived.wait_for(
                lambda: self._latest is not None and self._latest.sequence > sequence,
                timeout,
            )
            latest = self._latest
        return latest if latest is not None and latest.sequence > sequence else None


def observe_burst(
    hub: FrameHub,
    observer: PoseObserver,
    *,
    mode: str,
    settled_at: float,
    frames: int = 8,
    timeout: float = 5.0,
    cancelled: Callable[[], bool] = lambda: False,
) -> tuple[list[PersonObservation], FrameSnapshot]:
    """Landmarks from ``frames`` new frames, and the last frame (for a preview)."""
    if hub.mode != mode:
        raise ObservationError(f"the camera is in mode {hub.mode}, not {mode}")
    found: list[PersonObservation] = []
    done: dict[str, Any] = {"frames": 0}
    stop = threading.Event()
    finished = threading.Event()

    def work() -> None:
        sequence = 0
        try:
            while not stop.is_set() and done["frames"] < frames:
                frame = hub.wait_newer(sequence, 0.1)
                if frame is None:
                    continue
                sequence = frame.sequence
                if frame.captured_after < settled_at:
                    continue  # may still show the moving camera
                people = observer.observe(frame.image, frame.captured_after)
                if not stop.is_set():
                    found.extend(people)
                    done["frames"] += 1
                    done["last"] = frame
        except Exception as exc:  # noqa: BLE001 - reported to the caller
            done["error"] = exc
        finally:
            finished.set()

    threading.Thread(target=work, name="pose-inference", daemon=True).start()
    end = time.monotonic() + timeout
    while not finished.wait(0.05):
        if cancelled() or time.monotonic() > end:
            stop.set()
            why = "cancelled" if cancelled() else f"only {done['frames']} of {frames}"
            raise ObservationError(f"no observation in {timeout:g} s ({why} frames)")
    if "error" in done:
        raise ObservationError(f"pose detection failed: {done['error']}")
    return found, done["last"]


def landmarks_from_keypoints(
    pixels: np.ndarray,
    confidence: np.ndarray,
    box: np.ndarray | None = None,
    *,
    threshold: float = 0.5,
) -> tuple[LandmarkObservation, ...]:
    """Landmarks of one COCO-17 detection. The top of the head is not a keypoint:
    it is the top of the person's box, unless the picture cuts it off."""
    pixels = np.asarray(pixels, dtype=float)
    confidence = np.asarray(confidence, dtype=float)
    if pixels.shape != (17, 2) or confidence.shape != (17,):
        raise ValueError("COCO keypoints must have shapes (17,2) and (17,)")
    if not np.isfinite(pixels).all() or not np.isfinite(confidence).all():
        raise ValueError("keypoints must be finite")
    out = []
    for name, indices in LANDMARKS.items():
        chosen = list(indices)
        score = float(confidence[chosen].min())
        if score >= threshold and score > 0:
            out.append(LandmarkObservation(name, pixels[chosen].mean(axis=0), score))
    if box is not None and out and out[0].name == "nose":
        left, top, right, _ = np.asarray(box, dtype=float)
        if top > EDGE and top < out[0].pixel[1]:
            head = np.array([np.clip(out[0].pixel[0], left, right), top])
            out.append(LandmarkObservation("head_top", head, out[0].confidence))
    return tuple(out)


class UltralyticsPoseObserver:
    """A YOLO pose model with tracking. ``sha256`` pins the weights file."""

    def __init__(
        self,
        weights: str | Path,
        sha256: str,
        *,
        device: str | int | None = None,
        confidence: float = 0.5,
    ) -> None:
        path = Path(weights)
        if not path.is_file():
            raise FileNotFoundError(f"pose weights not found: {path}")
        if hashlib.sha256(path.read_bytes()).hexdigest() != sha256.lower():
            raise ValueError(f"{path} is not the approved weights file")
        from ultralytics import YOLO

        self._model = YOLO(str(path))
        self._device, self._confidence = device, confidence

    def observe(
        self, image: np.ndarray, timestamp: float
    ) -> tuple[PersonObservation, ...]:
        result = self._model.track(
            image,
            persist=True,
            verbose=False,
            conf=self._confidence,
            device=self._device,
        )[0]
        if result.keypoints is None or result.keypoints.conf is None:
            return ()
        if result.boxes is None or result.boxes.id is None:
            return ()  # without a track, people cannot be told apart
        people = []
        for number, pixels, scores, box in zip(
            result.boxes.id.int().tolist(),
            result.keypoints.xy.cpu().numpy(),
            result.keypoints.conf.cpu().numpy(),
            result.boxes.xyxy.cpu().numpy(),
            strict=True,
        ):
            landmarks = landmarks_from_keypoints(
                pixels, scores, box, threshold=self._confidence
            )
            if landmarks:
                people.append(PersonObservation(str(number), landmarks, timestamp))
        return tuple(people)
