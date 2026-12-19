"""Whole-shot planning with Drake: one B-spline through all keyframes.

The path is optimized as a whole, so neighbouring parts help each other keep the
aim, the horizon and the limits. It can follow a reference path within a
corridor. It knows nothing about collisions: every result still has to pass the
evaluator. The solver runs in its own process, so the deadline really ends it.
"""

from __future__ import annotations

import math
import multiprocessing as mp
import os
import threading
import time
from collections.abc import Sequence
from multiprocessing import connection
from typing import Any

import numpy as np
from scipy.interpolate import BSpline, PchipInterpolator
from scipy.optimize import least_squares

from sw.robot import curve as curves
from sw.robot.planner_contract import (
    Planner,
    PlanningError,
    PlanRequest,
    PlanResult,
    Trajectory,
    UnsupportedRequest,
)
from sw.robot.trajectory_evaluator import angle_between

ORDER = 6  # quintic B-spline: continuous jerk
SOLVERS = ("snopt", "ipopt")


class PlanningTimeout(PlanningError):
    """The deadline passed before a trajectory was found."""


# Which shots a local solver finds depends on its start and on the number of curve
# points, so a few variants race: the first trajectory found is returned. Each one
# still has to pass the evaluator.
DEFAULTS: dict[str, Any] = {
    "solver": "snopt",
    "points_per_second": 8.0,
    "checks_per_second": 24.0,
    "margin": 0.75,
    "warm_start": True,
}
VARIANTS: tuple[dict[str, Any], ...] = (
    {},
    {"warm_start": False},
    {"points_per_second": 6.0},
    {"solver": "ipopt"},
)
_ONE_THREAD = {"OMP_NUM_THREADS": "1", "OPENBLAS_NUM_THREADS": "1"}
_environment = threading.Lock()


class DrakePlanner(Planner):
    """``variants``: changes to DEFAULTS, one solver process each. ``margin`` is the
    part of each tolerance used, to cover the gaps between the
    ``checks_per_second`` points where the path rules are enforced."""

    def __init__(self, variants: Sequence[dict[str, Any]] = VARIANTS) -> None:
        self._variants = []
        for changes in variants:
            unknown = set(changes) - set(DEFAULTS)
            if unknown:
                raise ValueError(f"unknown option(s): {sorted(unknown)}")
            options = DEFAULTS | changes
            if options["solver"] not in SOLVERS:
                raise ValueError(f"solver must be one of {SOLVERS}")
            if min(options["points_per_second"], options["checks_per_second"]) <= 0:
                raise ValueError("rates must be positive")
            if not 0 < options["margin"] <= 1:
                raise ValueError("margin must be in (0, 1]")
            self._variants.append(options)
        if not self._variants:
            raise ValueError("at least one variant is required")
        self._processes: list[mp.process.BaseProcess] = []
        self._closed = False
        self._lock = threading.Lock()  # close() may come while solvers are starting

    def plan(self, request: PlanRequest) -> PlanResult:
        if request.scene is not None or request.min_clearance:
            raise UnsupportedRequest(
                "the Drake planner does not see collisions: plan without a scene and "
                "give the scene to the evaluator"
            )
        deadline = time.monotonic() + request.deadline
        context = mp.get_context("spawn")  # a fork would copy ROS and Tk threads
        running: dict[Any, dict[str, Any]] = {}
        errors: list[str] = []
        with self._lock:
            self._closed = False
        try:
            for options in self._variants:
                receiver, sender = context.Pipe(duplex=False)
                process = context.Process(
                    target=_worker, args=(sender, request, options), daemon=True
                )
                running[receiver] = options
                with self._lock:
                    if self._closed:
                        raise PlanningError("planning was cancelled")
                    _start_single_threaded(process)
                    self._processes.append(process)
                sender.close()
            while running:
                left = max(0.0, deadline - time.monotonic())
                ready = connection.wait(list(running), left)
                if not ready:
                    raise PlanningTimeout(
                        f"no trajectory within {request.deadline:g} s"
                    )
                for receiver in ready:
                    options = running.pop(receiver)
                    try:
                        kind, value = receiver.recv()
                    except EOFError:
                        kind, value = "error", "the planning process died"
                    receiver.close()
                    if kind == "ok":
                        times, q, v, a, keyframes, info = value
                        info["options"] = options
                        return PlanResult(Trajectory(times, q, v, a), keyframes, info)
                    errors.append(value)
            if self._closed:
                raise PlanningError("planning was cancelled")
        finally:
            self.close()
            for receiver in running:
                receiver.close()
        raise PlanningError("; ".join(dict.fromkeys(errors)))

    def close(self) -> None:
        """End this planner's own solver processes; safe from another thread."""
        with self._lock:
            self._closed = True
            processes, self._processes = self._processes, []
        for process in processes:
            process.kill()
            process.join()


