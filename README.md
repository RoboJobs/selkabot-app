# photobot

## Installation

```bash
# Shotcut
sudo apt install flatpak
flatpak install flathub org.shotcutapp.Shotcut  # Install Shotcut from flatpak
export SHOTCUT_PATH=$HOME/.local/bin/shotcut-flatpak # Setup environment variables for the mcp server
export SHOTCUT_MELT_PATH=$HOME/.local/bin/shotcut-melt

# Clone repo and install 
git clone git@github.com:juanmed/photobot.git
git config core.hooksPath .githooks   # Enable repository quality hooks
git submodule update --init --recursive shotcut-mcp   # fetch the shotcut-mcp submodule source
uv sync
python3 shotcut-mcp/scripts/shotcut_mcp_server.py --check   # verify the server starts
claude mcp add --transport stdio shotcut -- python3 shotcut-mcp/scripts/shotcut_mcp_server.py   # register the server for this project only
claude mcp list   # confirm the shotcut server is registered

# Codegraph 
```

## Development checks

Run pre-commit hooks manually using `ruff` and unit tests using `pytest`:

```bash
uv run ruff format --check path/to/file.py
uv run pytest --cov=sw.livestream --cov=sw.shotcut_watermark --cov=sw.shotcut_pipeline --cov-report=term-missing sw/tests/
```

## Robot motions

A GoPro on the Fairino FR5 runs pre-made camera moves (the horizon stays
level) while `sw/livestream.py` records. The app never creates or edits a
trajectory: it only plays motions that were published beforehand. The full
design is in `docs/design/feature/fairino-python-basic-control.md`.

An optional second backend plays motions through ROS 2, with collision checks, and
can aim a motion at the people in front of it. It has only been run on the
simulator so far: see [the runbook](docs/runbooks/ros-motion.md) and the
[plan](docs/design/feature/moveit2-target-aware-trajectories.md).

Watermarking derives slow-motion windows from the selected motion's published
trajectory. Set `slow_motion_percent` in `sw/livestream_config.json` (for
example, `70`) to slow the centered 70% of every interval between consecutive
keyframes. The compiled duration and robot pre-roll are accounted for
automatically.

### Making a motion (`motionctl`)

```bash
M="uv run python -m sw.robot.motionctl"
$M new NAME --template first_test --tool 1 --interpolation joint
$M capture NAME --t 0 --reset --ip 192.168.58.2   # jog to each keyframe, then capture
$M capture NAME --t 2 --ip 192.168.58.2
$M goto NAME --keyframe 1 --ip 192.168.58.2  # move to keyframe index 1, then jog
$M goto NAME --t 2 --ip 192.168.58.2          # equivalent exact-time selector
$M validate NAME --ip 192.168.58.2                # kinematics only; nothing moves
$M fit NAME --write                               # fastest timing within the limits
$M compile NAME --ip 192.168.58.2
$M simplay NAME                                   # optional preview on the simulator
$M play NAME --ovl 25 --ip 192.168.58.2           # operator test on the robot (asks YES)
$M play NAME --ovl 25 --start-ovl 10 --ip 192.168.58.2  # same, move to the start at 10% (default 25)
$M publish NAME --ovl 100 --ip 192.168.58.2       # upload + write motion.json
$M list --check --ip 192.168.58.2
$M deploy NAME [NAME...] | --all                 # re-upload committed programs (no validate/compile)
```

**Portrait motions** hold the camera rolled +90° about its optical axis
(image-x down, image-y left), turned by the wrist with the same camera tool:
`$M new NAME ... --format portrait`, or draft one from a joint-mode landscape
motion with `$M derive NEW --from NAME --format portrait --wrist J4OFF J5OFF`,
then validate as usual. See `docs/design/feature/fairino-control-2.md`.

Capture, validate and compile against the robot that will play the file
(`--ip 192.168.58.2`). The simulator's arm model is about 28 mm off the real
robot's, and the controller rejects files computed on it.

### In the app

```bash
uv run python -m sw.livestream               # with the robot (IP from the config)
uv run python -m sw.livestream --no-robot    # recording only
```

1. At startup the app checks every published motion on the controller (its
   MD5 hash). A motion that fails stays visible but disabled; hover over it to
   see why.
2. Click a motion and confirm: it is loaded. **The robot does not move.**
3. **Move to Start** (orange while the robot is not at the start pose) moves
   the robot at 25 % speed. While it moves, the same button reads **Stop robot**.
4. **Start recording** with a motion selected checks that the robot is at the
   start pose, starts the GoPro, waits `pre_roll_s`, plays the motion, and stops
   recording `post_roll_s` after it ends. **Stop recording** during a motion
   stops the robot first. Closing the window stops the robot.
