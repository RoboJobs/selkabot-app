import threading
import time

import numpy as np
import pytest

from sw.robot.framing import CameraView
from sw.robot.pose import level_rotation
from sw.robot.pose_observer import FrameHub, landmarks_from_keypoints, observe_burst
from sw.robot.target_aware import (
    LandmarkObservation,
    ObservationError,
    PersonObservation,
    StandingRegion,
    build_snapshot,
    displacement,
)

K = np.array([[1000.0, 0, 960], [0, 1000.0, 540], [0, 0, 1]])
VIEW = CameraView("preview", 1920, 1080, K, np.array([-0.1, 0.01, 0, 0, 0]))
CAMERA = np.array([0.3, 0.2, 0.4]), level_rotation(-90.0, -5.0)
REGION = StandingRegion([0, -3, 0], [0, 1, 0], 0.15, 1.0, -1.1, 1.5)


def seen(points, frame=0, person="7", jitter=0.0):
    """What a perfect detector reports for base-frame points in one frame."""
    rng = np.random.default_rng(frame)
    marks = []
    for name, point in points.items():
        uv = VIEW.project((np.array(point, float) - CAMERA[0]) @ CAMERA[1], 0.0)
        pixel = uv * [1920, 1080] + jitter * rng.standard_normal(2)
        marks.append(LandmarkObservation(name, pixel, 0.9))
    return PersonObservation(person, tuple(marks), 10.0 + 0.1 * frame)


def snapshot(observations, **options):
    options = {"settled_at": 10.0, "now": 11.0, "revision": "r"} | options
    return build_snapshot(observations, VIEW, *CAMERA, REGION, **options)


ANNA = {"nose": (0.4, -3, 0.3), "hips": (0.4, -3, -0.4)}


def test_landmarks_return_to_where_they_were_through_a_distorting_lens():
    people = snapshot([seen(ANNA, i) for i in range(6)]).people
    for name, point in ANNA.items():
        assert people[0].landmarks[name][0] == pytest.approx(point, abs=1e-4)


def test_radius_covers_a_person_anywhere_in_the_depth_band():
    for y in (-2.86, -3.14):
        true = {"nose": (0.4, y, 0.3)}
        person = snapshot([seen(true, i) for i in range(6)], movement=0.0).people[0]
        point, radius = person.landmarks["nose"]
        assert np.linalg.norm(point - true["nose"]) <= radius < 0.3


def test_one_wrong_detection_is_dropped_but_a_walking_person_is_refused():
    frames = [seen(ANNA, i, jitter=1.0) for i in range(8)]
    frames[3] = seen({"nose": (0.9, -3, 0.3), "hips": (0.9, -3, -0.4)}, 3)
    found = snapshot(frames).people[0].landmarks["nose"][0]
    assert found == pytest.approx(ANNA["nose"], abs=0.02)
    walking = [seen({"nose": (0.1 * i, -3, 0.3)}, i) for i in range(8)]
    with pytest.raises(ObservationError):
        snapshot(walking)


def test_stale_frames_and_frames_before_settling_are_refused():
    frames = [seen(ANNA, i) for i in range(6)]
    with pytest.raises(ObservationError, match="settled"):
        snapshot(frames, settled_at=20.0)
    with pytest.raises(ObservationError, match="old"):
        snapshot(frames, now=30.0)


def test_selection():
    ben = {"nose": (-0.4, -3, 0.5)}
    outside = {"nose": (-1.4, -3, 0.5)}
    frames = [
        seen(p, i, n)
        for i in range(6)
        for p, n in ((ANNA, "a"), (ben, "b"), (outside, "c"))
    ]
    assert snapshot(frames).ids == ("a", "b")
    assert snapshot(frames, select=["b"]).ids == ("b",)
    for select, reason in ((["z"], "not seen"), (["c"], "outside")):
        with pytest.raises(ObservationError, match=reason):
            snapshot(frames, select=select)


