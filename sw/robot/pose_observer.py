"""Replaceable GPU pose-observation adapter.

The model is deliberately supplied by deployment configuration.  This module
does not select or download weights and is not used after a shot is prepared.
"""

from __future__ import annotations

from typing import Any

import numpy as np

from sw.robot.target_aware import LandmarkObservation, PersonObservation

COCO_KEYPOINTS = (
    "nose",
    "left_eye",
    "right_eye",
    "left_ear",
    "right_ear",
    "left_shoulder",
    "right_shoulder",
    "left_elbow",
    "right_elbow",
    "left_wrist",
    "right_wrist",
    "left_hip",
    "right_hip",
    "left_knee",
    "right_knee",
    "left_ankle",
    "right_ankle",
)


def _mean_landmark(
    name: str, indices: tuple[int, ...], pixels: np.ndarray, confidence: np.ndarray
) -> LandmarkObservation | None:
    valid = [index for index in indices if confidence[index] > 0]
    if not valid:
        return None
    return LandmarkObservation(
        name,
        np.mean(pixels[valid], axis=0),
        float(np.mean(confidence[valid])),
    )


def landmarks_from_keypoints(
    pixels: np.ndarray, confidence: np.ndarray, *, threshold: float = 0.0
) -> tuple[LandmarkObservation, ...]:
    """Convert one COCO-17 keypoint result to stable application landmarks."""

    pixels = np.asarray(pixels, dtype=float)
    confidence = np.asarray(confidence, dtype=float)
    if pixels.shape != (17, 2) or confidence.shape != (17,):
        raise ValueError("COCO keypoints must have shapes (17,2) and (17,)")
    if not np.isfinite(pixels).all() or not np.isfinite(confidence).all():
        raise ValueError("keypoints must be finite")
    confidence = np.where(confidence >= threshold, confidence, 0.0)
    landmarks: list[LandmarkObservation] = []
    for name, index in (("nose", 0), ("left_eye", 1), ("right_eye", 2)):
        if confidence[index] > 0:
            landmarks.append(
                LandmarkObservation(name, pixels[index], confidence[index])
            )
    for name, indices in (
        ("shoulders", (5, 6)),
        ("hips", (11, 12)),
    ):
        landmark = _mean_landmark(name, indices, pixels, confidence)
        if landmark is not None:
            landmarks.append(landmark)
    return tuple(landmarks)


class UltralyticsPoseObserver:
    """YOLO pose inference with optional persistent tracking IDs."""

    def __init__(
        self,
        model_path: str,
        *,
        device: str | int | None = None,
        confidence: float = 0.5,
    ) -> None:
        from ultralytics import YOLO

        if not 0 <= confidence <= 1:
            raise ValueError("confidence must be in [0, 1]")
        self._model = YOLO(model_path)
        self._device = device
        self._confidence = confidence

    def observe(
        self, frame: np.ndarray, timestamp: float
    ) -> tuple[PersonObservation, ...]:
        """Infer one frame; callers aggregate a burst before planning."""

        results = self._model.track(
            frame,
            persist=True,
            verbose=False,
            conf=self._confidence,
            device=self._device,
        )
        if not results:
            return ()
        result = results[0]
        if result.keypoints is None:
            return ()
        pixels = result.keypoints.xy.cpu().numpy()
        scores = result.keypoints.conf
        if scores is None:
            scores = np.ones(pixels.shape[:2], dtype=float)
        else:
            scores = scores.cpu().numpy()
        ids: Any = None if result.boxes.id is None else result.boxes.id.cpu().numpy()
        observations: list[PersonObservation] = []
        for index, (person_pixels, person_scores) in enumerate(
            zip(pixels, scores, strict=True)
        ):
            landmarks = landmarks_from_keypoints(
                person_pixels, person_scores, threshold=self._confidence
            )
            if not landmarks:
                continue
            person_id = str(int(ids[index])) if ids is not None else f"frame-{index}"
            observations.append(PersonObservation(person_id, landmarks, timestamp))
        return tuple(observations)
