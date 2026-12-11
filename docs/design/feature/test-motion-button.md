# Design: a "Test motion" button

> Status: v2, 2026-12-11, approved (decisions in §7). Branch: `hotfix/screen-html`.
>
> Goal: play the selected motion on the robot with no recording, no
> download, no render, no upload, no customer screen and no QR. It is for
> showing the robot moving while nobody is in the booth, and for checking a
> motion.

---

## 1. How it works today

A motion only runs as part of a recording. With a motion selected, **Start
recording** goes through `sw/robot/ui_state.py`, a pure state machine:

```
IDLE ─record─▶ PREPARING ─▶ STARTING_RECORDING ─▶ PRE_ROLL ─▶ RUNNING ─▶ POST_ROLL ─▶ STOPPING ─▶ IDLE
              (auto mode,   (FPV camera starts;   (timer)     (robot    (timer)       (camera stops;
               ProgramLoad)  TPV, take, customer               plays)                  download, render,
                             screen session open)                                      upload, customer screen)
```

The camera, the take files, the TPV camera and the customer screen are all
started by `_start_recording` and finished by `_on_recording_stopped`, which
the app calls from the `START_RECORDING` and `STOP_RECORDING` actions. The
robot itself only gets `PREPARE`, `RUN` and `STOP_ROBOT`.

The **Move to Start** button is the one robot action that runs on its own,
outside a recording: `IDLE ─▶ MOVING_TO_START ─▶ IDLE`, and while it moves
the button turns into a red **Stop robot**.

## 2. What changes

A **Test motion** button next to **Move to Start**. It takes the same short
path as Move to Start, but plays the motion:

```
IDLE ─test─▶ TESTING ─motion done─▶ IDLE      (the arm ends at the motion's last pose)
                     ─motion failed─▶ FAULT or IDLE, as after any failed motion
                     ─Stop pressed─▶ TESTING until the robot reports it stopped
```

- **Enabled** when the robot is IDLE, a motion is selected, the arm is at
  that motion's start, nothing is recording or downloading, and no TPV
  pre-roll is running. Otherwise it is disabled. When the arm is not at
  the start, the status line says "Press Move to Start" (as Start recording
  does today), and Move to Start is the orange button.
- **While the motion plays**, the button turns into a red **Stop test**.
  Start recording, Move to Start and the motion buttons are disabled.
- **Nothing else is touched**: no camera command, no take folder, no consent
  file, no customer-screen session, no QR, no journal line. The preview
  stays on.
- **Same safety as a recording**: the runner's watchdog (1.5 × the motion's
  duration plus a margin) stops the robot if the program hangs, and a failed
  motion stops the robot and goes to FAULT if the runner faulted.

## 3. State machine changes (`sw/robot/ui_state.py`)

- New state `TESTING`, new event `TEST_PRESSED`, new action `TEST_RUN`
  (argument: the motion name).
- `IDLE` + `TEST_PRESSED`, with a motion selected:
  - at start → `TESTING`, actions `TEST_RUN`, status "Testing '<motion>'…";
  - not at start → stays `IDLE`, status "Not at start of '<motion>' … Press
    Move to Start.".
- `TESTING` + `MOTION_DONE` → `IDLE`, status "Test of '<motion>' done. Press
  Move to Start to test or record again."
- `TESTING` + `MOTION_FAILED` → `_after_failure(ctx)` (FAULT if the runner
  faulted, else IDLE), actions `STOP_ROBOT`, status "Test failed: …".
- `TESTING` + `STOP_PRESSED` → stays `TESTING`, action `STOP_ROBOT`; the
  run then ends with `MOTION_DONE` or `MOTION_FAILED` as above.
- `CLOSE` from `TESTING` behaves as from any state (stop the robot, close the
  runner).

`TEST_RUN` is a separate action from `RUN` on purpose. `RUN`'s completion
handler (`_on_motion_done`) measures where the motion starts in the clip
from the last shutter time; a test has no shutter, and must not overwrite
the offset of a real take.

## 4. App changes (`sw/livestream.py`)

- The button: a `tk.Button` "Test motion" added to the controls row right
  after Move to Start, only when there is a robot (`motion_runner` is set).
- `_on_test_button`: in IDLE sends `TEST_PRESSED`; in TESTING sends
  `STOP_PRESSED`.
- `_do_robot_action` for `TEST_RUN`: `runner.run(name)` on the robot worker,
  then `MOTION_DONE` or `MOTION_FAILED`. Exactly what `RUN` does, without the
  timing prints and the clip offset.
- `_update_robot_controls`: label, color and enabled state per §2;
  `_record_allowed_by_robot` and `_can_change_motion` treat `TESTING` as busy.

## 5. Tests

- `sw/tests/test_robot_ui_state.py`: each transition in §3, including test
  pressed when not at start, with no motion, and from every non-IDLE state
  (ignored).
- `sw/tests/test_livestream_robot.py` (fake runner and camera): pressing Test
  motion runs the motion with **no** camera call, no take, no customer-screen
  event; Stop test stops the robot; Start recording is disabled during the
  test; a failure during the test ends in FAULT and Clear fault works.

## 6. Phases

1. State machine and its unit tests.
2. The button in the app, and the app tests.
3. By hand, on the robot: test a landscape and a portrait motion; press Stop
   test mid-motion; check that Start recording works right after Move to
   Start.

One commit per phase, tests green each time.

## 7. Decisions (2026-12-11 review)

1. **One run** per press; no loop.
2. **No automatic return to start**: the arm stays at the motion's last
   pose, and the operator presses Move to Start.
3. The label is **Test motion**.
