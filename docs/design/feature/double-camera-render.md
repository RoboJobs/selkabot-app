# Design: one video from two cameras (robot camera + tripod camera)

> **Progress (2026-12-10):**
> - Step 1 (offset from metadata) is implemented: `1be3f47`, `efb87d0`.
> - **Open, to do later:** (a) the rig measurement of step 2, at least five
>   two-camera takes compared with `sw/take_sync_check.py`. Only one post-fix
>   take exists so far (`videos/synctest/20261210_054004`, timecode − sound =
>   −0.085 s). It was blocked by the HERO13's battery. (b) Re-setting the
>   clocks between takes, which needs a new TPV command and an FPV hook.
> - Timecode labels (solved 2026-12-10): the labels were read at the nominal
>   rate (120, 60, 30 fps). Non-drop-frame NTSC labels count real frames at the
>   exact rate (120000/1001), so read that way they ran 0.1 % of the time of day
>   slow: 20 s at 05:40, 39 s at 11:00. With both cameras on non-drop labels the
>   error cancelled; once the TPV switched to 1080p 29.97 fps (drop-frame labels,
>   which stay on the clock) the two disagreed by 30-34 s and the hardware takes
>   fell back to FPV-only. Read at the exact rate, every label is within a second
>   of its file's creation time, and every hardware take's offset lies inside
>   its shutter window (105145: 9.01 s, 105829: 9.03 s, 110928: 6.72 s).
> - HERO10 beep error on connect: the FPV camera was sent a beep volume it
>   already had, and it refused the write. The connect now reads the setting
>   first and skips the write when it matches.
> - Step 3 (shot planner, `sw/render_plan.py`) is implemented: `5b1cad2`.
> - Step 4 (the two-camera MLT project, `sw/shotcut_shots.py`) is implemented:
>   `1c1093c` (4a) and the melt tests (4b). A rendered test project matches the
>   planned frame count and plays the planned camera in each stretch. Audio fades
>   need at least two frames to ramp; a single-frame fade silenced the output.
> - Step 5 (app integration) is implemented: `sw/two_camera.py` (settings,
>   waiting for the TPV clip, the render, `python -m sw.two_camera <take.json>`),
>   a single protected step in the post-processor with the FPV-only fallback,
>   and the "Two-camera video" checkbox. Tests inject each failure. A two-camera
>   render of a test take was checked end to end with melt.
> - Step 6 (review on real videos) needs the operator, see the pending list.
> - Postponed (nice to have, not needed for the first release):
>   (c) re-setting the clocks between takes (drift is about 0.1 s per hour, and
>   the clocks are set on every connect); (d) combining multi-part takes, which
>   fall back to the FPV clip alone until then.