5. After a robot error, the button reads **Clear fault**. With "No motion"
   selected, recording works as before.

### Safety rules

- Nobody in the cell while the robot moves; keep the e-stop in hand. The
  physical e-stop is the primary safety device.
- Do not run the app while publishing motions.
- Re-run `publish` after changing a motion: the app refuses a controller file
  whose MD5 differs from `motion.json`.

### Config keys (`sw/livestream_config.json`)

- `"motion"`: the selected motion, or `""` for none.
- `"robot"` (all optional): `{"ip": "192.168.58.2", "start_tolerance_deg": 0.5,
  "move_to_start_speed_pct": 25, "safe_default_speed_pct": 10,
  "pre_roll_s": 0.5, "post_roll_s": 1.0, "auto_stop_after_motion": true}`.

## Two cameras (FPV + TPV)

The **FPV** camera (first person view) is the GoPro on the robot; it films the
subject and is required. The optional **TPV** camera (third person view) is a
GoPro on a tripod that films the robot. Either model (HERO10, HERO13) can fill
either role. Design: `docs/design/feature/double-camera-recording.md`.

The TPV camera never holds up the FPV camera: it runs on its own thread, and if
it is missing, hangs or fails, the app records with the FPV camera alone.

### Setup

1. Plug both cameras in over USB.
2. Put the TPV camera's serial (at least its last 3 digits) in
   `tpv_camera.serial`, or pass `--tpv-serial`. Without it the app runs
   FPV-only and logs what to set.
3. The FPV camera is found automatically (the one that is not the TPV camera);
   set `fpv_camera.serial` or `--fpv-serial` to pin it.

```bash
uv run python -m sw.livestream --tpv-serial 123          # both cameras
uv run python -m sw.livestream --no-tpv                  # FPV only
uv run python -m sw.livestream --fpv-model hero13 --fpv-serial 456 --no-tpv
```

### In the window

- Both previews show side by side or stacked, whichever is bigger. The
  **TPV preview** checkbox turns the TPV camera's preview stream off (and back
  on); the FPV preview then fills the area.
- The TPV row shows the TPV camera's state. **Reconnect TPV** appears after a
  failure and **Reset TPV** when it stopped answering; both work only between
  takes.
- **Pre-roll start** starts only the TPV camera, while the director prepares
  the scene. **Start recording** then starts the FPV camera (and the motion) as
  usual, in the same take. **Cancel pre-roll** discards it. A forgotten
  pre-roll is cancelled after `preroll_max_s`.
- Without a pre-roll, Start recording starts both cameras.
- Files: `<stamp>_fpv_<GX…>_original.mp4` (watermarked and uploaded as before),
  `<stamp>_tpv_<GX…>_original.mp4` (downloaded after the FPV file, never
  uploaded), and `<stamp>_take.json`, the take manifest the renderer reads
  (times, files, errors, and how much TPV pre-roll to cut).

### Config keys

- `"fpv_camera"` (optional): `{"model": "hero10", "serial": null, "port": 8554,
  "beeps": "high"}`.
- `"tpv_camera"`: `{"enabled": true, "model": "hero13", "serial": "123",
  "port": 8556, "label": "TPV camera", "preview": true,
  "pause_preview_while_recording": true, "video_mode": {...},
  "preroll_keep_s": 2.5, "preroll_max_s": 120,
  "deadlines_s": {"connect": 40, "start": 5, "stop": 8, "preview": 5}}`.
  `video_mode` is the TPV camera's fixed recording mode (the window's mode rows
  are the FPV camera's). `preroll_keep_s` (0–10 s, `--tpv-preroll-keep`) is how
  much pre-roll the rendered video keeps; it is stored in every manifest.
- `"beeps"` in either block: `"off"`, `"low"`, `"medium"`, `"high"`, or `null`
  to keep the camera's own setting. It is set every time the camera connects.
  By default only the FPV camera beeps (`"high"`), to warn the people near the
  robot when a shot starts and ends, and the TPV camera is silent (`"off"`).
  The HERO13 cannot mute its beeps over USB, so `"off"` on a HERO13 means
  `"low"`, with a warning in the log.
  The HERO13 also plays no start beep when recording is started over USB (only
  the stop beep), so use the HERO10 as the FPV camera if the start beep matters.
- `"anti_flicker"` in either block: `"60Hz"`, `"50Hz"`, or `null` to keep the
  camera's own setting. It is the mains frequency of the lights (Korea: 60 Hz,
  the default for both cameras) and is set every time the camera connects, so
  the auto exposure stays in step with the lights. It cannot help at frame rates
  whose frame time is shorter than the lights' pulse (120 fps and up under
  60 Hz lights): use 30 or 60 fps where the ceiling lights show.
