# Playing motions through ROS 2

The app can play a published motion through `ros2_control` instead of a Lua program
on the controller, and can aim a motion at the people standing in front of it. The
Lua backend stays the default. The backend is chosen at startup, and nothing falls
back from one to the other.

**The real robot is blocked in the code** until the steps under
[Before the real robot](#before-the-real-robot) are done.

## What is needed

- ROS 2 Jazzy, MoveIt 2, `ros2_control` and `ros2_controllers`.
- The `frcobot_ros2` workspace on the branch `feature/fix-incompatible`, at
  [PR #2](https://github.com/RoboJobs/frcobot_ros2/pull/2) or later. The app refuses
  an older driver: it keeps sending setpoints after the controller has rejected one,
  and does not notice stale feedback.

Build only the driver for this controller, in a new terminal:

```bash
source /opt/ros/jazzy/setup.bash
source ~/ros2_control_ws/install/setup.bash
cd ~/ros2_ws
colcon build --symlink-install --packages-up-to fairino_hardware_v3_9_4 fairino5_v6_moveit2_config
```

**Do not run a plain `colcon build` there.** It installs every driver version, and
each brings its own `libfairino.so.2`. The v3.9.4 driver can then load the library of
another version: with v4.0.x it crashes at startup with `undefined symbol:
_ZN7FRRobotC1Ev`, and with v3.9.5 to v3.9.9 nothing may warn about it. To recover,
delete `build/`, `install/` and `log/` in `~/ros2_ws`, open a new terminal and build
again as above.

Source everything in this order, then run the commands from the repository's root:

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

## The robot description

`sw/robot/models/photobot.urdf.xacro` is the one URDF that MoveIt, Drake,
ros2_control and RViz load.

| File | Holds |
|---|---|
| `fr5_arm.xacro`, `fr5_v5.yaml`, `fr5_v6_sim.yaml` | the arm, and the dimensions of each one |
| `pedestal.xacro`, `pedestal_*.stl` | frame, covers, control box, plate and floor: CAD meshes to look at, boxes for collisions |
| `pedestal_covers_hull*.obj` | the covers for collisions: the convex hull of their CAD mesh, and the same larger by `CLEARANCE` |
| `camera_mount.xacro`, `camera_mount.stl`, `camera_gopro.stl` | the L profile and the GoPro: CAD meshes to look at, boxes for collisions |

To get a plain URDF for another tool, in that folder:
`xacro photobot.urdf.xacro meshes:=file://$PWD > photobot.urdf`.

The collision shapes have their true size. MoveIt keeps no distance between two links
of one robot, so the collision check loads the same file with every shape enlarged by
its clearance (`CLEARANCE`, `PLATE_CLEARANCE`, `MOUNT_CLEARANCE` in `robot_model.py`).
The covers' hull is enlarged by moving each face out, which adds up to about 8 mm more
along its corners. Both MoveIt and Drake read the `.obj` hulls; Drake reads no STL as
a convex shape.

After a change of the CAD (`hw/pedestal.FCStd` in the photobot repository), export one
STL per link in millimetres and in the CAD's own frame, correct the boxes in
`pedestal.xacro` and write the hulls again: `.venv/bin/python -m sw.robot.convex_hull`.
`test_robot_description.py` fails while a mesh and its collision shapes differ. A new
`CLEARANCE` needs its own hull file: run that command again.

## When something stops

- **Stop** slows the arm to rest along its path (up to 0.4 s in the checked
  motions) and reports success only when the measured joints stand still.
- After a fault the arm is stopped and the app stays in *fault*. Look at the robot,
  clear the fault on the controller, then restart the app. It never reconnects or
  repeats a motion by itself.
- `ServoMoveStart failed: 14` at startup means that the controller still holds an
  earlier fault.
- "camera_mount and link3" in a refusal means that the arm comes within 20 mm of the
  camera mount. At its closest, in `br2tl_port`, the mount passes link3 at 20 to 23 mm.
  Do not shrink the clearance to make a motion pass.

## Before the real robot

1. **Build the driver** as described above. Its fault handling is merged and was
   tried on the real robot (2026-12-19).
2. **Check the surroundings** in the robot description, `sw/robot/models/` (see
   below), and compare them with the studio in `motionctl ros view`. Then set
   `surroundings_measured: true` in `fr5_v5.yaml`.
   - Camera mount: from `hw/camera_mount_assembly.FCStd` in the photobot repository,
     an L profile 35 x 35 x 3 x 494 mm, the flange centre 40.75 mm from its end, the
     GoPro's buckle 454 mm from that end, so its lens is 429.75 mm out and 40 mm below
     the flange face. Check that the upright side points away from the robot. The
     buckle itself is not modelled. The camera tool (tool 1, 398.8 mm out) is still
     the one set on the controller, 31 mm short of the lens: update it there, in
     `fr5_v5.yaml` and in the recorded poses.
   - Plate: in the low position (the end of `up_down_port`) the upper arm should be
     about 7 mm from its edge (the check asks for 5 mm). Move there slowly and measure. If it is clearly less,
     correct the model first. Brackets that stick out past the plate are not modelled.
   - Pedestal: from the CAD file. Check the side of the control box and the height
     of the robot's base above the floor (1.18 m with the wheels).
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