> Status: v5, after the architecture review of 2026-12-10 (see "Review
> response" at the end). Nothing is implemented yet. Branch:
> `feature/double-camera-shotcut-pipeline`.
>
> This document is written for a reviewer who doesn't know the code. Part 1
> explains the setup and how videos are made today. Parts 2 and 3 are the
> plan. Code-level notes are collected at the end.

---

## Part 1 — Background

### The setup

A customer stands in front of a robot arm. A GoPro camera is mounted on the
end of the arm. When the operator presses **Start** in the desktop app
(`sw/livestream.py`), the camera starts recording and the arm plays a
pre-programmed camera move, called a **motion** (for example "up, down, up").
When the motion ends, the recording stops. The app then downloads the video,
edits it automatically, uploads it, and shows the customer a QR code that
links to the finished video.

The camera on the arm films the customer, so the finished video never shows
that a robot made it. To fix that, a **second GoPro on a tripod** now films
the robot from a few metres away. The previous branch
([double-camera-recording.md](double-camera-recording.md)) made the app
record and download both cameras. This branch combines the two recordings
into the customer video.

### Terms used in this document

| Term | Meaning |
|---|---|
| **FPV camera** | "First person view": the camera on the robot arm. It films the customer, and its footage is the main content of the video. |
| **TPV camera** | "Third person view": the camera on the tripod. It films the robot at work. It is optional: the app also works with the FPV camera alone. |
| **Take** | One recording session: one press of Start. It produces one FPV clip and, if the TPV camera is used, one TPV clip. |
| **Pre-roll** | Before pressing Start, the operator can press **Pre-roll start**. That starts *only* the TPV camera, so it films the scene being prepared (the "director" setting up the shot) before the robot moves. The FPV camera starts later, when Start is pressed. |
| **Take manifest** | A small JSON file saved with each take (`<stamp>_take.json`). It records when each camera started and stopped, which files belong to the take, and any errors. It is the handoff between recording and editing. |
| **Keyframes** | A motion is defined by a few poses at given times, e.g. "at 0 s here, at 1.7 s there, at 3.4 s back". These are the keyframes. The robot moves smoothly between them, and often turns or briefly slows down at them. |
| **Slow-motion windows** | The edit plays parts of the FPV video slowed down (e.g. at 30 % speed). These parts are computed from the keyframes: the middle part of each stretch between two keyframes is slowed, and a configurable percentage (`slow_motion_percent`) sets how much of the stretch that is. The parts around each keyframe stay at normal speed. |
| **Shotcut / melt** | Shotcut is a free video editor. Its rendering engine, *melt*, reads an editing project file (`.mlt`, XML) and renders the video. The app writes such a project file for each video and has melt render it, so every edit can also be opened and changed in Shotcut by hand. |
| **Cut-away** | A short shot from the TPV camera placed in the middle of the FPV footage. |

### How a customer video is made today (FPV camera only)

1. **Record:** the FPV camera records the take, and the robot motion starts
   about 0.5 s after the recording starts.
2. **Download:** the FPV clip is copied to the computer. The QR code is shown
   right away, because its link is known before the video is finished.
3. **Edit** (the "Shotcut pipeline", `sw/shotcut_pipeline.py`):
   - each clip is first converted to the output format (1080p at 30 fps);
   - a still image fades into the video at the start, and out at the end;
   - the slow-motion windows of the selected motion are applied;
   - watermarks are added, plus optional "camera flash" light effects;
   - optionally, a music soundtrack replaces the camera's sound.

   The pipeline writes the Shotcut project, and melt renders it to
   `..._watermarked.mp4`.
4. **Upload:** the video is uploaded, and the QR link starts working.

The TPV clip is downloaded too, but **today nothing uses it**.

### Why the two clips need syncing

The two cameras start recording at slightly different moments, especially
with a pre-roll, where the TPV camera starts seconds earlier. To cut from one
camera to the other at the same moment of the action, the edit must know how
far apart the two clips start: the **offset**. For example, if the TPV clip
started 0.84 s before the FPV clip, the moment 2.0 s into the FPV clip is
2.84 s into the TPV clip.

Today the offset is only estimated, from when each camera answered its
start command. That estimate can be wrong by up to about ±0.85 s, because one
camera takes up to 1.3 s to answer. That's not precise enough for clean cuts.

---

## Part 2 — Measuring the offset from the cameras' own metadata

This finishes the last open check of the previous branch. The target is an
error of **0.1 s or less**, which is fine for this use. The previous plan was
to measure it with a hand clap seen by both cameras. Instead, the cameras'
own metadata is used, so no clap is needed.

### What the cameras record

Every GoPro video file stores a **timecode**: the time of day, according to
the camera's internal clock, at which the first frame was recorded, down to
the frame. A real take from 2026-12-10 (the HERO13 was on the robot that
day):

| Clip | Timecode in the file | Frame rate | Start time |
|---|---|---|---|
| FPV | `02:45:33:025` | 120000/1001 (119.88) | 33.209 s past 02:45 |
| TPV | `02:45:32:22` | 60000/1001 (59.94) | 32.367 s past 02:45 |

So the TPV clip started **0.842 s** before the FPV clip. That agrees with
when the cameras answered their start commands (0.891 s apart) to within
0.05 s, a good sign.

These labels must be read at the cameras' exact frame rate (see point 4
below). Read at the nominal rate, they seemed to lag the clock by 20-40 s.

