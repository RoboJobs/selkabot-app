import numpy as np
import pytest

from sw.robot.pose_observer import landmarks_from_keypoints


def test_coco_keypoints_produce_head_and_body_landmarks():
    pixels = np.arange(34, dtype=float).reshape(17, 2)
    confidence = np.ones(17)
    landmarks = landmarks_from_keypoints(pixels, confidence)
    names = {landmark.name for landmark in landmarks}
    assert {"nose", "left_eye", "right_eye", "shoulders", "hips"} <= names
    shoulders = next(item for item in landmarks if item.name == "shoulders")
    assert shoulders.pixel == pytest.approx(np.mean(pixels[[5, 6]], axis=0))


def test_low_confidence_keypoints_are_not_used():
    pixels = np.zeros((17, 2))
    confidence = np.zeros(17)
    assert landmarks_from_keypoints(pixels, confidence, threshold=0.5) == ()
