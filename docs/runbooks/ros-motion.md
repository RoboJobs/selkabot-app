# Playing motions through ROS 2

The app can play a published motion through `ros2_control` instead of a Lua program
on the controller, and can aim a motion at the people standing in front of it. The
Lua backend stays the default. The backend is chosen at startup, and nothing falls
back from one to the other.

**The real robot is blocked in the code** until the steps under
[Before the real robot](#before-the-real-robot) are done.

## What is needed

- ROS 2 Jazzy, MoveIt 2, `ros2_control` and `ros2_controllers`.
- The `frcobot_ros2` workspace with the branch `fix/servoj-rejection`. The app
  refuses a driver without it: the older driver keeps sending setpoints after the
  controller has rejected one, and does not notice stale feedback.

Source them in this order, then run everything from the repository's root:

```bash
source /opt/ros/jazzy/setup.bash
source ~/ros2_control_ws/install/setup.bash
source ~/ros2_ws/install/setup.bash
export PYTHONPATH=.:$PYTHONPATH
```

The controller accepts **one connection**. Close the app, `motionctl`, the web
interface's program runner and any other ROS driver first. Never start a second
one to recover: an overlap can leave the controller in a state that needs a power
cycle.

## Deployments

| `deployment` | Robot | Arm the plans are checked for |
|---|---|---|
| `rehearsal` (default) | simulator, 192.168.50.2 | the real FR5 V5.0 |
| `sim` | simulator, 192.168.50.2 | the simulator's own V6.0 |
| `real` | 192.168.58.2 | the real FR5 V5.0 |

Each one checks the model that the controller reports before motion is enabled.

## Commands

```bash
# Check only; no robot is contacted.
.venv/bin/python -m sw.robot.motionctl ros check up_down_port
# See the arm, the pedestal and the motion in RViz; no robot is contacted.
.venv/bin/python -m sw.robot.motionctl ros view up_down_port
# Approach, play, return, on the simulator.
.venv/bin/python -m sw.robot.motionctl ros play up_down_port --go-back
# The same motion aimed at a measured point (metres, robot base frame).
.venv/bin/python -m sw.robot.motionctl ros play up_down_port --face 0 -3.163 0.1
```

Every plan and run is saved in `sw/robot/logs/ros/<plan id>/`: the checks, the
hashes of everything they depended on, the commanded and the measured joints.

## In the app

In `livestream_config.json`:

```json
"robot": {"backend": "ros", "deployment": "rehearsal"}
```

For *Aim at people*, also set `pose_weights` (a YOLO pose model file) and
`pose_weights_sha256`. The button finds the people in the marked region, plans the
shot, shows the predicted picture and uses the shot only after it is approved. They
are looked at again from the start position, just before the recording: if somebody
has moved more than 50 mm, nothing is recorded and the shot has to be aimed again.

Ultralytics and its models are licensed under AGPL-3.0 or a paid licence. Decide on
this before the feature is used in the product. Any other detector can be used by
implementing `PoseObserver`.

## When something stops

- **Stop** slows the arm to rest along its path (up to 0.4 s in the checked
  motions) and reports success only when the measured joints stand still.
- After a fault the arm is stopped and the app stays in *fault*. Look at the robot,
  clear the fault on the controller, then restart the app. It never reconnects or
  repeats a motion by itself.
- `ServoMoveStart failed: 14` at startup means that the controller still holds an
  earlier fault.
- "link3 and mount" in a refusal means that the arm comes too close to the modelled
  camera mount. The mount's size is a placeholder: measure it, do not shrink it.

## Before the real robot

1. **Merge the driver fix** in `frcobot_ros2` and build the workspace.
2. **Measure the surroundings**: floor, pedestal, base plate, camera mount and
   camera, in `sw/robot/models/studio_scene.yaml`. Then set `measured: true` there.
   Two motions are refused today because of the placeholder mount: `br2tl_port`
   and `updownup_br2tl_port`.
3. **First motion**, slow and supervised, e-stop in hand: play a copy published at
   10 % speed with `--deployment real --confirm-real-robot`. Compare the saved
   tracking with the simulator's (38 ms delay, below 0.2 degrees without it), and set
   `LAG_ALLOWANCE` and `PATH_MARGIN` in `ros2_control_executor.py` from it.
4. **Compare with Lua**: film the same motion at 240 fps with both backends, at the
   same speed and camera settings. The operator decides whether ROS playback is good
   enough. If it is not, stay with `backend: lua`.
5. **Measure stopping** at each production speed: time and distance from pressing
   Stop to standstill. Keep the people's region clear of it.
6. **Qualify each motion**: 30 runs in a row at its production speed
   (`--repeat 30`) without a rejection, abort or limit violation.

And for aiming at people:

7. **Calibrate the camera** in the preview and the recording mode, and the camera's
   position on the flange; measure the marked region and the preview's delay
   (`PREVIEW_LATENCY_S`). Enter them in `sw/robot/models/fpv_camera.yaml`.
8. **Set jerk limits** from the measured playback. A plan without them is marked
   *not qualified* and refused on the real robot.
9. **Check recorded videos** of people who were not used for the setup, in the
   intended positions, heights and group sizes.