### What can make it wrong, and the fixes

1. **The camera clocks are set only to the whole second.** When the app
   connects to a camera it sets the camera's clock from the computer's
   clock, but the command only takes whole seconds. So each camera's clock
   can be up to 1 s behind, and the two cameras can disagree by up to 1 s.
   (On the take above both cameras happened to be set within the same
   second, so it didn't show.)
   **Fix:** send the clock command right after the computer's clock ticks
   over to a new second.
2. **The clock command can arrive late.** A camera that is busy (for
   example still finishing a file) can take hundreds of milliseconds to
   answer, which puts its clock off by that much.
   **Fix:** time each clock command. If the camera took longer than
   **150 ms** to answer, send it again at the next second, up to 2 more
   times. The manifest records when each camera's clock was set and how long
   the command took, so a bad setting is visible afterwards.
3. **Camera clocks drift apart over time.** It's typically a few hundredths
   of a second per hour, and the app runs for hours.
   **Fix:** set both clocks again between takes, once the downloads have
   finished and the cameras are idle. As with all TPV commands, this can
   never delay the FPV camera.
4. **Reading the timecode wrongly.** A timecode is a frame count since
   midnight, written as HH:MM:SS:FF at the nominal rate. The true time is that
   frame count divided by the exact rate (120000/1001, not 120). A "non-drop"
   label (`:`) is the plain count, and it runs 0.1 % slow against the clock. A
   "drop-frame" label (`;`) skips two frame numbers per 30 fps each minute,
   except every tenth minute; those are removed before dividing. The GoPros
   write non-drop at 119.88 and 59.94 fps, and drop-frame at 29.97 fps. Reading
   the labels at the nominal rate made a HERO10 at 119.88 fps and a HERO13 at
   29.97 fps disagree by 30-34 s. The frame number itself is precise to 1/30 s
   at worst.

Expected error after the fixes: **about 0.05 s**.

### When the offset is trusted (and what happens otherwise)

The timecode offset is used only if all of these hold:
- both clips have a timecode;
- both cameras' clocks were set this session, with a fast-enough answer;
- the offset agrees with the start-command timing.

  The tolerance for that last check is the camera-answer window plus
  `TIMECODE_MARGIN_S` = 0.1 s, the accuracy target. Set after the first three
  measured takes (2026-12-10): every good offset lies inside the window, and the
  take with the 0.66 s clock error lies 0.17 s outside it, so 0.1 s rejects it.
  Revisit once the five-take measurement is complete.

**If any check fails, the video is rendered from the FPV camera alone**, as
today. The rough start-command estimate is **never** used to cut between
cameras, because its error (up to ±0.85 s) would produce visibly
out-of-sync cuts. The manifest still records that estimate for diagnostics
and for the check above.

### Checking the result without a clap

A small command-line tool (`sw/take_sync_check.py`) checks finished takes.
For each take it:

- shows the timecode offset, the start-command estimate, and whether the
  offset passed the checks above;
- independently **lines up the two clips' sound** (robot motors, voices,
  room noise) to find the offset a second way, and shows how far the two
  methods disagree. This needs no clap: any sound heard by both cameras
  works. It is only a check; the edit never depends on it.

**Done when:** on at least 5 real takes, the timecode offset and the sound
offset agree within 0.1 s.

---

## Part 3 — Combining both cameras in the customer video

### The idea in one picture

```text
 customer video:
 ┌──────────── TPV ────────────┬─────────── FPV ─────────────┬─ TPV ─┬──── FPV ────┐
 │ preparation · robot starts  │ from FPV's first frame:     │ cut-  │ continues   │
 │ (pre-roll, ~2.5 s + 0.5 s)  │ normal → SLOW → normal      │ away  │ where it    │
 │                             │                             │ (1 s) │ paused …    │
 └─────────────────────────────┴─────────────────────────────┴───────┴─────────────┘
```

