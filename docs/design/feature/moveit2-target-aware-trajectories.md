# MoveIt 2 trajectory migration and target-aware camera takes

Status: revised after architecture review and planner-contract addendum, 2026-12-19. The software is implemented and was run on the simulator only, see the status below. The [proposed planner contract](camera-shot-planner-contract.md) distinguishes the requested v1 API from the smaller tested prototype. Builds on [basic control](fairino-python-basic-control.md), [portrait motions](fairino-control-2.md), [trajectory smoothing](trajectory-smoothing.md), [double-camera recording](double-camera-recording.md), and [trajectory-based editing](slowdown-based-on-trajectory.md).

## Implementation status (2026-12-19)

Software for all phases is in place and was run on the simulator. No phase has passed
its physical exit criteria: nothing here has moved the real robot. The operator's
steps are in [the runbook](../../runbooks/ros-motion.md).

| Phase | Done | Still open |
|---|---|---|
| 0 Model and driver | V5 model within 0.0001 mm of 14,817 saved controller poses; driver stops on one rejected setpoint, stale data, a controller fault or the wrong robot | Merge the driver branch; measure the studio, the mount and the camera's position |
| 1 Unchanged playback | All seven motions played on the simulator (two of them only with the camera mount left out of the scene) | 240 fps comparison with Lua, real tracking and stopping distance |
| 2 Parity and integration | Service, approach and return, stop, app, take manifest, `motionctl ros` | `br2tl_port` and `updownup_br2tl_port` are refused until the mount is measured; 30-run qualification |
| 3 Replanning | Reference and people together, jerk limits, framing check; 14 of 21 cases at three head heights planned and played | Jerk limits and allowed deviations from footage; SNOPT licence decision (IPOPT also works, slower) |
| 4 Camera-driven preparation | Frame sharing, selection, reconstruction with uncertainty, confirmation before the take, approval in the app; tested with synthetic detections | Pose model and its licence, camera calibration, tests with real people |

Differences from the plan below: tracking tolerances grow with each joint's speed,
because the delay is constant; a stop follows the path instead of using the
controller's own cancel, which commands a step that ServoJ rejects; `motion.json` has
no separate ROS form, because ROS plays the same published rows.

## Objective and agreed scope

Keep Photobot's keyframe authoring workflow and recognizable camera moves. Use a replaceable shot planner, with Drake whole-trajectory optimization as the first candidate; MoveIt owns collision validation and approach/return planning; ros2_control is the candidate streaming executor. The first motion milestone plays an existing published trajectory unchanged to isolate streaming quality. Full parity follows for all six shots. Replanning comes afterward and permits approved per-shot differences in position, orientation and timing. Authored stops, shot order, composition, and acceptable timing remain explicit requirements.

The next deliverable adapts a selected shot to the heads and bodies of one or more people before each take. Camera frames and GPU inference provide observations; calibrated geometry turns these into a scene estimate; the planner adjusts the shot; validation approves an immutable trajectory. Subject adaptation stops before execution. An unexpected obstacle during execution causes a stop and a new preparation cycle, rather than an unreviewed change to the cinematic path.

The subject remains outside the robot's reachable workspace, including the camera approximately 400 mm from the flange. Enforce separation through a barrier or appropriately integrated safety-rated scanner, with stopping-distance allowance; a painted standing mark or neural detector is not a protective boundary. Reject measured subject regions, including their uncertainty, that intersect the exclusion zone. Self-collision and environment collision checking are mandatory for the shot, observation moves, repositioning, and return moves. Support landscape/portrait filming and practical velocity/acceleration control on x86. ARM, a second robot implementation, and Kimodo are deferred to separate proposals; preserve replaceable interfaces without adding those delivery phases here. GPU inference is outside the control loop.

Use existing planners, kinematics plugins, trajectory processing, and controllers. Application code is required for camera composition, subject selection, calibration, orchestration, and acceptance checks. A small robot-specific configuration overlay is unavoidable: camera mounting, pedestal, scene, limits, and calibrated transforms cannot be inferred from the vendor's generic package. No custom controller or general motion planner is proposed.

At **every stage**, results must be testable against the FAIRINO controller simulator at **`192.168.50.2` before real-robot trials**. This is the default integration-test target, separate from mock hardware and offline planning. The simulator gate is mandatory for new execution paths and trajectory candidates intended for physical trials; a simulator failure never causes automatic fallback to the real endpoint. See the phase-specific checks and model/firmware limitations below.

## Evidence and current behavior

The owner has tested basic MoveIt 2 → ros2_control → FAIRINO driver motion on the physical robot. This establishes basic integration. Full Photobot trajectories, maximum intended speeds, sustained timing, and failure recovery remain unqualified. Do not repeat basic setup as the first migration milestone.

### Architecture-review evidence and decisions

The reviewer reports the following offline results; none of these newly planned trajectories has been executed on a robot. Operator-run hardware sessions supplied the streaming/lag observations separately. The local prototype at `/home/juan/ros2_ws/src/frcobot_ros2/camera_motion_planning/` was accessible and its README, planner interface, Drake implementation, and V5 model configuration were inspected during this revision. Numerical experiments were not rerun for this documentation change.

| Review experiment | Reported outcome | Interpretation |
|---|---|---|
| Per-sample aim + reviewer IK, three face heights | `br2tl_land`: 408–485°/s versus 180°/s limit, 41–62 mm path error; `updownup_land`: 721–1,141°/s versus 200°/s, 134–241 mm | Near-extension configurations make local aiming problematic. This experiment used estimated subjects, its own IK, and omitted candidate search/retiming; it is evidence to change the primary strategy, not proof all IK methods fail. |
| Six designs × five runs | Drake 30/30, MoveIt OMPL 19/30 | Offline prototype checks only; neither checked collisions. Drake was tuned on these designs; the OMPL prototype separately plans segments and stops at every keyframe. This is not a universal planner ranking. |
| `br2tl_land`, three face heights | Drake 3/3, OMPL 0/3; Drake took 10–16 s | One run per height, relaxed keyframe position tolerance; keyframe-based subject aiming does not establish reference-corridor support in the supplied planner. |
| Controller agreement | Corrected V5 FK within 0.004 mm over 410 saved poses; V6 model discrepancy up to 127 mm | Agreement with controller math, not demonstrated physical camera accuracy. |
| Hardware timing | 10 ms streamed command cadence, observed gaps up to 16.9 ms; about 20 ms tracking lag at low speed | Streaming quality is the first go/no-go gate; extrapolation to high speed is unproven. |

Accept Drake as the first shot-planning candidate behind `Planner.plan(request)`. Adopt the existing prototype interface where practical, but do not treat prototype success as production approval. Its README explicitly notes no collision shapes, unsupported keyframe `vel`, ignored `ramp_fraction`/`level_wrist`, and sampled constraint enforcement. Preserve these semantics in unchanged playback; for replanning implement their declared equivalents or reject unsupported requests explicitly. Archive the uncommitted prototype, fixtures, dependency versions, solver settings and raw reports in a reproducible reviewed change before building on it. The available README contains results, but the local inspection did not establish availability of the raw run reports.

