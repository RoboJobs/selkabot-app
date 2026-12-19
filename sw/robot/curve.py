"""The curves the robot actually follows between trajectory samples.

ros2_control's joint_trajectory_controller joins samples with a quintic when
they carry velocity and acceleration, and with straight lines when they carry
positions only. Checks and planners use these same curves.
"""

from __future__ import annotations

import numpy as np
from scipy.interpolate import PPoly


def quintic(t: np.ndarray, q: np.ndarray, v: np.ndarray, a: np.ndarray) -> PPoly:
    """Piecewise quintic Hermite through q, v and a at the times t."""
    h = np.diff(t)[:, None]
    q0, q1, v0, v1, a0, a1 = q[:-1], q[1:], v[:-1], v[1:], a[:-1], a[1:]
    d = q1 - q0
    c3 = (20 * d - (8 * v1 + 12 * v0) * h - (3 * a0 - a1) * h**2) / (2 * h**3)
    c4 = (-30 * d + (14 * v1 + 16 * v0) * h + (3 * a0 - 2 * a1) * h**2) / (2 * h**4)
    c5 = (12 * d - 6 * (v1 + v0) * h + (a1 - a0) * h**2) / (2 * h**5)
    return PPoly(np.stack([c5, c4, c3, a0 / 2, v0, q0]), t)


def linear(t: np.ndarray, q: np.ndarray) -> PPoly:
    """Straight lines between positions."""
    return PPoly(np.stack([np.diff(q, axis=0) / np.diff(t)[:, None], q[:-1]]), t)


def subdivide(t: np.ndarray, parts: int) -> np.ndarray:
    """Each interval of t cut into ``parts`` equal pieces, ends included."""
    fractions = np.arange(parts) / parts
    inner = t[:-1, None] + np.diff(t)[:, None] * fractions
    return np.append(inner.ravel(), t[-1])


def max_step_times(curve: PPoly, max_step: float) -> np.ndarray:
    """Times at which no joint has moved more than about ``max_step`` (rad) since
    the previous one: where a path is checked for collisions."""
    fine = subdivide(np.asarray(curve.x), 4)
    moved = np.abs(np.diff(curve(fine), axis=0)).max(axis=1)
    travel = np.append(0.0, np.cumsum(moved))
    count = max(2, int(np.ceil(travel[-1] / max_step)) + 1)
    if travel[-1] <= 0:
        return np.array([fine[0], fine[-1]])
    times = np.interp(np.linspace(0, travel[-1], count), travel, fine)
    return np.unique(np.concatenate([times, [fine[0], fine[-1]]]))
