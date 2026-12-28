# Camera shot planner contract

Status: proposed v1, 2026-12-19, integrating the senior architect's planner-contract addendum. This is an implementation specification, not an implemented API. It supports the [migration plan](moveit2-target-aware-trajectories.md). The addendum supplies the complete earlier prototype source, but that prototype implements a smaller interface and has no collision geometry. Do not infer v1 support from its benchmark results.

## Boundary and use cases

`Planner.plan(request: PlanRequest) -> PlanResult` computes a complete candidate trajectory or raises `PlanningError`. `UnsupportedRequest` is a subclass used when a set field cannot be honored. Planning never contacts or moves either the physical robot or the controller simulator. Model/scene inputs are supplied snapshots. `close()` releases only owned solver processes, planning-only ROS contexts and resources, never a hardware session.

| Use | Required inputs and path |
|---|---|
| Unchanged published playback | Bypass all planners; send the immutable published trajectory directly to the shared evaluator and selected executor |
| Adapt a selected shot | `goals`, `reference`, `subjects`, limits and timing policy; prove preservation of the reference corridor explicitly |
| Create a shot from keyframes | `goals` and limits; no claim to preserve an existing path when `reference` is absent |
| Approach/return | Separate `TransitRequest(start_joints, goal_joints, scene, limits)` using MoveIt; no gaze/reference-shot fields |

Both simulated and physical execution consume independently accepted artifacts. Returning a `PlanResult`, or a solver success code, never authorizes dispatch.

## Proposed data structures

The following names, fields and units adopt Part 1 of the addendum. Use Python dataclasses and NumPy arrays initially. All geometry is in the robot base frame, in SI units, with camera axes z forward, x image right, y image down. Six joints are explicit for this release. Ordered joint names and the base/camera frame mapping belong to a versioned model manifest; never infer array order from ROS topic ordering.

| Type | Fields |
|---|---|
| `Goal` | `t: float` seconds; `joints: ndarray(6)` radians; `pos: ndarray(3)` optical centre in metres; `rot: ndarray(3,3)` camera-to-base rotation; `stop: bool`; `position_tolerance: float = 0.005` metres; `pointing_tolerance: float = 0.0087` radians, superseded by subject aiming when subjects are supplied |
| `Trajectory` | `t: ndarray(N)` seconds, uniform and beginning at zero; `q`, `v`, `a: ndarray(N,6)` in rad, rad/s and rad/s² |
| `Limits` | Per-joint `joint_lower`, `joint_upper`, `joint_speed`, `joint_acceleration: ndarray(6)`; `joint_jerk: ndarray(6) or None` in rad/s³; `camera_speed: float` m/s; `workspace: ndarray(2,3)` lower/upper optical-centre bounds in metres |
| `Reference` | `trajectory: Trajectory`; `max_position_deviation: float` metres; `max_rotation_deviation: float or None` radians; `None` disables comparison with old orientation when aim changes |
| `PlanRequest` | `robot_urdf: str`, expanded calibrated URDF with a `camera` link; `goals: tuple[Goal,...]`; `limits: Limits`; `roll`, `roll_tolerance: float` radians; `sample_period: float` seconds; optional `reference`, `subjects: ndarray(M,3)`; `aim_tolerance: float = 0.0175`; `max_stretch: float = 0.0`; optional `scene`; `min_clearance: float = 0.0` metres; `deadline: float = 30.0` seconds of planning budget |
| `PlanResult` | `trajectory: Trajectory`; `keyframe_times: ndarray(len(goals))` seconds; `info: dict` for diagnostics only |

Constants above reproduce the proposal's defaults, not production approvals. Shot profiles override them with approved values. `roll` is 0 for landscape and +π/2 for portrait. `subjects=None` uses keyframe pointing; one subject point sets the gaze target; multiple points use their arithmetic centre for this core contract. Keep each subject point as input, not just the reduced centre.

`info` is not a control interface: callers must not depend on an undocumented key to decide completion, interpolate a curve, check safety, or choose execution. Stable provenance such as contract/model/scene hashes, solver version and evaluation results belongs in the service's typed artifact manifest. Do not add runtime deployment/IP information to `PlanRequest`.

## Semantics to resolve explicitly before freezing v1

These clarifications make the proposed contract testable. They are architectural decisions for implementation, not features already demonstrated by the prototype.

### Reachability and goal interpretation