The 2026-12-19 addendum supplies the complete prototype source and supersedes reliance on an unavailable local reference. **Part 1 proposes a new contract; no planner implements that exact version yet. Part 2 is the earlier prototype.** The addendum clarifies that reference-trajectory adaptation was tried only in an early Drake script on one shot at three heights. The main supplied implementations support keyframe generation, not an enforced `Reference` corridor. Prove reference-preserving adaptation before freezing v1 or claiming per-person readiness. Local source inspection and reported benchmarks are evidence, not substitutes for that missing test.

The prototype explicitly invokes SNOPT. Drake documents that its precompiled releases bundle a private SNOPT build usable through its wrapper without separate license configuration; SNOPT itself is not open source. Pin and review the chosen distribution. To meet an entirely open-source solver requirement, benchmark an available open-source nonlinear solver such as IPOPT on the same suite; do not assume identical results. Adoption of a proprietary solver dependency requires an explicit product decision. Drake is accepted as a library candidate, not an unconditional approval of every solver it can call.

| Stage | Existing implementation | Behavior to preserve or deliberately improve |
|---|---|---|
| Author | `sw/robot/schema.py`, `templates.py`, `motionctl.py`, `motions/*/design.yaml` | Timestamped poses or joints, seeds, stops, velocity overrides, authoring anchor, landscape/portrait, limits, capture/derive workflow |
| Geometry | `path.py`, `joint_path.py`, `frames.py`, `pose.py` | Quintic channels, PCHIP-derived knot velocities, optional raised-cosine cruise, coordinate conversion, target/angle orientation |
| Kinematics | `validate.py`, `level.py`, `fr5.py` | Cartesian samples use seeded robot IK; joint mode blends joints and optionally solves J4–J6 for leveling; FK supplies camera poses |
| Validation | `validate.py` | Workspace, target geometry, pan/roll, IK/FK agreement, joint limits/steps, singularity heuristics, sampled TCP/joint speed and joint acceleration |
| Artifact | `motionctl.py`, `lua_program.py`, `schema.py` | Validated data, program and design hashes, approved speed, effective duration, published motion metadata |
| Execution | `motion_runner.py`, `fr5.py`, `ui_state.py` | Prepare/load, move to start, run, stop, watchdogs, endpoint checks, asynchronous UI and motion timing |
| Recording | `sw/livestream.py`, `sw/camera/take.py` | FPV/TPV coordination, motion offset and take manifest; downstream editing depends on motion timing |

All six committed production designs currently use joint interpolation and 2 ms samples. Some portrait designs intentionally disable wrist leveling and allow a near-singular wrist. Preserve these as explicit test cases; passing a legacy singularity exception is not automatic approval of a newly generated trajectory.

Correction to the earlier discussion: the current Python validator does **not** implement geometric self-collision or environment collision checking. A TCP workspace box is not a model of the swept arm, camera, or mount. Existing operator/controller protections do not substitute for adding MoveIt collision validation.

The existing smoothing investigation already identifies linear speed-resampling artifacts. ROS execution alone will not fix trajectory shape, camera vibration, rolling shutter, or stabilization artifacts. Tests must distinguish the generated path, controller interpolation, physical tracking, and recorded image motion.

The repository has offline YOLO person segmentation in `sw/video_processing.py`; it is not a calibrated live body-pose estimator. `PreviewReader` in `sw/livestream.py` currently exposes a consuming latest-frame read. Perception needs a shared snapshot/fan-out interface so inference does not steal preview frames from the UI. Preview may stop when FPV recording starts; pre-take inference fits this limitation.

## Architecture and component ownership

```text
design + shot policy ───────────────┐
                                  v
preview frames → pose estimator → subject snapshot → camera shot adapter
calibration + robot model + scene ──────────────────┘       |
                                                          v
                               shot planner (Drake first candidate)
                                                          |
                        MoveIt collision + motion + framing acceptance checks
                                                          |
                                                 prepared trajectory
                                                          |
recording coordinator → executor → JTC / vendor driver OR qualified Lua player
MoveIt approach/return planning ──┘        (backend chosen at startup)
```

Keep the UI and camera workers in the existing application. First build a minimal playback comparison harness; build the motion service only after the streaming go/no-go decision. Start that service in Python, owning planner/execution clients and prepared plans and using MoveIt's scene and planning interfaces. Add a small C++ bridge only if a required MoveIt capability lacks a usable Python/service interface. Do not require ROS initialization inside every camera or UI module. One background inference worker owns the model and consumes a bounded latest-frame queue. No distributed service platform, simulator deployment, or task framework is required.

Responsibilities:

- **Shot adapter/planner:** translates designs and framing policies into a whole-trajectory request. The planner returns a timed curve, derivatives, event times and diagnostics; it never opens a robot connection. Drake is the first implementation; alternative planners use the same independent acceptance evaluator.
- **Motion service:** manages plans and validation, uses MoveIt for approach/return planning and collision checks, and coordinates the selected executor. A solver success is not execution authorization. Maintain one corrected robot description shared by Drake and MoveIt, with FK and joint-order conformance tests.
- **Execution backend:** preserves the `MotionRunner` user contract. The first ROS harness sends the unchanged timed trajectory to JTC through `FollowJointTrajectory` after MoveIt collision checks. The integrated backend can use MoveIt's `ExecuteTrajectory` for dispatch without invoking planning/retiming adapters on the shot. Lua remains a qualified fallback behind the same logical execution interface, with its upload latency and program-size limits reported rather than hidden.
- **Scene provider:** loads calibrated studio collision geometry and maintains a revisioned planning scene. Later it may ingest perception obstacles. The controller's independent protective functions remain authoritative for physical stopping.
- **Perception/calibration:** returns timestamped subject geometry and uncertainty. It does not command motion or treat a neural network confidence score as a measured 3D accuracy bound.

Choose the execution backend at app startup and hold one long-lived robot connection for that session. Short/repeated SDK connections have reportedly caused controller faults requiring a power cycle. Do not hot-switch, reconnect on each take, create a second client for telemetry, or automatically retry connections after a fault. Rollback is a supervised procedure: stop and verify standstill, shut down the current owner once, inspect controller health, then start a separate session with the approved backend. Record operator recovery steps if the controller faults. Offline MoveIt planning does not need a second hardware connection.

## FAIRINO integration qualification

Source inspection of upstream commit `37a337b2cec40256389a0c342b1a7727d2c7159f` confirms real position-command/position-feedback `SystemInterface` plugins in versioned hardware packages. The FR5 MoveIt configuration includes a standard JTC, but its default hardware is `mock_components/GenericSystem` and its default update rate is 100 Hz. These defaults do not describe the owner's tested real-hardware configuration.

The inspected `fairino_hardware_v3_9_0_1` and `fairino_hardware_v4_0_2` implementations contain these concrete concerns in `src/fairino_hardware_interface.cpp`:

