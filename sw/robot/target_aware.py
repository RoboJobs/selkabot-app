"""From pixel landmarks of several frames to people in the robot's base frame.

A pixel only gives a direction. The distance comes from an explicit assumption:
people stand in a marked region around a vertical plane. The region's depth, the
scatter of the detections and the movement allowed afterwards all become a radius
around each landmark, which the framing check has to fit into the picture.

Nothing here runs while the robot plays a shot: the result is frozen before.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np

from sw.robot.framing import CameraView, SubjectRegion
from sw.robot.planner_contract import PlanningError

MIN_CONFIDENCE = 0.5
MIN_FRAMES = 4  # a landmark must be seen in this many frames
MAX_MOVEMENT = 0.05  # of the image height: more scatter means the person moved
OUTLIER = 3.0  # spreads from the median
DOWN = np.array([0.0, 0.0, -1.0])


class ObservationError(PlanningError):
    """The people could not be located well enough. Observe again."""


@dataclass(frozen=True)
class FrameSnapshot:
    """One preview frame with where and when it was taken. ``received`` is
    time.monotonic(); the picture is at most ``latency`` seconds older."""

    camera_id: str
    sequence: int
    received: float
    latency: float
    mode: str
    image: Any

    @property
    def captured_after(self) -> float:
        return self.received - self.latency


@dataclass(frozen=True)
class LandmarkObservation:
    name: str
    pixel: np.ndarray
    confidence: float

    def __post_init__(self) -> None:
        pixel = np.array(self.pixel, dtype=float)
        if not self.name or pixel.shape != (2,) or not np.isfinite(pixel).all():
            raise ValueError("a landmark needs a name and a finite pixel")
        if not 0 <= float(self.confidence) <= 1:
            raise ValueError("landmark confidence must be in [0, 1]")
        pixel.setflags(write=False)
        object.__setattr__(self, "pixel", pixel)


@dataclass(frozen=True)
class PersonObservation:
    """One person in one frame. ``person_id`` is the tracker's."""

    person_id: str
    landmarks: tuple[LandmarkObservation, ...]
    timestamp: float  # the frame's ``captured_after``

    def __post_init__(self) -> None:
        if not self.person_id or not self.landmarks:
            raise ValueError("person observations require an id and landmarks")
        if not np.isfinite(self.timestamp):
            raise ValueError("observation timestamp must be finite")


@dataclass(frozen=True)
class StandingRegion:
    """Where people stand: a vertical plane with a depth band, outside the reach
    of the arm. The mark on the floor helps the geometry; it protects nobody."""

    center: np.ndarray
    normal: np.ndarray
    half_depth: float
    half_width: float
    floor_z: float
    keep_out_radius: float
    measured: bool = False

    def __post_init__(self) -> None:
        center, normal = (np.array(v, dtype=float) for v in (self.center, self.normal))
        for value in (center, normal):
            if value.shape != (3,) or not np.isfinite(value).all():
                raise ValueError("region vectors must have three finite values")
        length = np.linalg.norm(normal)
        if length < 1e-9 or abs(normal[2]) > 1e-9:
            raise ValueError("the region's plane must be vertical")
        if min(self.half_depth, self.half_width, self.keep_out_radius) <= 0:
            raise ValueError("region sizes must be positive")
        object.__setattr__(self, "center", center)
        object.__setattr__(self, "normal", normal / length)

    def locate(self, origin: np.ndarray, ray: np.ndarray) -> tuple[np.ndarray, float]:
        """Where a ray meets the plane, and how far off that can be if the person
        stands anywhere in the depth band."""
        slope = float(self.normal @ ray)
        if abs(slope) < 0.1 * np.linalg.norm(ray):
            raise ObservationError("the camera looks along the standing region")
        near, middle, far = (
            float(self.normal @ (self.center - origin) + offset) / slope
            for offset in (-self.half_depth, 0.0, self.half_depth)
        )
        if min(near, middle, far) <= 0:
            raise ObservationError("the standing region is behind the camera")
        radius = max(abs(near - middle), abs(far - middle)) * np.linalg.norm(ray)
        return origin + middle * ray, float(radius)

    def across(self, point: np.ndarray) -> float:
        """Signed distance along the plane from its centre."""
        return float(np.cross(self.normal, DOWN) @ (point - self.center))


@dataclass(frozen=True)
class SubjectSnapshot:
    """The people a take is made for. Never changed afterwards."""

    people: tuple[SubjectRegion, ...]
    observed_from: float  # time.monotonic() of the oldest and newest frame used
    observed_until: float
    source: str
    revision: str  # of the camera setup
    movement: float = 0.05  # m that people may move; part of every radius

    def __post_init__(self) -> None:
        if not self.people or not self.source:
            raise ValueError("a snapshot needs people and a source")
        ids = [person.person_id for person in self.people]
        if len(set(ids)) != len(ids):
            raise ValueError("person ids must be unique")

    @property
    def ids(self) -> tuple[str, ...]:
        return tuple(sorted(person.person_id for person in self.people))

    def to_dict(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "calibration": self.revision,
            "people": {
                person.person_id: {
                    name: {"point_m": point.tolist(), "radius_m": radius}
                    for name, (point, radius) in person.landmarks.items()
                }
                for person in self.people
            },
        }