Validate goal feasibility before invoking the trajectory planner, using local calibrated kinematics and the full requested position/aim/roll tolerances. Verify the supplied joint witness by FK and joint bounds. `Goal.joints` is a feasible seed/witness, not an exact joint equality unless a future explicit field requests that. Applying unnecessary half-tolerances can incorrectly reject a feasible request.

Report invalid input, no feasible goal found, unsupported request, deadline expiry and trajectory optimization failure distinctly. A failed local IK search is not mathematical proof of global unreachability; report the search scope and residual. Point feasibility does not establish that goals can be connected with all motion/collision constraints satisfied. Direct joint keyframes retain their existing semantics in unchanged playback; an exact-joint requirement cannot be silently converted into a free pose goal in replanning.

### Timing, sampling and derivatives

`max_stretch=0` fixes every authored keyframe time, including stops, and the duration. For v1, a positive value permits one uniform scale `s` with `1 <= s <= 1 + max_stretch`; every returned event time is `s * Goal.t`. No shortening or independent beat changes are implicit. A richer timing policy requires an explicit versioned extension.

Treat `sample_period` as the maximum requested spacing. Choose an integer interval count `ceil(duration / sample_period)` and uniform spacing `duration / count` to include zero and the exact final time without altering beats. Record actual spacing in the artifact. Evaluate keyframes at their exact event times through the declared interpolator; do not round them to a nearby sample as the prototype does.

For v1 planned `Trajectory`, define interpolation as piecewise quintic Hermite using consistent q/v/a at every knot. The planner adapter samples its native curve and checks the reconstructed representation against it. The independent evaluator checks this reconstructed curve, which must also match JTC's selected interpolation. Derivatives must come from the actual curve or a validated conversion, not zeros inserted for convenience. Check inter-knot extrema and jerk as well as sampled derivatives; finite differences alone can miss peaks. If the representation cannot meet limits, return failure or refine the sampling within resource bounds.

The existing positions-only published trajectory is a separate legacy evaluator/executor input with its declared linear interpolation for the JTC comparison. Do not fabricate v/a or fit a new curve merely to force unchanged playback into `Trajectory`. If such a trajectory becomes a v1 `Reference`, perform an explicit conversion with its own error report; keep the original artifact immutable and evaluate closeness against its optical path too.

Check reference deviation using optical FK from the same calibrated model, at the same monotonic shot progress. Uniform stretching preserves normalized progress; include exact keyframe correspondence and reversals. Position deviation is Euclidean; rotation deviation is the SO(3) geodesic angle. An omitted rotation-deviation limit disables only old-orientation matching, not gaze or roll checks.

### Limits and unsupported fields

Validate shapes, finite values, strictly increasing time, at least two samples/goals, positive duration/sample period/deadline, valid rotations, joint bounds, nonnegative tolerances/clearance/stretch, and workspace bounds before solving. Do not silently clip joints, broaden a corridor or relax a limit. Arrays in frozen dataclasses still need copying/read-only ownership to prevent callers mutating an in-flight request. Preserve authoring-frame workspace geometry: rotating a box into base coordinates must not replace it with a larger permissive axis-aligned box. Reject unsupported frame geometry or represent it explicitly in an extended constraint.

`joint_jerk=None` means report-only, useful for characterizing existing playback. It does not satisfy the migration's production gate for new adaptive trajectories, which requires approved jerk bounds. Numerical evaluation tolerances must be explicit and small, separately reported from physical/authoring tolerances; the prototype's blanket 1% slack and implicit workspace allowances are not adopted as silent relaxations.

Each planner adapter validates supported fields before starting work. A populated `reference`, `scene`, jerk limit, multiple subjects, nonzero stretch or clearance must be honored or cause `UnsupportedRequest`. Deadline enforcement may be implemented by the isolated planner worker but is still part of the contract; it includes planner setup, initialization, solving and result conversion. No hidden fallback may discard a requested constraint.

### Scene ownership and independent evaluation

> **As implemented (2026-12-20):** the fixed surroundings (pedestal, floor, camera
> mount) are links of the robot's URDF, `sw/robot/models/photobot.urdf.xacro`, not
> scene objects. Their clearances are built into the URDF that MoveIt checks, and the
> model hash covers both. `SceneSnapshot` stays in the contract for obstacles that are
> not part of the robot; nothing fills it yet, and a planner must still refuse it when
> it cannot honor it.

Replace the addendum's provisional `scene: Any` with a versioned, immutable `SceneSnapshot` before adding scene-aware planners. It contains a model hash, base frame and scene revision; world collision shapes/transforms; attached camera/mount geometry or model references; allowed-collision pairs and padding. Initially support the shapes actually used in the studio; unavailable meshes or unsupported shapes are errors. MoveIt is the canonical evaluator, and any Drake translation must preserve geometry, pair exclusions and clearance semantics.