| Source behavior | Consequence / required qualification |
|---|---|
| `read()` evaluates `ERROR` without returning it, then returns `OK` | A failed read can leave old state exposed as successful feedback. Verify error propagation and actual feedback freshness in the deployed version. |
| `write()` logs a failed `ServoJ`, then returns `OK` | Successful action plumbing alone does not establish successful command delivery. Faults must reach execution supervision. |
| `ServoJ` uses a literal `0.008` and ignores the supplied loop period | Setting controller manager to 250/500 Hz does not establish supported 4/2 ms physical streaming. Confirm firmware/SDK cadence and match command period to the qualified configuration. |
| The finite-value range ends at the address of joint index 5 | C++ end iterators are exclusive: this check omits the sixth command. Validate all command values and require the deployed driver to cover all joints. |

The deployed baseline is the installed RoboJobs fork at `~/ros2_ws/src/frcobot_ros2`, branch `feature/fix-incompatible`, package `fairino_hardware_v3_9_4`, for the physical controller software version 3.9.4. Local inspection confirms branch HEAD `33562995b5c47bec9b5112d2d8dc84a32edc9a05`: read-error propagation, configurable/loop-derived command period, and sixth-joint checking are fixed. Rejected `ServoJ` return codes are still logged then reported as `OK`; fix this before full-speed tests. Preserve and pin these existing fixes, recording SDK, firmware, ROS/MoveIt versions and actual launch configuration. The migration uses this fork as its driver dependency; the original FAIR-INNOVATION repository is historical context only and must not be substituted during implementation.

Initial failure policy: **one** rejected `ServoJ`, SDK exception, or failed state read faults/aborts the active execution and requests the qualified stop path. No retry of rejected setpoints or automatic resume. If later evidence supports debouncing a specifically classified transient condition, that requires a documented revision and tests. Returning hardware `ERROR` alone does not prove physical stopping; verify ros2_control's lifecycle response and the stop command on this driver. Keep diagnostics and stop attempts with the same connection owner; do not use reconnect as recovery.

Feedback freshness is still unproven. Expose timestamp/sequence provenance from received hardware packets where available and measure expiry; do not substitute ROS publication time. Some alarm fields, including `collision_err` and `safetydoor_alarm`, default to zero without being measured. `MotionStatus` must report each as `clear`, `active`, or `unknown`, with `measured/supported`, source and age. An unmeasured zero is `unknown`; a previously clear but stale field becomes `unknown`. Required telemetry becoming unknown blocks automatic start or requests stop during motion. An unsupported alarm may be handled by independently verified protective hardware in a commissioning-approved operating profile; it must never be displayed as clear.

Inspect the bundled SDK's platform support and redistribution terms separately from ROS package availability. ARM and a fully open dependency chain must not be promised from the ROS wrapper alone.

## Interfaces and durable records

Start with three public operations: `plan`, `move_to_start`, and `execute`, plus `cancel` and `status`. Approach/return planning is internal; an approved return can be executed as a separate plan. Use Python request/result types first and expose only the ROS actions needed by each phase. The records below describe eventual data requirements, not a mandate to introduce eight public APIs in milestone 1. Perception records arrive in phase 4. SI units are mandatory at the ROS boundary: metres, radians, seconds, normalized quaternions. Convert legacy mm/degrees once in the design adapter. Never compare Euler components to measure orientation error.

| Contract | Required contents / behavior |
|---|---|
| `FrameSnapshot` | Camera ID, sequence, image dimensions, capture timestamp or receive timestamp with latency bound, calibration/mode ID, optical frame, image; bounded/latest-only delivery |
| `SubjectObservation` | Track IDs, person boxes, named 2D body/head landmarks, visibility/confidence, source frame and timestamp; no implied metric depth |
| `SubjectSnapshot` | Selected IDs, base-frame 3D landmarks or bounded regions, depth method, uncertainty, observation age, calibration/transform revisions; immutable per plan |
| `ShotRequest` | Design ID/hash, robot and camera profiles, optional subject snapshot, framing policy, path/roll/deviation limits, timing policy, scene revision, planning deadline |
| `PreparedTake` | Plan ID/hash, trajectory, actual start/end states, reference-to-execution event map, duration, validation report, dependencies and expiration; separate approach/return plans |
| `PlanTake` action | Produces preview and prepared plan or typed failure; cancellable and deadline-bounded; planning never moves hardware |
| `MoveToStart` / `ExecuteTake` actions | Operate on plan ID; verify dependencies/start state; return accepted, actual-moving, stopped/completed timestamps and result; no implicit regeneration |
| `Cancel` / `MotionStatus` | Cancel acknowledgement distinct from verified stop; fresh state, controller faults and state age; indeterminate state cannot be reported as success |

Implement the [proposed contract](camera-shot-planner-contract.md): `Goal`, q/v/a `Trajectory`, `Limits`, `Reference`, `PlanRequest`, `PlanResult`, `Planner`, `PlanningError` and `UnsupportedRequest`. Unchanged playback bypasses planning and goes straight to the evaluator. Adaptation requires goals + reference + subjects; keyframe generation requires goals. Preflight checks goal feasibility separately from trajectory optimization. Approach/return uses a simpler transit request. Unsupported populated fields must fail explicitly, including reference, scene, jerk, clearance, stretch and deadline. Neither planner nor preflight kinematics contacts any robot endpoint.

`PlanResult.info` is diagnostics only; callers must not use undocumented entries for interpolation or execution decisions. Keep versioned model/joint-order/scene/provenance metadata in the typed prepared-plan manifest. Addendum ambiguities—scene type, uniform sampling/end time, bounded stretching, reference progress, legacy position-only playback and group-centroid versus full framing—are resolved or given explicit gates in the companion contract. These contracts remain internal records until their delivery phase needs an external interface.

Expose new plan/preview/execute capabilities through `motionctl`, while retaining current capture/derive/list workflows. Extend the backend behind `MotionRunner` rather than propagating ROS-specific logic throughout `livestream.py`. Preserve asynchronous operation and explicit fault/reset states.

Store ROS artifacts separately from existing `validated.json` and Lua programs. A prepared plan records robot/tool/scene/calibration/subject hashes, planner and limits, acceptance results, and final event times. A reference artifact is not automatically authorized for execution on another robot or after a mount change. `motion.json` needs a versioned ROS backend representation without mandatory controller-file MD5 fields; old Lua metadata stays readable.

Extend the take manifest with plan ID, design revision, target estimate provenance, executed duration, event map, and execution outcome. Preserve current recording timing semantics. Action acceptance is not physical motion onset: retain measured motion detection and clock mapping. On one host use monotonic timestamps for app events, and explicitly map ROS time; reject simulated time in physical deployment. Retiming must update slow-motion windows and edit landmarks rather than silently using old keyframe times. Persist derived landmarks by default; raw subject images need not be retained for normal operation.

## First motion gate: unchanged playback before planning changes

Create reference paths from the existing analytic generator or committed validated artifacts. For joint designs, the reference camera curve is FK of the generated joints, not a Cartesian spline through the YAML positions: these are different paths. Use the reference's effective published timing when comparing a 90% published motion with its design-time version. Include landscape and portrait branches and explicit stops.

First play one representative published shot through a minimal JTC harness. Preserve the published joint rows and effective 2 ms timestamps (including baked-in speed scaling); convert only units and joint names. MoveIt checks collisions without changing the shot. **Do not apply TOTG, Ruckig, new IK, or path fitting in this milestone.** Reject an unsafe reference rather than modifying it inside the playback comparison. Use the same separately qualified start-position procedure for both recordings and exclude it from shot-quality comparison.