def manual_snapshot(
    points: Sequence[Sequence[float]], *, radius: float, revision: str, now: float
) -> SubjectSnapshot:
    """Measured head positions (base frame, m) instead of a camera."""
    people = tuple(
        SubjectRegion(
            f"person-{i + 1}",
            {name: (np.array(p, float), radius) for name in ("head_top", "nose")},
        )
        for i, p in enumerate(points)
    )
    return SubjectSnapshot(people, now, now, "manual", revision)


def aggregate(
    observations: Sequence[PersonObservation], image_height: float
) -> dict[str, dict[str, tuple[np.ndarray, float]]]:
    """Median pixel and spread (px) of each person's landmarks over the burst.

    Single wrong detections are dropped; a person who moved, or was seen too
    rarely, is an error, not an average."""
    tracks: dict[str, dict[str, list[np.ndarray]]] = {}
    for person in observations:
        track = tracks.setdefault(person.person_id, {})
        for item in person.landmarks:
            if item.confidence >= MIN_CONFIDENCE:
                track.setdefault(item.name, []).append(item.pixel)
    out: dict[str, dict[str, tuple[np.ndarray, float]]] = {}
    for person_id, track in tracks.items():
        for name, pixels in track.items():
            if len(pixels) < MIN_FRAMES:
                continue
            points = np.array(pixels)
            distance = np.linalg.norm(points - np.median(points, axis=0), axis=1)
            spread = 1.4826 * float(np.median(distance))
            kept = points[distance <= OUTLIER * max(spread, 1.0)]
            if len(kept) < max(MIN_FRAMES, 0.7 * len(points)):
                raise ObservationError(f"person {person_id}: {name} is inconsistent")
            middle = np.median(kept, axis=0)
            reach = float(np.linalg.norm(kept - middle, axis=1).max())
            if reach > MAX_MOVEMENT * image_height:
                raise ObservationError(f"person {person_id} moved while being observed")
            out.setdefault(person_id, {})[name] = (middle, reach)
    return out


def build_snapshot(
    observations: Sequence[PersonObservation],
    view: CameraView,
    camera_position: np.ndarray,
    camera_rotation: np.ndarray,
    region: StandingRegion,
    *,
    settled_at: float,
    now: float,
    revision: str,
    select: Sequence[str] | None = None,
    movement: float = 0.05,
    max_age: float = 3.0,
    source: str = "fpv",
) -> SubjectSnapshot:
    """Locate the selected people, or everyone standing in the region.

    ``settled_at``: when the camera arm had come to rest; frames that may be older
    are refused. ``movement``: how far (m) people may move before the take."""
    used = [item for item in observations if item.timestamp >= settled_at]
    if not used:
        raise ObservationError("no frame was taken after the camera had settled")
    if now - max(item.timestamp for item in used) > max_age:
        raise ObservationError("the observation is too old")
    position = np.asarray(camera_position, dtype=float)
    rotation = np.asarray(camera_rotation, dtype=float)
    people = []
    tracks = aggregate(used, view.height)
    if select is not None:
        lost = sorted(set(select) - set(tracks))
        if lost:
            raise ObservationError(f"selected person not seen: {', '.join(lost)}")
        tracks = {person_id: tracks[person_id] for person_id in select}
    for person_id, track in tracks.items():
        if "nose" not in track and "head_top" not in track:
            if select is None:
                continue  # somebody turned away or half hidden is not a subject
            raise ObservationError(f"person {person_id}: no visible head")
        landmarks = {}
        for name, (pixel, reach) in track.items():
            flat = view.undistort(pixel)[0]
            point, depth = region.locate(position, rotation @ [*flat, 1.0])
            distance = float(np.linalg.norm(point - position))
            noise = reach * distance / min(view.matrix[0, 0], view.matrix[1, 1])
            landmarks[name] = (point, depth + noise + movement)
        centre = landmarks.get("nose") or landmarks["head_top"]
        if abs(region.across(centre[0])) > region.half_width:
            if select is None:
                continue
            raise ObservationError(f"person {person_id} is outside the marked region")
        for name, (point, radius) in landmarks.items():
            if np.hypot(*point[:2]) - radius < region.keep_out_radius:
                raise ObservationError(f"person {person_id} is too close to the robot")
        people.append(SubjectRegion(person_id, landmarks))
    if not people:
        raise ObservationError("nobody was found in the marked region")
    times = [item.timestamp for item in used]
    return SubjectSnapshot(
        tuple(people), min(times), max(times), source, revision, movement
    )


def displacement(before: SubjectSnapshot, after: SubjectSnapshot) -> float:
    """Largest landmark movement (m) between two snapshots of the same people.

    Tracker ids can change between two observations, so people are matched by
    where they stand; a different number of people is not the same group."""
    if before.revision != after.revision:
        raise ObservationError("the camera calibration changed")
    if len(before.people) != len(after.people):
        raise ObservationError("the group changed")
    left, worst = list(after.people), 0.0
    for person in before.people:
        moves = []
        for other in left:
            shared = set(person.landmarks) & set(other.landmarks)
            head = {"nose", "head_top"} & shared
            if head:
                moves.append(
                    max(
                        float(np.linalg.norm(
                            person.landmarks[n][0] - other.landmarks[n][0]))
                        for n in shared
                    )
                )  # fmt: skip
            else:
                moves.append(np.inf)
        best = int(np.argmin(moves))
        if not np.isfinite(moves[best]):
            raise ObservationError("a person's head is no longer visible")
        missing = set(person.landmarks) - set(left[best].landmarks)
        if missing:
            raise ObservationError(f"no longer visible: {', '.join(sorted(missing))}")
        worst = max(worst, moves[best])
        left.pop(best)
    return worst