def test_people_near_the_robot_are_refused():
    close = StandingRegion([0, -3, 0], [0, 1, 0], 0.15, 1.0, -1.1, 3.0)
    with pytest.raises(ObservationError, match="too close"):
        build_snapshot(
            [seen(ANNA, i) for i in range(6)],
            VIEW,
            *CAMERA,
            close,
            settled_at=10.0,
            now=11.0,
            revision="r",
        )


def test_confirmation_matches_people_by_place_and_notices_changes():
    before = snapshot([seen(ANNA, i, "a") for i in range(6)])
    moved = {k: (x + 0.1, y, z) for k, (x, y, z) in ANNA.items()}
    after = snapshot([seen(moved, i, "other-id") for i in range(6)])
    assert displacement(before, after) == pytest.approx(0.1, abs=1e-3)
    head_only = snapshot([seen({"nose": ANNA["nose"]}, i, "a") for i in range(6)])
    with pytest.raises(ObservationError, match="hips"):
        displacement(before, head_only)
    ben = {"nose": (-0.4, -3, 0.5)}
    two = snapshot(
        [seen(p, i, n) for i in range(6) for p, n in ((ANNA, "a"), (ben, "b"))]
    )
    with pytest.raises(ObservationError, match="group"):
        displacement(before, two)


# -- detector output and the burst ------------------------------------------------


def test_keypoints_to_landmarks():
    pixels = np.arange(34, dtype=float).reshape(17, 2) + 100
    confidence = np.ones(17)
    confidence[16] = 0.1  # one ankle hidden
    box = np.array([90.0, 60.0, 200.0, 300.0])
    marks = {m.name: m for m in landmarks_from_keypoints(pixels, confidence, box)}
    assert set(marks) == {"nose", "shoulders", "hips", "head_top"}
    assert marks["head_top"].pixel[1] == 60
    box[1] = 0.0  # cut off by the picture
    marks = landmarks_from_keypoints(pixels, confidence, box)
    assert "head_top" not in {m.name for m in marks}
    assert landmarks_from_keypoints(pixels, np.zeros(17), box) == ()


class Detector:
    def __init__(self, delay=0.0):
        self.delay, self.images = delay, []

    def observe(self, image, timestamp):
        time.sleep(self.delay)
        self.images.append(image)
        marks = (LandmarkObservation("nose", [1, 1], 1.0),)
        return (PersonObservation("1", marks, timestamp),)


@pytest.fixture
def hub():
    hub, stop = FrameHub("fpv", "preview", 0.0), threading.Event()

    def film():
        number = 0
        while not stop.wait(0.002):
            number += 1
            hub.publish(number)

    thread = threading.Thread(target=film)
    thread.start()
    yield hub
    stop.set()
    thread.join()


def test_burst_takes_new_frames_and_leaves_them_for_the_display(hub):
    detector = Detector(delay=0.01)
    people, last = observe_burst(
        hub, detector, mode="preview", settled_at=time.monotonic(), frames=4
    )
    assert len(people) == 4 and last.image == detector.images[-1]
    assert detector.images == sorted(set(detector.images))
    assert detector.images[-1] - detector.images[0] > 3  # stale ones were skipped
    assert hub.wait_newer(0, 1.0) is not None


def test_burst_ends_on_a_hung_detector_a_wrong_mode_and_an_error(hub):
    began = time.monotonic()
    with pytest.raises(ObservationError, match="no observation"):
        observe_burst(hub, Detector(5), mode="preview", settled_at=0.0, timeout=0.2)
    assert time.monotonic() - began < 2
    with pytest.raises(ObservationError, match="mode"):
        observe_burst(hub, Detector(), mode="recording", settled_at=0.0)

    class Broken:
        def observe(self, image, timestamp):
            raise RuntimeError("CUDA out of memory")

    with pytest.raises(ObservationError, match="CUDA"):
        observe_burst(hub, Broken(), mode="preview", settled_at=0.0)