Initial JTC submission uses positions with the standard linear interpolant, documented as an execution-layer difference from the controller's Lua interpolation. Do not invent zero velocities/accelerations at each point. Supplying unchanged 2 ms knots does not make a 10 ms hardware loop send every knot. Compare the controller's interpolated commands, feedback and footage; any later interpolation change is a separate measured experiment. Use identical published speed and camera settings for Lua and streamed recordings; reduced-speed commissioning copies must use the same time scaling in both arms of the comparison.

Film at 240 fps. The application owner/operator approves go/no-go against Lua using normal and slow playback, image-motion variation, measured timing and tracking, with the engineer checking limits and collision results. Observe repeatability, not just one good take. The reported 10 ms cadence and gaps to 16.9 ms make this gate essential before building the motion service.

If streaming looks worse, first identify whether cadence, interpolation or tracking explains it. Evaluate the SDK's reported UDP `ServoJ` capability as a bounded experiment only after confirming the API in the installed SDK, maintaining the single connection owner and testing packet loss/order, watchdog and stopping behavior. UDP is untested and not an approved production path. If it fails the gate, retain the existing Lua player behind the executor interface and proceed only with an explicit record of upload time, file-size limits, and reduced per-person turnaround. Do not claim streaming parity or silently sacrifice footage quality. Lua fallback executes only collision-validated artifacts; adapting and uploading a new plan remains possible but slower.

After a backend passes, expand to six-shot parity and add MoveIt approach/return planning, app integration and cancellation qualification. Shot replanning is phase 3. Its default `preserve_beats` policy holds authored timing in the optimizer; `allow_stretch` permits only approved changes with a new event map. TOTG is appropriate for independent approach/return paths and optionally for explicitly stretchable shots, never an automatic postprocessor of beat-constrained output. Any smoothing/interpolation change requires renewed collision, timing and framing validation.

## Correct V5.0 model and calibration

The physical FR5 is V5.0; the vendor configuration models V6. The review reports up to 127 mm camera FK discrepancy. Use V5.0 nominal dimensions plus this robot's `GetDHCompensation`, with serial/version provenance, in the shared robot model consumed by MoveIt and Drake. The local `robots/fr5_v5.yaml` contains inferred nominal values and compensation; confirm the nominal dimensions against the appropriate datasheet/vendor before freezing them. Archive the 410 saved controller poses and reproduce a maximum position error below 0.1 mm, with a separate orientation-error report and threshold, including held-out configurations.

Controller agreement does not calibrate the physical camera. The entered tool offset still requires hand-eye/optical-centre calibration and independent physical reprojection validation. Inspect or replace V6 collision meshes against the V5 body and mount; kinematic corrections alone cannot correct link shape. Use conservative measured shapes until correct meshes are available, and document their coverage. Test Drake/MoveIt FK agreement from the same model and joint conventions; never maintain two silently divergent DH/URDF definitions.

## Simulator-first validation at every stage

Provide explicit startup deployment profiles `sim` and `real`, independent of the selected planning library and playback backend. Both profiles use the installed RoboJobs `frcobot_ros2` workspace and its version-specific `fairino_hardware_v3_9_4` plugin; only the controller endpoint and model/firmware profile differ. `sim` selects controller **`192.168.50.2`**, its identified V6.0/v3.9.1 model/firmware/tool configuration, scene, joint map and controller settings; it is the default for development and integration testing. `real` selects the physical FR5 V5.0/software 3.9.4 profile at **`192.168.58.2`** only through explicit operator selection under the existing real-motion procedure. No implicit endpoint fallback or runtime backend/target switch. Show the resolved target, driver branch/commit and model on the CLI/UI and in every artifact/report. Validate endpoint/profile agreement before activation, within the one owned long-lived session; avoid bare-port probes or extra SDK health-check clients.

Use the actual versioned hardware plugin against the simulator, with mock hardware disabled and its configurable controller IP set to `192.168.50.2`. Merely choosing `use_fake_hardware=true`, loading RViz, or passing offline collision tests does not exercise this gate. Reuse the fixed driver's configurable IP and simulator compatibility harness instead of adding another driver. Add an integration command/harness that accepts an evaluated artifact and runs approach, shot, completion/cancel and return against that endpoint; document the actual command during phase 0/1 implementation. Ordinary unit tests remain offline; simulator tests are an explicit integration suite, not network calls hidden inside unit tests.