Distinguish these two explicit modes:

- **Scene-aware planning:** `PlanRequest.scene` is populated; the adapter must honor scene and clearance or raise `UnsupportedRequest`. Independent MoveIt checking still follows. `min_clearance > 0` with no scene is invalid.
- **Candidate generation followed by scene evaluation:** the orchestrator intentionally submits a request with `scene=None` and `min_clearance=0`, labeled collision-unaware, while retaining the mandatory real `SceneSnapshot` and clearance in the evaluator request. A failed collision/clearance check rejects the candidate. This supports the first Drake prototype without pretending it honored a scene. Never strip a scene from an already submitted scene-aware request as an automatic fallback.

The shared evaluator checks every result against request semantics and the actual executor interpolation, with adaptive inter-knot checks. It returns named checks with measured maxima, requested limits, worst sample/segment, provenance, and `pass/fail/not_evaluated`. Missing collision geometry means `not_evaluated`, never collision-free. Execution, including simulator execution, requires a passing scene evaluation. Planning-only experiments may retain unevaluated results explicitly labeled non-executable.

### Gaze is not complete framing

Multiple subject points define centroid gaze only in core v1. They do not imply all heads/bodies fit the image, avoid occlusion, or have the requested pixel size. Retain the migration's separate camera/framing evaluator with individual landmark regions, uncertainty, intrinsics, final crop and headroom. Full body/group/off-centre or progress-varying composition needs a typed framing extension or an explicitly separate candidate-generation-and-framing-evaluation workflow; it cannot be claimed as implemented by the centroid field. Unsupported composition must fail clearly, not silently reduce to a single face point.

### Process isolation

The reviewer observed stale MoveIt servers answering benchmark requests. Each run must therefore own a unique namespace and reserved ROS domain/context, with planning-only execution disabled, exact service names, and request/run/model identity checks. A fixed domain number alone is insufficient. Keep benchmark discovery local and separate from simulator and physical execution domains. Clean up only owned process groups and temporary files on success, exception, cancellation and deadline; test worker crashes and leftover servers. Do not kill unrelated user ROS processes. Reuse within an owned worker is allowed only when model/scene/settings hashes match. Planner tests must have no hardware driver or robot endpoint available.

## Contract adoption and acceptance gate

Part 2 of the addendum is source for a prototype, not an implementation of Part 1. Archive its exact version and test inputs/results when importing it; keep the reproduction fixture separate from production adapters. The earlier local-workspace path is no longer the sole source specification.

| Capability | Prototype | Required qualification |
|---|---|---|
| Reference adaptation | Main supplied implementation plans from keyframes; an early script tried one shot at three heights | Prove `goals + reference + subjects` with an enforced path corridor before freezing v1 |
| q/v/a output | q only; derivatives inferred by evaluation | Consistent explicit derivatives and validated executor interpolation |
| Goal tolerance | One tolerance for all goals | Per-keyframe acceptance and no unnecessary exact-position requirement |
| Subjects | One point | Defined multi-point centroid behavior plus separate full framing checks |
| Jerk, stretch, deadline | Not implemented as proposed | Honor each set field or reject with `UnsupportedRequest` |
| Scene and clearance | No collision shapes/checks | Immutable scene type, independent checking and explicit capability behavior |

Gate for each planner: six production designs × five runs and `br2tl_land` at three face heights, all through the same evaluator, with every run/artifact retained. Distinguish solver success, request compliance, collision acceptance, simulator execution and physical qualification in reports. Reproduce keyframe-generation results separately from **reference adaptation**. The early one-shot experiment is preliminary evidence, not proof that the main adapter already preserves references. Before contract freeze, test reference adaptation on that shot at all three heights and on representative remaining motions, including portrait and reversals; validate deviations and timing explicitly. Extend to the full approved per-shot subject envelope before production.

Add negative/contract tests for every unsupported field, partial results, corrupt/mutable input, inconsistent derivatives, invalid timestamps, deadline cleanup, stale MoveIt responders and changed model/scene. Add collision and clearance cases as soon as the scene type is implemented, including inter-knot and attached-tool collisions. Validate held-out targets and designs independently of tuning. Each stage then uses the simulator at `192.168.50.2` under the [simulation gate](moveit2-target-aware-trajectories.md#simulator-first-validation-at-every-stage); no planner connects to that endpoint itself.