Most of the video stays FPV footage, since that's what the customer paid
for. The TPV camera adds an opening shot showing the robot, plus at most two
short glimpses of the robot at work.

### The rules

**1. Opening shot: the tripod camera.**
- The video opens on the TPV clip: the last **2.5 s before the robot
  starts moving** (the preparation; this value, `preroll_keep_s`, is a
  setting).
- It continues briefly into the motion: **0.5 s by default** (setting
  `intro_motion_s`, 0–1 s, which can be set differently per motion).
- If the TPV camera recorded less preparation (no pre-roll was used), the
  opening starts at the TPV clip's first frame.
- If the TPV clip doesn't cover the moment the robot starts moving at all,
  there is no opening shot.

**2. Then the robot camera, from its very first frame.**
- After the opening, the video cuts to the FPV clip **from its start**,
  which is usually just before the robot starts moving. It does *not* jump
  to the moment where the opening left off.
- So the first instant of the motion is seen twice, first from the tripod
  and then from the robot. That is intended.

**3. Slow motion always shows the robot camera.** The slow-motion windows
stay on the FPV footage, exactly as today.

**4. Cut-aways go between the slow-motion windows.**
- A cut-away is **centred on an interior keyframe** of the motion (not the
  first or last one), where the arm turns or pauses. The keyframe must lie in
  a normal-speed stretch, not inside a slow-motion window. With 0 % slow
  motion every interior keyframe qualifies; with 100 % none does.
- The stretch before the first slow-motion window is left alone, because the
  opening just showed it.
- At most **2 cut-aways**, of **1 s** each.
- **Tripod share:** the tripod footage may be at most **15 %** of the video
  after the opening. That is the cut-aways' total length divided by the
  length of everything after the opening, cut-aways included. In the worked
  example: 1.0 s out of 10.1 s.
- Cuts are at least 3 s apart.
- Each FPV piece around a cut-away must be at least 0.4 s long, to avoid a
  flicker of very short shots. When a stretch is too short for that, it gets
  no cut-away.
- When there are more candidates than allowed, the keyframes in the longest
  normal-speed stretches win (the earlier one on a tie).
- Every cut-away is checked after its frame snapping, in this order: the FPV
  pieces on both sides, the spacing, the TPV clip covering it, and the share.
- **Special cases:**
  - **No slow motion** (0 %): the whole clip after the motion starts is one
    normal-speed stretch. The cut-aways go at the motion's inner keyframes
    (not the first or last one), because that's where the arm turns.
  - **All slow motion** (100 %): there are no normal-speed stretches, so
    there are no automatic cut-aways. A motion can still place some by hand
    (rule 6).
  - **A cut-away the TPV clip doesn't cover** (the TPV camera started late
    or stopped early): that cut-away is dropped.

**5. How a cut-away works: the robot camera pauses, then resumes.**
Say a cut-away is placed at the moment 2.2 s into the FPV clip:

```text
 FPV up to 2.2 s  →  TPV showing 1.7 s … 2.7 s (in FPV time)  →  FPV from 2.2 s on
```

- The tripod shows the second around that moment, then the robot camera
  carries on exactly where it paused.
- The moment around the cut is seen twice, from two viewpoints, and each
  cut-away makes the video 1 s longer.
- This was chosen over a plain replacement, which keeps time continuous.