The pinned [compatibility report](https://github.com/RoboJobs/frcobot_ros2/blob/33562995b5c47bec9b5112d2d8dc84a32edc9a05/fairino_hardware_v3_9_4/compat/REPORT.md) identifies the simulator as **V6.0 / v3.9.1** and the real robot as **V5.0 / v3.9.4**. Their kinematics and supported methods differ. Treat zero simulator DH compensation as a hypothesis from the prototype configuration, to verify against simulator FK, not as a way to turn the V5 model into V6. Keep distinct calibrated model manifests. Tests must distinguish:

1. **Simulator-native planning:** solve/evaluate with the simulator model and scene and execute there. This validates simulator planning/execution integration and camera projections under that model.
2. **Physical-target candidate rehearsal:** generate and evaluate the candidate using the corrected physical V5 model, then rehearse its identical timed joint artifact on the simulator after checking simulator limits/collisions separately. Record both model-specific reports. Simulator feedback joints can be replayed through V5 FK in an offline viewer for predicted physical camera poses, but simulator Cartesian pose feedback is not V5 ground truth. Do not modify the shot silently to make the simulator accept it.

Before real dispatch, revalidate the unchanged candidate against the real model, current real scene/start state and qualified operating profile. An artifact generated for the simulator cannot be promoted merely by replacing the IP. A change to joints/timing after rehearsal invalidates that execution evidence. If different simulator limits/API behavior prevents exact rehearsal, retain the failure and block that artifact's physical-trial gate pending an explicit reviewed simulation strategy; an adapted simulator path tests different behavior and is not an exact rehearsal pass.

The existing application documents simulator limitations for file upload, controller-file playback and MoveTPD. The old `simplay` ServoJ route and the tested ROS plugin provide motion-preview paths. For a Lua production candidate, evaluate the artifact decoded from the generated Lua rows and rehearse those rows/times using simulator streaming; separately test Lua serialization, hashes and lifecycle with fakes. Label this **trajectory rehearsal, not Lua backend equivalence**. Keep real Lua timing/file handling qualification as an operator-run test. Never bypass existing real-only command guards, assume the simulator stores programs, or silently send a failed simulator upload to the real robot. Unsupported simulator alarms/API calls remain unknown/not exercised, with separate fault-injection tests; do not fake a passing controller result.

At each phase, save the request/model/scene/trajectory hashes, controller identity, command timing, desired/actual joints, tracking error, action/cancel result, goal tolerances, state freshness and validation status. Preserve failed runs too. Reuse the artifact ID in physical commissioning so the engineer can trace exactly what was rehearsed. For new perception-driven candidates, run planning/evaluation and simulator rehearsal before their first physical trial during development; budget the extra rehearsal time and re-confirm the actual subject afterward. Simulated execution duration and simulated stopping behavior never establish real 240 fps image quality, mount vibration, protective-stop distance or hardware reliability.

| Stage | Required simulator validation before physical testing | Still requires physical evidence |
|---|---|---|
| 0 — Model/driver | Verify simulator identity/FK/tool and separate real-model fixtures; hold/read/write/error tests via simulator or fault proxy; verify plugin selection and endpoint guards | Physical V5 calibration, real feedback freshness and independent protection |
| 1 — Playback gate | Rehearse the unchanged candidate at `192.168.50.2`; check timestamps, joint order, action result and cancel before any real A/B recording | 240 fps Lua-versus-streaming quality and production-speed tracking |
| 2 — Parity | All six candidate joint artifacts, collision checks, approach/return, cancellation, UI/manifest flow and session ownership; label unsupported Lua operations separately | Real six-shot completion, goal tolerances, stopping distance and supervised rollback |
| 3 — Replanning | Keyframe and explicit reference-adaptation suites with manual targets, full evaluator and simulator execution; retain model-specific collision/framing reports | Approved visual deviations, jerk limits, rehearsed face-position range |
| 4 — Perception | Recorded/synthetic calibrated frame bursts through selection → metric target → plan → simulator rehearsal; include multiple people, stale frames, depth error and recheck/replan | Held-out people and positions, physical reprojection and finished-video framing |

Perception simulation must be usable without a physical moving camera: supply recorded observations with their capture pose/calibration, manual metric targets, or a documented synthetic projection source. Do not relabel real-camera images as simulator-camera observations without the correct transform. The FAIRINO simulator is not assumed to render RGB/body images. Test confirmation after positioning with fixtures/known scene targets; qualify real visual confirmation later.

Keep offline planner subprocesses, simulator execution and physical execution in distinct ROS contexts/domains/namespaces. Bind clients to owned named services and verify model/run identity; a leftover MoveIt server must not answer another run's request. Planner timeout cleanup may terminate only its own workers, never the simulator controller or the user's driver session. This addresses the addendum's observed benchmark contamination and ensures simulator tests cannot reach a real execution action accidentally.

## Collision and acceptance contract

Load the actual base mounting transform, robot link geometry, pedestal, floor, camera/mount collision geometry, and fixed obstacles. Model cable/tool envelopes conservatively where relevant. Review the allowed-collision matrix; avoid disabling meaningful pairs to make legacy paths pass. Calibrate camera optical centre independently of the flange/tool endpoint. Compare model FK with recorded controller FK before using it to judge millimetre-scale parity; resolve discrepancies rather than increasing tolerances to hide model error.

Validate approach, full shot, final hold, and any return motion. Check self and world collisions between trajectory knots using dense/adaptive subdivision of the actual interpolation with a documented resolution and clearance margin. Endpoint-only checks are insufficient. If the selected collision backend supports continuous checking, use it; sampled checking must not be described as a mathematical continuous-time guarantee. Changing the scene invalidates prepared paths until rechecked.

Proposed commissioning tolerances below are initial engineering targets, not measured hardware capabilities. Store them in the shot/robot acceptance profiles and refine them using the six existing motions and camera footage. Never silently relax a failed threshold.

| Acceptance dimension | Initial policy |
|---|---|
| Collision | No detected self/world collision; minimum clearance set from model error, tracking error and scene uncertainty, independently of path fidelity |
| Unchanged playback | Keep the 10 mm / 2° reference-match target for playback qualification; input rows/times remain unchanged. Report model error, interpolation error and physical tracking separately, and retain roll limits. |
| Replanned camera path | Per-shot maximum/RMS deviation and orientation/style limits approved from footage; optionally add a stay-close objective to the optimizer. Reported smooth solutions differed by up to 108 mm / 6°; these are observations, not blanket permission. |
| Keyframe position | Explicit tolerance per keyframe, distinct from the whole-path corridor. Two of three reviewed face heights failed at 5 mm; with 100 mm allowed, successful solutions used up to 29 mm. Start from measured requirements and obtain shot approval; do not set all keyframes to 100 mm automatically. |
| Timing | Preserve event order and stops; proposed duration tolerance ±5% when stretching is allowed; otherwise fail or revise the shot profile |
| Dynamics | Joint position/velocity/acceleration and TCP speed within profile limits; no IK branch jumps. Legacy designs lack jerk limits: measure unchanged playback, then set explicit per-shot/joint jerk bounds from footage and hardware behavior before approving replanned motion. A jerk cost alone is not a hard bound. |
| Framing (adaptive phase) | Required landmarks/body regions inside the final output safe frame throughout required intervals; proposed 5% border margin and anchor error ≤3% of image width/height |
| Physical execution | Set explicit per-joint JTC path/goal position tolerances, stopped-velocity criterion where supported, goal-time tolerance and start tolerance in the robot profile. Determine values from measured production-speed tracking and available clearance; unspecified/default tolerances are not qualification. |

Compare paths using a monotonic progress/event correspondence so retiming is allowed, reversals and loops remain distinguishable, and a nearest-point metric cannot hide reordered shots. Record actual time at each artistic landmark. For target-adjusted takes, the old orientation is intentionally different: compare orientation to the new framing request, while bounding position/style changes against the original path. Keep planned approximation error separate from physical tracking and perception error budgets.

The reported 20 ms low-speed lag would correspond to about 3.1° at 155°/s if it persisted; this is an extrapolation to test, not an acceptable tolerance. Measure at each production speed and direction, then budget both lag and stopping distance in clearance and framing checks. Do not raise goal/path tolerances merely to suppress tracking faults. For position-only hardware feedback, explicitly qualify how settling/velocity is estimated; an unsupported velocity signal must not be treated as measured zero.

Approval ownership: the Photobot application owner/operator approves visual path differences, beat changes and framing from footage; the motion engineer verifies limits, model/collision margins and execution evidence. Both sign the versioned per-shot operating profile. The deployment's safety responsible person approves separation/protective-stop arrangements. Profiles include the approved face/body position range, group sizes, camera modes, speeds and tolerance values. Rehearse the range extremes and difficult interior cases slowly, then qualify intended speeds; every generated plan still receives full checks. A request outside the approved range requires a supervised slow rehearsal and profile extension before normal-speed use. For the unchanged baseline, record existing rehearsals as evidence rather than assuming all adaptive variants inherit approval.

## Target-aware planning in detail

### 1. Specify the intended composition

Add an optional versioned `framing` policy alongside the existing design. Existing files retain their current angle/target interpretation when it is absent. A policy specifies selected person/group, head/upper-body/full-body coverage, target anchor in normalized final-output coordinates, subject size range, headroom and margins, landscape/portrait roll and tolerance, required visible landmarks, allowable optical-centre deviation, and timing policy. It may vary by shot progress (for example full-body reveal into a head-and-shoulders ending).

Explicitly encode intentional off-centre framing or reveal intervals. Merely pointing at the face does not establish that the shoulders, headroom, or group fit the image. Frame objectives are evaluated through the actual recording mode and final crop, including the portrait rotation used by the renderer. Changing lens/FOV, aspect ratio, stabilization crop, or output crop invalidates the previous calibration-dependent plan.

### 2. Acquire stable observations before the take

From a known observation pose, acquire a short timestamped burst of FPV preview frames. Proposed starting budget: 5–10 sampled frames over roughly one second, adjusted after measuring preview latency and model throughput. Resolve deployment licensing before building around a model: Ultralytics offers AGPL-3.0 and commercial Enterprise terms; its presence elsewhere in the repository does not settle this feature's licensing. Benchmark MediaPipe (Apache-2.0 code) as an alternative, checking selected model-asset terms, multi-person behavior, occlusion performance, and actual GPU/runtime availability. Pin the approved weights/runtime. No custom training is required initially.

Detect heads (nose/eyes/ears plus a conservative head region), shoulders, hips, knees and ankles. Track identities through the burst, aggregate robustly, and reject inconsistent frames or large motion. Use a person/head detector to augment missing keypoints where necessary; a nose point alone is not the top of the head. Select the intended person by an explicit operator choice or a configured standing region. For groups, select all intended IDs and preserve that set; do not switch to the largest face halfway through planning. Missing feet make full-body reconstruction uncertain and require another observation or an explicit fallback.

Perception reads original preview pixels and mode metadata, not the UI-resized display. The inference worker drops stale work, bounds memory and reports timeout independently of camera recording. Show a preview overlay of selected IDs, proposed crop, and confidence before preparation completes.

### 3. Recover metric geometry and uncertainty

A 2D keypoint supplies a ray, not a 3D location. A single RGB view cannot determine arbitrary subject distance and stature uniquely; relative 3D pose output does not solve metric scale. The initial deployment therefore needs an explicit depth assumption.

Recommended MVP: a calibrated marked standing region outside robot reach, represented by a vertical subject plane with bounded thickness. Undistort pixels, form rays using camera intrinsics, intersect them with this plane, and transform into the robot base frame using the robot pose at observation time. The allowed depth band contributes uncertainty; test whether its projected framing error stays within budget over the *whole* camera path. Do not assume all group members share one exact depth or that a flat reconstruction is accurate for large orbits.

The review estimates about 1° aim error for 300 mm depth error at 3.2 m distance and 0.6 m lateral camera offset. Use this as a sensitivity example, not a universal bound: evaluate the actual projection at each trajectory pose, including nearer/farther region edges and group depths. Narrow the standing region only if operationally practical; add depth sensing if the permitted region cannot satisfy framing uncertainty. The standing mark helps geometry and subject stability but does not replace physical separation protection.

If visible, ankle rays intersecting a calibrated floor give a useful location constraint, but do not place head rays on the floor. If the region/depth approximation is insufficient, the next option is two calibrated views: FPV at two collision-checked observation poses while the subject stays still, or calibrated FPV/TPV when both actually see the subject. Triangulate corresponding landmarks, reject poor baseline/occlusion, and propagate uncertainty. The current TPV role films the robot; availability of two cameras does not guarantee usable stereo. Add an RGB-D sensor only if these existing-camera approaches cannot satisfy the required framing envelope. Monocular learned depth may assist, but is not the sole metric authority for commissioning.

Calibration assets include intrinsics/distortion per relevant preview/recording mode, preview-to-record crop mapping, flange-to-optical transform, robot base-to-studio transform, floor/standing region, and optional TPV extrinsics. Use established OpenCV calibration/hand-eye routines with recorded calibration residuals and held-out validation. Timestamp alignment matters for a moving observation camera; initially capture only after settling and discard buffered pre-settle frames. Define bounds for receive-time-only preview timestamps.

Produce a frozen `SubjectSnapshot` with landmark regions, selected IDs, depth source, age and uncertainty. For a group, preserve individual head/body regions rather than only averaging their centres. Uncertainty is evaluated as an envelope in projection; invalid or too-broad estimates block automatic adaptation and offer reacquisition/manual measured target input.

### 4. Adjust the selected path and solve robot motion

Optimize the entire timed joint curve using Drake's existing trajectory optimization facilities, starting from the reference joint path. Optimize spline control points jointly so neighboring parts of the shot participate in satisfying gaze, horizon, timing and dynamic limits. Per-sample look-at/IK remains an initializer or diagnostic, not the primary adaptation algorithm.

The request supplies authored beat times and stops, per-keyframe optical-centre tolerance, whole-path deviation envelope, gaze/required image regions, roll, workspace, joint limits and velocity/acceleration/jerk bounds. For `preserve_beats`, fix both the time horizon and each interior event time and impose its pose/stop constraints there; fixed duration alone does not preserve beats. Expose bounded time changes only for `allow_stretch`. Include closeness to the reference, proximal-joint change and jerk as weighted objectives after hard feasibility constraints. The existing prototype's two-stage nearest-path/low-jerk formulation is a starting point; add explicit approved jerk bounds and framing coverage rather than equating low jerk cost with compliance.

Compute gaze and framing through the calibrated optical frame, gravity reference and final output projection; use quaternion/matrix comparisons. Prefer wrist adjustment through the posture objective, but do not freeze J1–J3 by default: the six-axis arm has no guaranteed redundancy, and rotating the long camera mount moves the optical centre. Maintain reference orientation/style only where it does not conflict with approved new framing objectives.

MoveIt remains the independent collision authority. Every candidate, including intermediate samples of the actual executor interpolation, must pass its self/world checks before preview approval or execution. The first optimizer prototype has no collision geometry, so solver success must always be marked unvalidated. Begin with an explicitly collision-unaware planner request plus mandatory scene evaluation and bounded retries; never strip a supplied scene silently. A planner receiving `scene` must honor it or raise `UnsupportedRequest`. Define the immutable `SceneSnapshot` and clearance semantics described in the companion contract before introducing scene-aware optimization. If repeated post-validation rejection prevents useful planning, add existing Drake collision constraints using shared corrected geometry as a separately tested extension, while retaining MoveIt final checks. MoveIt plans collision-free approach/return paths independently.

Enforce gaze, horizon and dynamics at sufficient optimizer collocation points and independently evaluate the reconstructed curve more densely/adaptively, including between knots. The prototype's 24 checks/s with a 25% margin is not a continuous-path guarantee. Reject partial paths, invalid curve segments, branch jumps, and requests that cannot meet the allowed position/timing envelope. If no accepted solution is found within the deadline, offer a different shot or placement, not unbounded retries or a silently relaxed target.

Prototype planning took up to 7 s without face adaptation and 10–16 s with it. Budget and show a visible preparation stage; run the solver in a cancellable worker process so a deadline can actually terminate a long solve. A provisional 30 s planning timeout is a UX engineering target to benchmark, not a guarantee. Rebenchmark with collision validation, real framing constraints and held-out designs/targets; tuned-suite success does not establish coverage of the operating range.

### 5. Validate the resulting image over the full trajectory

For every sample of the final smoothed/interpolated trajectory, compute optical pose by FK and project all required subject landmarks/regions through the calibrated recording camera and final output crop. Check positive depth, lens/FOV limits, head/body coverage, group margins, anchor position, roll, and size range. Include subject-depth uncertainty and a modest configured movement allowance. Where scene geometry is available, check line of sight; robot collision freedom alone does not ensure subject visibility. Unknown occlusion or uncertain pose must remain an explicit confidence limitation.

Render a contact sheet/preview of several predicted frames and flag the worst margins. An adaptive trajectory may legitimately change orientation substantially; its acceptance target is the framing policy, not the old face aim. If body-region extent or depth is unsupported by observations, fail that coverage request rather than claiming full-body framing from visible head landmarks.

### 6. Prepare, recheck, execute

Lifecycle: `SELECTED → OBSERVING → PLANNING → VALIDATED → POSITIONING → READY → RECORDING/EXECUTING → COMPLETE`, with cancellation/fault exits. Planning may also start directly from a manual target. Positioning uses a separately collision-checked approach and occurs before recording; after moving, confirm the robot has settled and the target estimate is still valid. Where FPV can see the subject, re-observe and compare against the projected snapshot. Bound any resulting replan loop; require another preparation cycle if conditions do not converge.

The final preflight checks fresh robot state, correct plan start, unchanged selected IDs, scene/model/calibration revisions, and controller readiness. Remove the former two-second expiry for the original planning observation: it cannot cover 10–16 s of optimization and positioning. Keep subjects in the marked region, then acquire a new confirming observation after positioning. Compare the selected subjects' measured displacement and uncertainty with a per-shot `replan_distance_m` threshold derived from the framing budget; changes in body coverage/group membership or a predicted framing failure also invalidate the plan. Within that envelope, refresh confirmation without rerunning the optimizer. Beyond it, reacquire/replan with a bounded retry count. Record both original target and confirmation timestamps. A short final-confirmation freshness limit applies only between this recheck and dispatch and is calibrated to actual preview latency; inability to observe the subject at start requires a qualified alternate view or explicit supervised confirmation, not automatic acceptance. Recheck the scene immediately before dispatch.

Start recording and execute the prepared plan without GPU inference or planning on the dispatch path. Freeze the target throughout the take. Subjects may move afterward, so guaranteed framing applies only within the validated motion envelope; arbitrary person movement requires a future tracking feature. Preserve recording/error metadata if execution aborts.

## Runtime obstacle behavior

The initial release uses a calibrated static scene and pre-dispatch validation. Live obstacle sensing is a separate proposal and is not implied by MoveIt's planning scene alone. If introduced, the scene monitor must check the remaining path and stopping envelope and request a stop on intrusion. In this migration, qualify cancel by measuring command-to-deceleration latency, time to standstill and swept stopping distance at each intended production speed and worst-case posture. A ROS cancel or scene update is not by itself a verified physical stop. Validate the available clearance against measured stopping behavior plus uncertainty. Independent protective-stop mechanisms handle the physical protection boundary; the application records stopped, failed, or unknown based on actual feedback.

Do not add Servo, hybrid planning, or continuous subject tracking to satisfy this pre-take requirement. If an obstacle demands a new route, prepare a new take after stopping. This keeps cinematic timing reproducible and avoids claiming live avoidance before it is implemented and qualified.

## Delivery phases and exit criteria

| Phase | Work and interfaces delivered | Exit criteria |
|---|---|---|
| 0 — Correct model and driver baseline | V5 nominal data confirmation + DH compensation, camera calibration, correct collision shapes; pin fixed v3_9_4 and fix rejected ServoJ handling; classify unknown telemetry | Saved controller poses match within 0.1 mm with orientation checked; physical calibration separately validated; one failed ServoJ faults execution and invokes a verified stop; required feedback/protection gaps resolved for testing |
| 1 — Unchanged playback gate | Minimal harness, one published shot unchanged, collision checks, 240 fps Lua/ROS comparison; no TOTG or full motion service | Operator and engineer approve footage/timing/tracking; otherwise bounded UDP evaluation or explicit Lua fallback decision. Establish actual stop behavior before escalating speed. |
| 2 — Six-shot parity and integration | Python motion service, all six unchanged shots, MoveIt approach/return/collision checks, stop/status, app/manifest integration | Six shots and design compatibility fixtures pass; goal/path tolerances and production-speed stopping envelope qualified; supervised rollback tested with startup-selected backend |
| 3 — Replanning and manual targets | Reproducible planner interface + Drake candidate, shared model, per-keyframe/path/timing tolerances, jerk bounds, projection/framing checks and manual metric subjects | Every output passes independent collision/limits/framing checks; held-out designs/targets tested; owner-approved visual limits and rehearsed subject range; solver dependency decision recorded |
| 4 — Camera-driven preparation | Licensed pose runtime, snapshot fan-out, subject selection, calibrated standing-region reconstruction, post-position confirmation; multiview/depth if required | People and positions not used for setup pass recorded-video framing tests; uncertainty, group handling, 10–16 s planning workflow, reacquisition and unknown-status UX validated |

Phase 1 is the mandatory streaming go/no-go before substantial app integration. Phase 2 is the parity release boundary. Phase 3 separates planning/framing correctness from perception error; phase 4 delivers automatic per-person adaptation. Second-robot implementation, Kimodo, general live obstacle replanning, and additional artistic generators are outside this migration plan.

Every phase includes the mandatory `192.168.50.2` simulator gate above. Phase 3 also includes a **contract-freeze gate**: demonstrate actual `goals + reference + subjects` adaptation on the three-height case and representative remaining shots, through the shared evaluator and simulator. Keyframe-generation benchmark success alone cannot satisfy it. The full operating envelope remains subject to the existing per-shot rehearsal and approval gates.

## Verification and commissioning

Automated tests should exercise contracts, not merely duplicate implementation:

- **Design compatibility:** load all six designs and metadata, plus Cartesian target/angle fixtures, authored stops, portrait orientation, seed continuity, speed overrides and anchor transforms. Verify units/joint mapping and meaningful errors for unsupported combinations.
- **Geometry:** held-out FK/tool poses, projection with known 3D targets, distorted and cropped frames, portrait output transform, hand-eye calibration errors, target behind camera, look-at degeneracy, depth bands and group members at different distances.
- **Motion:** collision on an intermediate link despite a clear TCP, collision between waypoints, tool collision, reference reversal/loop correspondence, partial Cartesian path, branch jump, limits exceeded after smoothing, and mandatory stops. Validate actual JTC interpolation between knots.
- **Planner qualification:** reproduce the six-design/five-repeat and three-height experiments with recorded solver settings, then separately test reference-preserving adaptation, held-out heights/designs, collision geometry, per-keyframe tolerances, hard jerk bounds and framing. Report optimizer success separately from independent acceptance. Test every unsupported populated contract field, complete versus partial output, derivative consistency, exact event timing, timeout cleanup, stale servers, shared Drake/MoveIt FK and reference-file immutability. Retain every run's artifact rather than only the prototype's first successful result.
- **Perception:** recorded bursts with multiple people, children/adults, missing ankles/head, partial occlusion, identity ambiguity, poor lighting, stale frames, camera mode change and GPU timeout. Compare reconstructed targets against measured landmarks, not detector confidence alone.
- **Lifecycle:** stale/changed scene or calibration, robot moved since planning, rejected action, cancel before/after acceptance, dropped feedback, false completion, backend contention, recording failure and stop timeout. Inject one rejected ServoJ and verify fault/stop propagation. Verify unmeasured zero alarms remain unknown, expired measurements become unknown, and startup-only backend selection prevents automatic reconnects. No automatic motion retry after an indeterminate result.
- **Recording compatibility:** actual executed event times reach take manifests and slow-motion/edit windows; FPV-only and optional TPV behavior remain covered by existing tests.

Use mock hardware for repeatable offline message/lifecycle tests and MoveIt's collision model for planning tests. Then run the explicit integration suite against the controller simulator at `192.168.50.2` for every phase before real trials. Neither mock nor controller simulation establishes physical timing, camera quality or stopping distance. A separate physics/rendering engine is optional and does not replace the controller simulator gate.

Physical commissioning progresses from conservative speed to each intended production speed using the existing integration. Log planned and desired/actual joint state, feedback age, loop period/jitter/overruns, tracking error, action result, actual onset/end, and camera footage. Where feedback has no native freshness marker, validate its source or add one; repeated publication timestamps cannot prove new hardware measurements. Test read/write failures and cancellation through controlled fault injection before destructive network-loss experiments on a moving robot.

Compare footage at the existing high frame rates, including slowed playback and image-motion variation, to assess smoothness. Exercise all six full trajectories, especially near-singular portrait paths, and repeat runs to expose timing drift. Proposed qualification target: 30 consecutive runs per production motion at its intended speed with no unexplained rejection, timing failure or limit violation; this is a commissioning gate, not a statistical reliability certification. Track stops/fault recovery separately from normal runs.

Keep waypoint density, JTC update rate, driver command rate, feedback rate, and the robot's internal servo rate separate in reports. Start at the owner's proven configuration. Qualify 250 or 500 Hz only after resolving servo-period compatibility and measuring sustainable timing. Increasing the YAML update rate alone is not a performance result.

## Open decisions and release blockers

1. Pin the inspected fixed v3_9_4 branch and resolve rejected-command propagation, feedback freshness and unknown alarms. Define the single-connection stop/recovery behavior before speed qualification.
2. Measure actual camera/tool calibration and preview/recording FOV differences. Choose the standing-region depth band that satisfies projected framing error; if none does, include multiview/depth in the first perception release.
3. Application owner/operator and motion engineer approve per-shot visual limits, keyframe tolerances, jerk bounds and rehearsed subject envelope; deployment safety owner approves protective separation. No implicit approval follows from the offline prototype's pass counts.
4. Pin the pose checkpoint/runtime and verify deployability/licensing. Establish GPU preparation latency on the actual machine; keep a deadline-bounded manual target path available.
5. Confirm whether existing near-singular portrait shots remain feasible under the modeled geometry and dynamic limits. Report a rejected legacy shot explicitly; never suppress checks to claim parity.
6. Make the accessible, uncommitted prototype and raw experiment inputs/results reproducible. Resolve Drake solver distribution/open-source requirements and unsupported design semantics before phase 3 implementation; acceptance of Drake does not waive these gaps.
7. Implement and qualify the proposed contract separately from importing the prototype: reference adaptation, consistent derivatives, explicit unsupported-field handling, scene/clearance and process isolation are required acceptance items. Keep full framing separate from centroid gaze.
8. Provide simulator-native and real-candidate rehearsal profiles/harnesses for `192.168.50.2`, with separate V6/V5 models, supported-operation evidence and no automatic endpoint fallback. Simulator availability or unsupported capabilities must be visible blockers, not silently skipped release checks.

### Review questions resolved

- **Drake:** accepted as the first whole-trajectory planner candidate, subject to solver dependency qualification and independent collision/framing/held-out validation.
- **Streamed footage worse than Lua:** gate further streaming rollout, evaluate the installed SDK's UDP option with fault tests, and retain startup-selected Lua if quality remains inferior. Record its upload/size/turnaround costs.
- **Unmeasured faults:** expose `unknown` with measurement availability and provenance; never translate an unmeasured zero to clear. Required unknown telemetry blocks automatic operation unless independent protection is explicitly qualified for that operating profile.
- **Who approves limits/ranges:** application owner/operator for cinematic results, motion engineer for motion validity and evidence, and deployment safety owner for separation/protection; record their approvals on the versioned shot profile.

## Sources and version caveats

- [Installed canonical RoboJobs driver branch](https://github.com/RoboJobs/frcobot_ros2/tree/feature/fix-incompatible), pinned [v3_9_4 source](https://github.com/RoboJobs/frcobot_ros2/blob/33562995b5c47bec9b5112d2d8dc84a32edc9a05/fairino_hardware_v3_9_4/src/fairino_hardware_interface.cpp), and [compatibility report](https://github.com/RoboJobs/frcobot_ros2/blob/33562995b5c47bec9b5112d2d8dc84a32edc9a05/fairino_hardware_v3_9_4/compat/REPORT.md). The original [FAIR-INNOVATION repository](https://github.com/FAIR-INNOVATION/frcobot_ros2) is the vendor-origin repository, not the dependency to select for this migration.
- Senior architect's planner-contract addendum supplied 2026-12-19: Part 1 is a proposed API; Part 2 includes the full smaller prototype source. The [companion contract](camera-shot-planner-contract.md) records its fields, rules, clarifications and adoption gates. The earlier `/home/juan/ros2_ws/src/frcobot_ros2/camera_motion_planning/` inspection remains supporting evidence but is no longer the sole source reference. Neither prototype nor v1 has been newly executed for this documentation revision.
- [Driver fixes PR #1](https://github.com/RoboJobs/frcobot_ros2/pull/1), [pinned fixed v3_9_4 source](https://github.com/RoboJobs/frcobot_ros2/blob/33562995b5c47bec9b5112d2d8dc84a32edc9a05/fairino_hardware_v3_9_4/src/fairino_hardware_interface.cpp), and [robot/simulator compatibility report](https://github.com/RoboJobs/frcobot_ros2/blob/33562995b5c47bec9b5112d2d8dc84a32edc9a05/fairino_hardware_v3_9_4/compat/REPORT.md). Controller identities and simulator limitations must be checked against the selected deployment profile; historical passes are not evidence of a new trajectory's execution. No robot or simulator was contacted for this documentation revision.
- [Drake trajectory optimization APIs](https://drake.mit.edu/pydrake/pydrake.planning.html) and [solver availability/licensing](https://drake.mit.edu/doxygen_cxx/group__solvers.html): distinguish Drake from its selected solver and binary distribution.
- [MoveIt time parameterization and Ruckig](https://moveit.picknik.ai/main/doc/examples/time_parameterization/time_parameterization_tutorial.html): reserved for appropriate later operations; no retiming in the unchanged-playback gate.
- [Jazzy JTC trajectory representation](https://control.ros.org/jazzy/doc/ros2_controllers/joint_trajectory_controller/doc/trajectory.html): interpolation depends on supplied derivative fields.
- [Ultralytics pose estimation](https://docs.ultralytics.com/tasks/pose/), [Ultralytics licensing](https://www.ultralytics.com/license), and [MediaPipe code license](https://github.com/google-ai-edge/mediapipe/blob/master/LICENSE): select and license the runtime/model before implementation.