def _start_single_threaded(process: mp.process.BaseProcess) -> None:
    """The matrices are small: several BLAS threads only wait for each other. The
    child reads these variables when it imports numpy."""
    with _environment:
        before = {name: os.environ.get(name) for name in _ONE_THREAD}
        os.environ.update(_ONE_THREAD)
        try:
            process.start()
        finally:
            for name, value in before.items():
                if value is None:
                    os.environ.pop(name, None)
                else:
                    os.environ[name] = value


def _worker(sender: Any, request: PlanRequest, options: dict[str, Any]) -> None:
    try:
        sender.send(("ok", solve(request, **options)))
    except Exception as exc:  # noqa: BLE001 - re-raised in the caller's process
        sender.send(("error", str(exc) or type(exc).__name__))


def solve(request: PlanRequest, **options: Any) -> tuple:
    """Plan in this process. With a stretch allowance, the authored times are
    tried first and then uniformly longer ones."""
    stretches = [0.0]
    if request.max_stretch:
        stretches += [request.max_stretch / 2, request.max_stretch]
    for stretch in stretches:
        try:
            return _Shot(request, 1.0 + stretch, **options).solve()
        except PlanningError as exc:
            error = exc
    raise error


class _Shot:
    def __init__(
        self,
        request: PlanRequest,
        stretch: float,
        *,
        solver: str,
        points_per_second: float,
        checks_per_second: float,
        margin: float,
        warm_start: bool,
    ) -> None:
        from pydrake.multibody.parsing import Parser
        from pydrake.multibody.plant import MultibodyPlant
        from pydrake.planning import KinematicTrajectoryOptimization

        self.request, self.stretch, self.solver = request, stretch, solver
        self.margin, self.warm_start = margin, warm_start
        self.duration = request.goals[-1].t * stretch
        self.plant = MultibodyPlant(0.0)
        Parser(self.plant).AddModelsFromString(request.robot_urdf, "urdf")
        self.plant.WeldFrames(
            self.plant.world_frame(), self.plant.GetFrameByName("base_link")
        )
        self.plant.Finalize()
        self.world = self.plant.world_frame()
        self.camera = self.plant.GetFrameByName("camera")
        self.contexts: list[Any] = []  # Drake keeps only a pointer to each
        self.count = max(12, math.ceil(points_per_second * self.duration) + ORDER)
        self.opt = KinematicTrajectoryOptimization(6, self.count, ORDER, self.duration)
        self.prog, self.points = self.opt.get_mutable_prog(), self.opt.control_points()
        self.checks = np.linspace(
            0, 1, math.ceil(checks_per_second * self.duration) + 1
        )

    # -- constraints -----------------------------------------------------------

    def _context(self) -> Any:
        self.contexts.append(self.plant.CreateDefaultContext())
        return self.contexts[-1]

    def _position(self, lower: np.ndarray, upper: np.ndarray) -> Any:
        from pydrake.multibody.inverse_kinematics import PositionConstraint

        return PositionConstraint(
            self.plant,
            self.world,
            lower,
            upper,
            self.camera,
            np.zeros(3),
            self._context(),
        )

    def _near(self, centre: np.ndarray, radius: float) -> Any:
        """The box inside the ball of this radius, less the margin."""
        half = radius * self.margin / math.sqrt(3)
        return self._position(centre - half, centre + half)

    def _angle(self, axis: np.ndarray, direction: np.ndarray, low: float, high: float):
        from pydrake.multibody.inverse_kinematics import AngleBetweenVectorsConstraint

        return AngleBetweenVectorsConstraint(
            self.plant,
            self.world,
            direction,
            self.camera,
            axis,
            low,
            high,
            self._context(),
        )

    def _constrain(self) -> None:
        from pydrake.math import RotationMatrix
        from pydrake.multibody.inverse_kinematics import (
            GazeTargetConstraint,
            OrientationConstraint,
        )

        request, opt, limits = self.request, self.opt, self.request.limits
        still = np.zeros(6)
        opt.AddDurationConstraint(self.duration, self.duration)
        opt.AddPositionBounds(limits.joint_lower, limits.joint_upper)
        opt.AddVelocityBounds(-0.99 * limits.joint_speed, 0.99 * limits.joint_speed)
        acceleration = 0.99 * limits.joint_acceleration
        opt.AddAccelerationBounds(-acceleration, acceleration)
        if limits.joint_jerk is not None:
            opt.AddJerkBounds(-0.98 * limits.joint_jerk, 0.98 * limits.joint_jerk)

        last = len(request.goals) - 1
        for i, goal in enumerate(request.goals):
            s = goal.t * self.stretch / self.duration
            opt.AddPathPositionConstraint(
                self._near(goal.pos, goal.position_tolerance), s
            )
            if request.subjects is None:
                allowed = goal.pointing_tolerance * self.margin
                opt.AddPathPositionConstraint(
                    self._angle(np.array([0.0, 0, 1]), goal.rot[:, 2], 0, allowed), s
                )
            if goal.stop or i in (0, last):
                opt.AddPathVelocityConstraint(still, still, s)
            if i in (0, last):
                opt.AddPathAccelerationConstraint(still, still, s)

        # The image axis that lies on the horizon once the camera is rolled. This
        # also allows an upside-down camera, which the guess is far from and the
        # evaluator rejects; ruling it out here as well made the solver fail.
        c, sn = math.cos(request.roll), math.sin(request.roll)
        horizontal = np.array([c, -sn, 0])
        up = np.array([0.0, 0, 1])
        tilt = request.roll_tolerance * self.margin
        speed = _CameraSpeed(self.plant, 0.99 * limits.camera_speed)
        target = None if request.subjects is None else request.subjects.mean(axis=0)
        corridor = self._reference_poses()
        for i, s in enumerate(self.checks):
            # For a camera tilted by e, roll r shows as asin(sin r * cos e) < r.
            opt.AddPathPositionConstraint(
                self._angle(horizontal, up, math.pi / 2 - tilt, math.pi / 2 + tilt), s
            )
            opt.AddPathPositionConstraint(self._position(*limits.workspace), s)
            opt.AddVelocityConstraintAtNormalizedTime(speed.constraint, s)
            if target is not None:
                opt.AddPathPositionConstraint(
                    GazeTargetConstraint(
                        self.plant,
                        self.camera,
                        np.zeros(3),
                        np.array([0.0, 0, 1]),
                        self.world,
                        target,
                        request.aim_tolerance * self.margin,
                        self._context(),
                    ),
                    s,
                )
            if corridor is not None:
                positions, rotations = corridor
                reference = request.reference
                opt.AddPathPositionConstraint(
                    self._near(positions[i], reference.max_position_deviation), s
                )
                if reference.max_rotation_deviation is not None:
                    opt.AddPathPositionConstraint(
                        OrientationConstraint(
                            self.plant,
                            self.world,
                            RotationMatrix(rotations[i]),
                            self.camera,
                            RotationMatrix(),
                            reference.max_rotation_deviation * self.margin,
                            self._context(),
                        ),
                        s,
                    )

    def _fk(self, joints: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        context = self.plant.CreateDefaultContext()
        poses = []
        for q in joints:
            self.plant.SetPositions(context, q)
            poses.append(self.camera.CalcPoseInWorld(context))
        return (
            np.array([p.translation() for p in poses]),
            np.array([p.rotation().matrix() for p in poses]),
        )

    def _reference_path(self, s: np.ndarray) -> np.ndarray:
        r = self.request.reference.trajectory
        return curves.quintic(r.t, r.q, r.v, r.a)(np.clip(s, 0, 1) * r.t[-1])

    def _reference_poses(self) -> tuple[np.ndarray, np.ndarray] | None:
        if self.request.reference is None:
            return None
        return self._fk(self._reference_path(self.checks))

    # -- solving -----------------------------------------------------------------

    def _guess(self, s: np.ndarray) -> np.ndarray:
        """The reference, or a smooth blend through the keyframe joints."""
        if self.request.reference is not None:
            return self._reference_path(s)
        goals = self.request.goals
        t = np.array([g.t for g in goals]) / goals[-1].t
        q = np.array([g.joints for g in goals])
        v = np.zeros_like(q)
        if len(t) > 2:
            v[1:-1] = PchipInterpolator(t, q)(t[1:-1], nu=1)
        v[[i for i, g in enumerate(goals) if g.stop]] = 0
        return curves.quintic(t, q, v, np.zeros_like(q))(s)

    def _warm_start(self, guess: np.ndarray) -> np.ndarray:
        """Bend the guess until it nearly keeps the rules: least squares on how far
        each is exceeded. The solver then starts close to a valid path instead of
        having to find one, which it often could not within its iterations."""
        request, limits = self.request, self.request.limits
        knots = self.opt.basis().knots()
        spline = BSpline(knots, np.eye(self.count), ORDER - 1)
        s, duration = self.checks, self.duration
        at = np.array([g.t for g in request.goals]) / request.goals[-1].t
        values = [spline(s, nu=k) / duration**k for k in range(3)]
        goal_values = spline(at)
        reference = self._reference_poses()
        target = None if request.subjects is None else request.subjects.mean(axis=0)
        margin = 0.9 * self.margin
        c, sn = math.cos(request.roll), math.sin(request.roll)

        def rules(q: np.ndarray) -> np.ndarray:
            """(n, k): how far each rule is exceeded, in units of its tolerance."""
            position, rotation = self._fk(q)
            level = rotation[:, 2, 0] * c - rotation[:, 2, 1] * sn
            out = [_over(np.abs(level) / request.roll_tolerance, margin)]
            box = limits.workspace
            out += list(_over((box[0] - position) / 0.01, 0.0).T)
            out += list(_over((position - box[1]) / 0.01, 0.0).T)
            if target is not None:
                off = angle_between(rotation[:, :, 2], target - position)
                out.append(_over(off / request.aim_tolerance, margin))
            if reference is not None:
                away = np.linalg.norm(position - reference[0], axis=1)
                allowed = request.reference.max_position_deviation
                out.append(_over(away / allowed, margin / math.sqrt(3) * 1.2))
            return np.stack(out, axis=1)

        def goals(q: np.ndarray) -> np.ndarray:
            position, rotation = self._fk(q)
            out = []
            for i, goal in enumerate(request.goals):
                away = (position[i] - goal.pos) / goal.position_tolerance
                row = list(_over(np.abs(away), margin / math.sqrt(3)))
                if target is None:
                    off = angle_between(rotation[i, :, 2], goal.rot[:, 2])
                    row.append(_over(off / goal.pointing_tolerance, margin))
                out.append(row)
            return np.array(out)

        def slopes(function: Any, q: np.ndarray) -> np.ndarray:
            base, h = function(q), 1e-6
            return np.stack(
                [(function(q + h * e) - base) / h for e in np.eye(6)], axis=-1
            )

        speed = 0.95 * limits.joint_speed
        acceleration = 0.95 * limits.joint_acceleration
        ends = np.zeros((4, self.count))  # three equal points: at rest at the ends
        for row in range(2):
            ends[row, [0, row + 1]] = -100, 100
            ends[row + 2, [-1, -2 - row]] = -100, 100
        start = guess.copy()

        def residuals(x: np.ndarray) -> np.ndarray:
            p = x.reshape(self.count, 6)
            return np.concatenate(
                [
                    rules(values[0] @ p).ravel(),
                    goals(goal_values @ p).ravel(),
                    _over(np.abs(values[1] @ p) / speed, 1.0).ravel() * 10,
                    _over(np.abs(values[2] @ p) / acceleration, 1.0).ravel() * 10,
                    (ends @ p).ravel(),
                    0.02 * (p - start).ravel(),
                ]
            )

        def jacobian(x: np.ndarray) -> np.ndarray:
            p = x.reshape(self.count, 6)
            blocks = []
            for function, basis in ((rules, values[0]), (goals, goal_values)):
                d = slopes(function, basis @ p)
                blocks.append(np.einsum("nkj,nc->nkcj", d, basis))
            for basis, limit in ((values[1], speed), (values[2], acceleration)):
                now = basis @ p
                active = np.sign(now) * (np.abs(now) > limit) / limit * 10
                blocks.append(np.einsum("nj,nc,jm->njcm", active, basis, np.eye(6)))
            blocks.append(np.einsum("rc,jm->rjcm", ends, np.eye(6)))
            rows = [b.reshape(-1, 6 * self.count) for b in blocks]
            return np.vstack([*rows, 0.02 * np.eye(6 * self.count)])

        low = np.tile(limits.joint_lower, self.count) + 1e-6
        high = np.tile(limits.joint_upper, self.count) - 1e-6
        x = np.clip(guess.ravel(), low + 1e-9, high - 1e-9)
        found = least_squares(residuals, x, jacobian, bounds=(low, high), max_nfev=80)
        return found.x.reshape(self.count, 6)

    def solve(self) -> tuple:
        self._constrain()
        grid = np.linspace(0, 1, 40 * self.count)
        spline = BSpline(self.opt.basis().knots(), np.eye(self.count), ORDER - 1)
        guess = np.linalg.lstsq(spline(grid), self._guess(grid), rcond=None)[0]
        guess = (self._warm_start(guess) if self.warm_start else guess).T
        # First the valid path nearest to the guess, then the least jerk from
        # there: going straight for least jerk can exhaust the solver.
        self.prog.SetInitialGuess(self.opt.duration(), self.duration)
        size = 6 * self.count
        nearest = self.prog.AddQuadraticErrorCost(
            np.eye(size), guess.ravel(), self.points.ravel()
        )
        result = self._run(guess, 100000)
        self.prog.RemoveCost(nearest)
        jerk = spline(grid, nu=3)
        weight = jerk.T @ jerk
        weight *= 100 / np.trace(weight)  # sized for the optimality tolerance
        for joint in range(6):
            self.prog.AddQuadraticCost(
                weight, np.zeros(self.count), self.points[joint], is_convex=True
            )
        smoothed = True
        try:
            result = self._run(result.GetSolution(self.points), 30000)
        except PlanningError:  # the first path obeys the same rules
            smoothed = False

        native = self.opt.ReconstructTrajectory(result)
        intervals = max(1, math.ceil(self.duration / self.request.sample_period - 1e-9))
        t = np.linspace(0.0, self.duration, intervals + 1)
        q = np.array([native.value(x).ravel() for x in t])
        v = np.array([native.EvalDerivative(x, 1).ravel() for x in t])
        a = np.array([native.EvalDerivative(x, 2).ravel() for x in t])
        between = curves.subdivide(t, 3)
        exact = np.array([native.value(x).ravel() for x in between])
        info = {
            "planner": "drake",
            "solver": self.solver,
            "smoothed": smoothed,
            "stretch": self.stretch,
            "resampling_error_rad": float(
                np.abs(curves.quintic(t, q, v, a)(between) - exact).max()
            ),
        }
        keyframes = np.array([g.t * self.stretch for g in self.request.goals])
        return t, q, v, a, keyframes, info

    def _run(self, guess: np.ndarray, iterations: int) -> Any:
        from pydrake.solvers import IpoptSolver, SnoptSolver, SolverOptions

        options = SolverOptions()
        if self.solver == "snopt":
            solver = SnoptSolver()
            options.SetOption(solver.id(), "Major optimality tolerance", 1e-4)
            options.SetOption(solver.id(), "Iterations limit", iterations)
        else:
            solver = IpoptSolver()
            options.SetOption(solver.id(), "tol", 1e-4)
            options.SetOption(solver.id(), "max_iter", 1000)
        if not solver.available():
            raise PlanningError(f"solver {self.solver} is not available")
        self.prog.SetInitialGuess(self.points, guess)
        result = solver.Solve(self.prog, None, options)
        if not result.is_success():
            status = result.get_solution_result().name
            raise PlanningError(f"{self.solver} found no trajectory: {status}")
        return result


def _over(values: np.ndarray, limit: float) -> np.ndarray:
    return np.maximum(values - limit, 0.0)


class _CameraSpeed:
    """|camera velocity|^2 <= limit^2 as a constraint on [q, v]."""

    def __init__(self, plant: Any, limit: float) -> None:
        from pydrake.autodiffutils import AutoDiffXd
        from pydrake.multibody.tree import JacobianWrtVariable
        from pydrake.solvers import PyFunctionConstraint

        auto = plant.ToAutoDiffXd()
        self._plain = (plant, plant.CreateDefaultContext())
        self._auto = (auto, auto.CreateDefaultContext())
        self._kind, self._wrt = AutoDiffXd, JacobianWrtVariable.kV
        self.constraint = PyFunctionConstraint(
            12, self._squared, [0.0], [limit**2], "camera speed"
        )

    def _squared(self, x: np.ndarray) -> list:
        plant, context = self._auto if x.dtype == object else self._plain
        plant.SetPositions(context, x[:6])
        world = plant.world_frame()
        jacobian = plant.CalcJacobianTranslationalVelocity(
            context,
            self._wrt,
            plant.GetFrameByName("camera"),
            np.zeros(3),
            world,
            world,
        )
        velocity = jacobian @ x[6:]
        return [velocity.dot(velocity)]
