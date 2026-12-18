"""Typed boundary for an already validated Photobot trajectory.

The legacy artifact contains the exact joint samples that the current Lua
player executes.  It intentionally does not pretend to contain derivatives:
the migration's q/v/a :class:`planner_contract.Trajectory` is a separate
representation for newly planned motion.  A ROS executor can consume this
artifact without changing the authoring and validation pipeline.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

import numpy as np

from sw.robot.planner_contract import JOINT_COUNT


class LegacyTrajectoryError(ValueError):
    """A validated trajectory artifact is missing or inconsistent data."""


def _readonly_array(value: Any, shape: tuple[int, ...], name: str) -> np.ndarray:
    array = np.array(value, dtype=float, copy=True)
    if array.shape != shape:
        raise LegacyTrajectoryError(
            f"{name} must have shape {shape}, got {array.shape}"
        )
    if not np.isfinite(array).all():
        raise LegacyTrajectoryError(f"{name} must contain only finite values")
    array.setflags(write=False)
    return array


@dataclass(frozen=True)
class LegacyTrajectory:
    """Exact validated q(t) samples from ``validated.json``.

    ``q`` is radians at the application boundary; the on-disk artifact stores
    controller degrees.  The samples and timestamps are preserved, rather
    than retimed or smoothed, so this type is suitable for the unchanged
    playback gate and for comparing a ROS executor with the Lua player.
    """

    t: np.ndarray
    q: np.ndarray
    sample_period: float
    name: str
    design_sha256: str | None = None

    def __post_init__(self) -> None:
        times = np.array(self.t, dtype=float, copy=True)
        if times.ndim != 1 or len(times) < 2:
            raise LegacyTrajectoryError("t must contain at least two samples")
        if not np.isclose(times[0], 0.0):
            raise LegacyTrajectoryError("t must start at zero")
        if not np.isfinite(times).all():
            raise LegacyTrajectoryError("t must contain only finite values")
        steps = np.diff(times)
        if (steps <= 0).any() or not np.allclose(steps, steps[0], rtol=1e-6, atol=1e-9):
            raise LegacyTrajectoryError("t must be strictly increasing and uniform")
        joints = _readonly_array(self.q, (len(times), JOINT_COUNT), "q")
        period = float(self.sample_period)
        if not np.isfinite(period) or period <= 0:
            raise LegacyTrajectoryError("sample_period must be positive")
        if not np.isclose(steps[0], period, rtol=1e-6, atol=1e-9):
            raise LegacyTrajectoryError("t spacing must equal sample_period")
        if not isinstance(self.name, str) or not self.name:
            raise LegacyTrajectoryError("name must be a nonempty string")
        object.__setattr__(self, "t", _readonly_array(times, times.shape, "t"))
        object.__setattr__(self, "q", joints)
        object.__setattr__(self, "sample_period", period)

    @property
    def duration(self) -> float:
        """Duration of the exact sampled artifact, in seconds."""

        return float(self.t[-1])

    @classmethod
    def from_validated(cls, data: Mapping[str, Any]) -> "LegacyTrajectory":
        """Build an artifact from one parsed ``validated.json`` mapping."""

        try:
            samples = data["samples"]
            times = samples["t"]
            joints_deg = samples["joints"]
            period = float(data["sample_period_ms"]) / 1000.0
            name = data["name"]
        except (KeyError, TypeError, ValueError) as exc:
            raise LegacyTrajectoryError(
                "validated artifact requires name, sample_period_ms, "
                "and samples.t/samples.joints"
            ) from exc
        if not isinstance(samples, Mapping):
            raise LegacyTrajectoryError("samples must be a mapping")
        if len(times) != len(joints_deg):
            raise LegacyTrajectoryError(
                "samples.t and samples.joints must have equal length"
            )
        expected_count = data.get("num_points")
        if expected_count is not None and int(expected_count) != len(times):
            raise LegacyTrajectoryError("num_points does not match sample count")
        q = np.deg2rad(np.array(joints_deg, dtype=float, copy=True))
        return cls(
            np.array(times, dtype=float, copy=True),
            q,
            period,
            name,
            data.get("design_sha256"),
        )

    @classmethod
    def load(cls, path: str | Path) -> "LegacyTrajectory":
        """Load and validate a ``validated.json`` file."""

        try:
            data = json.loads(Path(path).read_text())
        except (OSError, json.JSONDecodeError) as exc:
            raise LegacyTrajectoryError(
                f"cannot read validated artifact {path}"
            ) from exc
        if not isinstance(data, Mapping):
            raise LegacyTrajectoryError("validated artifact must contain a JSON object")
        return cls.from_validated(data)