**6. Everything depends on the motion,** like the slow-motion windows: the
cut-away positions come from the motion's keyframes and the current
`slow_motion_percent`. When the automatic choice isn't good for a motion, an
optional per-motion file (`render.yaml`, next to the motion's files) can
override it. It has only three settings:
- the opening length (`intro_motion_s`);
- the cut-away moments (`cutaways`: a list of times, or `false` for none);
- the horizontal crop position for portrait videos (`tpv_crop_x`).

A hand-placed cut-away that falls inside a slow-motion window, or too close
to one, is rejected with a log message, and the automatic rules are used
instead. Unknown keys are rejected too.

**7. All timing is done in whole output frames.** Every candidate cut is
first rounded to the output's frame grid (1/30 s), and only then checked
against the minimum shot length and the spacing rules. So rounding can never
make a shot shorter than the minimum.

### A worked example

The real 2026-12-10 take with the motion `updownup_land`:
- keyframes at 0, 1.7 and 3.4 s;
- the robot starts moving 0.49 s into the FPV clip, which is 5.16 s long;
- 50 % slow motion at 30 % speed;
- a TPV pre-roll of at least 2.5 s is assumed.

The slow-motion windows fall at 0.91–1.76 s and 2.61–3.46 s of the FPV clip.

| Shot | Camera | Part of the FPV clip (seconds) | Length in the video | What it shows |
|---|---|---|---|---|
| 1 | TPV | −2.01 → 0.99 | 3.00 s | preparation, then the first 0.5 s of motion |
| 2 | FPV | 0.00 → 0.91 | 0.91 s | robot camera from its first frame |
| 3 | FPV, slow | 0.91 → 1.76 | 2.83 s | first slow-motion window |
| 4 | FPV | 1.76 → 2.20 | 0.43 s | |
| 5 | TPV | 1.70 → 2.70 | 1.00 s | cut-away around the middle keyframe |
| 6 | FPV | 2.20 → 2.61 | 0.40 s | robot camera resumes where it paused |
| 7 | FPV, slow | 2.61 → 3.46 | 2.83 s | second slow-motion window |
| 8 | FPV | 3.46 → 5.16 | 1.70 s | end of the motion, then the arm at rest |

(Times are rounded to whole frames. Negative times are before the FPV camera
started, when only the TPV camera was recording. The TPV shots are shown in
FPV-clip time here for readability. The planner hands the renderer each
shot's range in its own clip's time: shot 5 is 2.54 → 3.54 s of the TPV clip.)

What this shows:
- The tripod share after the opening is 1.0 s out of 10.1 s, or 10 %.
- This motion has only one interior keyframe (the last one marks the end of
  the motion), so only one cut-away is possible. The 15 % limit matters for
  motions with more keyframes: a second cut-away here would be 2.0 s out of
  11.1 s, or 18 %, above the limit.
- Shot 6 is exactly at the 0.4 s minimum after rounding. Motions with
  shorter normal-speed stretches get no cut-away there, unless their
  `render.yaml` places one by hand.

### What else the edit has to handle

- **Fades and watermarks:** the opening still image fades into the first
  shot (now the tripod view), and the closing still fades out of the last
  shot. Watermarks stay on the whole video.
- **Camera flash effects:** these are meant to look like the camera on the
  robot, so they only appear on FPV shots. Each flash period is cut to the
  FPV shots it overlaps: any part that would fall on a tripod shot is
  dropped, and the rest moves with the FPV footage on the new timeline. A
  flash never spans a cut-away.
- **Brightness:** the existing brightness setting applies to the FPV
  footage. A separate one (`tpv_exposure`) is added for the tripod footage,
  because the tripod camera faces a different way.
- **Portrait videos:** some motions produce portrait (vertical) videos,
  while the tripod films landscape. The tripod clip is then cropped to a
  vertical slice **from its full 4K frame** before it is scaled down, so the
  slice keeps full sharpness. Cropping after scaling to 1080p would mean
  enlarging a narrow strip about 1.8×. The horizontal position of the slice
  can be set per motion (`tpv_crop_x`).
- **Sound:**
  - With a music soundtrack (the current setup), the music plays throughout
    and the cuts don't affect it.
  - Without one, each shot uses its own camera's sound, with a short fade
    (about 20 ms) at every cut so there are no clicks. The repeated moments
    are heard twice. That's acceptable, because the soundtrack is the normal
    setup.
- **Different camera settings:** the FPV camera records 4K at 120 fps and
  the TPV camera 4K at 60 fps. Both are converted to the output format
  first, as the FPV clip already is today.

### The tripod camera can never cost the customer their video

**The customer video must never depend on the tripod camera.** This is
guaranteed by how the work is structured, not just intended:

- **Everything that touches the TPV clip runs inside one protected step:**
  waiting for it, checking the file, reading its timecode, checking the
  offset, converting it, planning the shots, and the two-camera render
  itself.
- **If anything in that step fails, the video is rendered from the FPV
  camera alone**, exactly as today, and the log says why. That covers:
  - no TPV camera, or the two-camera video turned off;
  - the TPV recording or download failed;
  - the TPV file is truncated, empty or unreadable;
  - the offset is missing or fails its checks;
  - the conversion fails, or melt fails on the two-camera project.
- Tests inject each of these failures and check that a valid FPV-only video
  still comes out.
- A second safeguard: for a take without a TPV clip, the generated Shotcut
  project must match today's. A test compares the two as parsed XML, so
  harmless formatting changes don't break it.

### When the video is rendered (decided)

- The TPV clip is downloaded *after* the FPV clip, so that the tripod camera
  can never delay the main one. That takes about 10 s more.
- The two-camera edit needs both files, so the customer video is ready
  **about 10 s later than today**. The QR code still appears immediately.
- The edit waits up to 300 s for the TPV clip, then renders FPV-only. (The first
  hardware test took about 3 minutes to download a 4K TPV clip, so 60 s was too short.)
- The rejected alternative was to render an FPV-only video first and replace
  it later. That renders every take twice, and a customer opening the link
  early would see the FPV-only version.
- A command-line option re-renders a single take afterwards, e.g. after
  adjusting a motion's `render.yaml`.

### What the take manifest stores, and what the renderer decides

The manifest stays a **record of what happened during the recording**:
- when each camera started and stopped, and its files;
- each clip's timecode;
- when each camera's clock was set, and how long the command took;
- the measured offset and whether it passed the checks;
- the `preroll_keep_s` value that was configured for the take.

The **editing choices** are made by the renderer, from those facts and its
settings: where the opening starts (counting back from the robot's motion
start), the shot list, and the cut-aways. Changing an editing setting and
re-rendering an old take therefore just works.

When re-rendering, `preroll_keep_s` defaults to the value stored with the
take, and the re-render command can override it.

The manifest field `tpv_trim_s` was written by the previous branch. Under
the old rule, it counts back from the FPV camera's start. It keeps that
meaning and stays in new manifests, so older tools and files still agree
with each other. The renderer simply ignores it. No meaning changes, so the
manifest's version number stays the same.

### Settings

All in `sw/livestream_config.json`, all optional. An invalid value is
logged, and the default is used instead.

| Setting | Default | Meaning |
|---|---|---|
| `enabled` | true | Make two-camera videos. The app's "Two-camera video" checkbox saves this. |
| `intro_motion_s` | 0.5 s | How much of the motion the opening shows (0–1 s). |
| `cutaway_s` | 1.0 s | Length of each cut-away. |
| `max_cutaways` | 2 | Most cut-aways per video. |
| `max_tpv_share` | 15 % | Most tripod footage after the opening (see rule 4). |
| `min_shot_s` | 0.4 s | Shortest FPV piece allowed next to a cut-away. |
| `min_cut_spacing_s` | 3 s | Least time between two cut-aways. |
| `tpv_exposure` | 0 | Brightness change for the tripod footage, in stops. |
| `tpv_wait_s` | 300 s | Longest wait for the TPV clip before rendering FPV-only. |

`preroll_keep_s` (2.5 s) already exists in the TPV camera settings. In the
render, it counts back from the moment **the robot starts moving**.

---

## Plan of work

Each step is one commit, with all tests passing.

1. **Offset from metadata:**
   - read the timecodes (exact frame rates, both timecode formats);
   - set the clocks at the second, with timing and retries, and again
     between takes;
   - store the timecodes, clock-setting details and checked offset in the
     manifest;
   - the checking tool (offsets and the sound check; no side-by-side video).
2. **Measure on the real rig (operator):** at least 5 takes with both
   cameras and motions, checked with the tool. Record the results, and
   tighten the offset check's tolerance to what is measured.
3. **Shot planner:** the rules of Part 3 as a self-contained, fully tested
   piece of code. It takes a take, a motion and the settings, and returns
   the list of shots, each with its range in its own clip's time. Tests
   cover the worked example, 0 %, 50 % and 100 % slow motion, no pre-roll,
   short TPV clips, the share and spacing limits, frame rounding, portrait,
   and `render.yaml` validation. No video is involved.
4. **Rendering two cameras:**
   - **4a:** the Shotcut project writer takes the shot list, with two
     cameras, per-camera brightness, the portrait crop from the 4K frame,
     and audio fades at cuts. Includes the FPV-only comparison test.
   - **4b:** move the flash effects onto the new timeline (FPV shots only),
     and real melt renders of short synthetic clips.
5. **Hook it into the app:**
   - the protected TPV step with its FPV-only fallback, and the tests that
     inject each failure;
   - waiting for the TPV clip;
   - the checkbox, the settings, and the re-render option.
6. **Review real videos (operator):** render takes of each motion, adjust
   the defaults and any per-motion `render.yaml`, and record the results.

Later, if needed: a side-by-side sync check video, and a continuous
"replace" style of cut-away.

## Decisions log

| # | Decision (2026-12-10) |
|---|---|
| 1 | A cut-away pauses the robot camera and resumes it where it left off. The moment around the cut is seen twice, and the video gets longer. A continuous "replace" style is not planned for now. |
| 2 | The opening is the tripod pre-roll plus up to about 1 s of motion (default 0.5 s). Then the robot camera plays **from its first frame**, not from the matching moment. |
| 3 | At most **2** cut-aways, and at most **15 %** tripod footage after the opening (the cut-aways divided by everything after the opening, cut-aways included). |
| 4 | No tripod closing shot (of the robot settling) for now. |
| 5 | The opening's `preroll_keep_s` counts back from **the moment the robot starts moving**. This is a render rule; the manifest's meaning is unchanged. |
| 6 | The render waits for the TPV clip, up to 300 s, then renders FPV-only. The customer video is ready about 10 s later than today, in exchange for a single render. |
| 7 | (review) Only a timecode offset that passes its checks may be used to cut between cameras. Otherwise the video is FPV-only; the start-command estimate is never used for cuts. |
| 8 | (review) Every TPV-related step runs inside one protected step that falls back to an FPV-only render on any failure, and tests inject those failures. |
| 9 | (review) The manifest records facts only; the renderer computes the opening start and the shots. `tpv_trim_s` keeps its old meaning and is ignored by the renderer, so there is no schema version change. |
| 10 | (review) Rounding to frames happens before the shot-length checks. Shots carry their range in their own clip's time. The 0 % and 100 % slow-motion cases and TPV clips that don't cover a cut are handled explicitly. |
| 11 | (review) Flashes are clipped to FPV shots; the portrait crop is taken from the 4K frame; audio gets short fades at cuts; `render.yaml` is limited to three settings and validated. |
| 12 | (review) The side-by-side check video is deferred; step 4 is split into 4a and 4b. |

## Review response

The architecture review (2026-12-10) raised six points and three
simplifications. All are accepted, with these refinements:

| Review point | Response |
|---|---|
| 1. Sync accuracy | **Accepted.** The clock command is timed and retried above 150 ms; exact frame rates and both timecode formats are handled; the start-command estimate is no longer a fallback for cuts. The ~10 s bias was seen on two *different* models with different frame rates, which is evidence that it is shared, but step 2 still verifies it independently by sound. The offset check is tightened once step 2 has measured real takes. |
| 2. "Never depend on TPV" | **Accepted.** One protected step with an FPV-only fallback, failure-injection tests, and the FPV-only comparison done on parsed XML. |
| 3. Manifest semantics | **Accepted in a different form.** The renderer computes the opening from the raw facts, as suggested. But instead of removing or redefining `tpv_trim_s` (either would need a version bump), the field keeps its old meaning and the renderer ignores it. |
| 4. Planner edge cases | **Accepted.** Frame rounding happens before the checks, the edge cases are specified, and the share formula is explicit. Shots carry their own clip's time, so the renderer never handles the offset. |
| 5. Rendering risks | **Accepted.** Flashes are clipped to FPV shots, the portrait crop comes from 4K (a small change to the existing ffmpeg conversion step, which already scales and crops), and audio gets fades at cuts. |
| 6. `render.yaml` and step size | **Accepted.** Three settings, validated against the slow-motion windows; step 4 is split into 4a and 4b. |
| Simplifications | **Accepted:** no side-by-side video, and no start-command fallback for cuts. On `tpv_trim_s`, see point 3: kept but ignored, rather than removed. |

---

## Implementation notes (for the developer)

- **Timecodes:**
  - A new pure helper, `sw/camera/clip_time.py`, reads the `tmcd` timecode
    and the stream's exact `r_frame_rate` (as a `Fraction`) with `ffprobe`.
  - It parses `HH:MM:SS:FF` and `HH:MM:SS;FF` (the frame field may have 2
    or 3 digits; drop-frame counting for `;`), and handles midnight
    wrap-around when comparing.
  - A missing or unparsable timecode raises `ClipTimeError`.
- **Clock:**
  - `GoProCamera._sync_clock` sleeps until the next whole second (+20 ms),
    times `set_date_time`, and retries at the next second up to 2 times while
    the round trip exceeds 150 ms.
  - It returns `ClockSync(set_at, rtt_ms, ok)`.
  - Re-sync between takes: the FPV camera on its loop, the TPV camera
    through a queued worker command with a deadline.
- **Manifest** (schema `selkabot.take` v1, new optional fields only):
  - per camera: `timecode {value, fps: "120000/1001", start_s}` and
    `clock {set_at, rtt_ms, ok}`;
  - `sync.method` gains `timecode`, and `sync.usable_for_cuts: bool`;
  - the shutter-time estimate and the check details go in `sync.checks`;
  - `tpv_trim_s` is unchanged (FPV-start anchored); the renderer doesn't
    read it.
- **Planner:**
  - `sw/render_plan.py` is pure and frame-based. It returns
    `Shot(camera, src_in, src_out, speed)` in **source-clip frames** of the
    output grid, plus `fpv_ref` times for logging.
  - It computes the opening start as
    `motion_offset_s - preroll_keep_s` (FPV time), mapped through the
    offset and clamped to the TPV clip.
  - The shot list is logged and written to `.edit.json`.
  - `render.yaml` is validated strictly (three keys) and kept out of
    `design.yaml`, so editing it doesn't invalidate `validated.json`.
- **Pipeline:**
  - `build_project_xml` takes the shot list, with `fpv`/`tpv` producers made
    by `normalize_source`;
  - `normalize_source` gains an optional pre-scale crop (portrait TPV), and
    the crop is part of its cache key;
  - slowdown shots keep the smoothing cache;
  - flash windows are intersected with the FPV shots' output ranges;
  - audio gets ~20 ms fades at cuts when no soundtrack is set;
  - the FPV-only test compares parsed XML trees.
- **Integration:**
  - `PostProcessor` reads `Clip.take_manifest`;
  - one `try` block covers `wait → probe → timecode → checks → normalize →
    plan → render`, and any exception or melt failure falls back to
    `edit_clip` FPV-only;
  - `shotcut_watermark --take <take.json> [--preroll-keep S]` re-renders a
    take;
  - the output name stays `<stamp>_fpv_<GX>_watermarked.mp4`, so the upload
    key and the QR link are unchanged.
