# Design: Double camera recording (FPV + TPV)

> Status: DRAFT v4 for review. v4 includes the review of 2026-12-09: a TPV worker loop, the manifest contract, the TPV state machine, reconnect rules, file naming and the role vocabulary. Branch: `feature/double-camera-recording`.

## Context
`sw/livestream.py` records one GoPro HERO10 mounted on the FR5 flange. That camera films the subject, so the delivered video never shows the robot, and nothing in it says a robot arm made it. A second camera, a **GoPro HERO13 on a tripod**, will film the robot while it moves. A later edit opens with a short "director preparing the scene" segment from the tripod camera, then cuts between both views, so the robot filming the subject is obvious.

**This PR**
1. Connect two GoPros over USB, with live preview of both. A button turns the TPV preview on and off, and the preview area resizes to fit one or two cameras.
2. A **"Pre-roll start"** button starts only the TPV camera. Start then works as today: the FPV camera starts and the robot moves.
3. Download both clips and write a **take manifest**. It is a durable, versioned record of the take, and it gives the renderer what it needs to trim the TPV pre-roll and line up the clips.

**Follow-up PR (out of scope, but designed for here):** the automatic render in the Shotcut pipeline: trim the pre-roll, sync the clips, join them (`sw/shotcut_pipeline.py`, `EditSettings`).

## Vocabulary (binding)
The same names are used in config, code (`CameraSpec.role`, `Take.cameras` keys), the manifest, file names and the UI. The names `main`/`robot` are **not used anywhere**.
- **FPV camera** (`fpv`, first person view): the camera **on the robot**. It films the subject. It is the primary camera and is required. The current robot and recording flow belongs to it.
- **TPV camera** (`tpv`, third person view): the camera **on a tripod**. It films the robot. It is optional.
- **Roles, not models:** either supported model (HERO10, HERO13) can fill either role (§ Camera models). The usual setup is HERO10 = FPV and HERO13 = TPV.
- **Take:** one recording across the cameras, described by its manifest.
- **TPV pre-roll:** TPV footage recorded before the operator presses Start (preparation and directing).

## Hard requirement: TPV never blocks FPV
**The FPV camera alone must always work, and nothing the TPV camera does can delay, block or fail FPV recording, robot motion, download, watermarking, upload or the QR code.** This is guaranteed by the architecture, not by timeouts:

- **Separate thread and event loop.** The TPV camera runs in its own `TpvWorker`, with its own thread, its own asyncio loop and its own `WiredGoPro`. The FPV camera stays on the existing `gopro-loop`, and the FPV recording path is unchanged. No FPV code awaits, joins or locks anything that belongs to TPV. A TPV SDK call that hangs or ignores cancellation can only stall the TPV thread.
- **Commands are queued, not awaited.** The Tk thread *posts* commands to the worker (connect, start, stop, set preview, download, close) and returns at once. Results come back through the app's existing `_events` queue, like every other background result.
- **SDK coroutines are never cancelled.** Each command has a **reporting deadline**. When it passes, the UI is told the outcome is **unknown**: the camera may have carried out the command even though no answer arrived. The command keeps running on the TPV loop, and its late result is still delivered and recorded (§ TPV state machine).
- **One command at a time.** The worker runs commands strictly in order, one at a time. While a command is in flight, new commands are refused, except a Stop queued behind a pending Start (§ Command ordering).
- **A stuck worker can be abandoned.** If a TPV command never returns, "Reset TPV" discards the worker (its daemon thread is left behind and its results are ignored), and a fresh worker reconnects. This is only allowed outside a take (§ Reconnect).
- **Configuration can't stop the app.** With no `tpv_camera` block, `enabled: false`, `--no-tpv` or an invalid block, there is no TPV camera. That case is logged, and the app runs FPV-only, exactly as today apart from file naming (§ File naming).
- **Tests enforce it:** FPV-only runs, a TPV camera that never connects, a TPV start that never returns, a TPV stop that fails, and a TPV download that fails. In each case the FPV events and files must be identical to an FPV-only take.

## Constraints found in the code and the SDK
- **Two USB cameras:** `WiredGoPro(serial)` addresses a camera at `172.2X.1YZ.51`, built from the **last 3 digits of the serial** (`open_gopro/gopro_wired.py:74,359`). With `serial=None`, the SDK takes the first camera mDNS finds, which is ambiguous with two cameras plugged in.
- **Previews:** each camera streams UDP to a port the host chooses (`set_preview_stream(port=…)`), so the FPV camera uses 8554 and the TPV camera 8556. `PreviewReader(port)` is reused as is, one per camera.
- **HERO10 preview bug:** starting a recording while the USB preview runs kills the preview, so the preview pauses during recordings (`livestream.py:26`). HERO13 is untested, so pausing is a setting for each camera, on by default.
- **Mode tables:** `hero10_table` / `HeroBackend` cover the HERO10 only, and `GoProController.catalog` is fixed to it (`livestream.py:285`). The HERO13 needs its own table, and the catalog must come from the model of the camera in each role.
- **Model detection:** the HERO10 answers 404 to `get_camera_name` (`livestream.py:320`), so each role's model is declared in config.
- **Timing:** `time.monotonic()` is already measured around the FPV shutter command (`_shutter_times`, used for `motion_offset_s`). Monotonic time is the same across threads, so the TPV worker's measurements can be compared with it directly.
- **File-name consumers:** `sync_uploads.py` uploads every `.mp4` in the folder except `_original.mp4` and `.rendering.mp4` (`EXCLUDED_SUFFIXES`, line 37). `shotcut_watermark.py --folder` edits every `*_original.mp4` (`ORIGINAL_SUFFIX`, line 68; `watermarked_name`, line 320). `build_moi_v5.py` collects `*_watermarked.mp4` (line 93). All of them match on **suffixes** (§ File naming).

## Architecture

```
Tk thread: LivestreamApp ──────────────── owns TakeRecorder (the only writer of <stamp>_take.json)
  │  _run(coro) ─────────► gopro-loop thread: GoProController → GoProCamera fpv   (unchanged path)
  │  tpv.post(cmd) ──────► tpv-loop thread:   TpvWorker       → GoProCamera tpv   (isolated)
  │  ◄──────── _events queue ◄──── results from both threads (incl. late TPV results)
  ├─ PreviewPane fpv ── PreviewReader:8554      ├─ FPV mode rows (FPV model's table)
  ├─ PreviewPane tpv ── PreviewReader:8556      ├─ TPV row: status · [Reconnect]/[Reset] · [x] preview
  └─ [Pre-roll start] [Start recording]         └─ robot flow (ui_state, unchanged)
```

### Modules
| Module | Responsibility |
|---|---|
| `sw/camera/models.py` (new) | **Model registry:** `CameraModel` (name, display name, table module, `build_catalog()`, default `pause_preview_while_recording`), with `MODELS = {"hero10", "hero13"}`. The only place that knows which models exist. |
| `sw/camera/hero13_table.py` (new) | HERO13 Black mode rows, like `hero10_table.py`. A small set suited to a wide tripod shot, checked on the camera with the probe. |
| `sw/camera/gopro_backend.py` (from `gopro_hero10.py`) | `HeroBackend` becomes `GoProBackend`, built from a `CameraModel` (catalog + enum maps). It still satisfies `CameraBackend` (`sw/camera/base.py`). |
| `sw/camera/gopro_camera.py` (new) | `CameraSpec` (role, model, label, serial, port, preview, pause_preview_while_recording) and `GoProCamera`: **one** wired GoPro. Connect, check the model, apply a mode, preview on/off, timed `start_shutter`/`stop_shutter`, media diff, download, keep-alive, close, set the clock from the host. Also `discover_serials()` and `pick_serial(found, exclude)`. It has no thread of its own and runs on whichever loop owns it. |
| `sw/camera/tpv_worker.py` (new) | `TpvWorker`: thread + asyncio loop + one `GoProCamera`. Runs commands in order with reporting deadlines and posts results (including late ones) to a callback. `abandon()` for Reset. |
| `sw/camera/tpv_state.py` (new) | **Pure TPV state machine** (`TpvState`, events, `transition()`), in the style of `sw/robot/ui_state.py`. It decides button states, status text and which commands are allowed. |
| `sw/camera/take.py` (new) | **Manifest contract:** `ShutterTimes`, `CameraTake`, `Take`, derived sync values, schema validation, atomic `write()`, tolerant `read_take()`. |
| `sw/livestream.py` | `GoProController` keeps the FPV camera only, now through `GoProCamera`, with the same API and loop as today. Adds `PreviewPane`, `preview_arrangement`, the TPV row, the Pre-roll button and `TakeRecorder` wiring. |
| `sw/camera_probe.py` | `--model hero10\|hero13`. |

### Camera models (any model in any role)
- Each role's config block has a `model`. `CameraSpec` carries the resolved `CameraModel`, and `GoProCamera` builds its catalog and backend from it.
- **Model check at connect:** if the camera reports its model (`get_camera_info`, where supported), it must match the config. If it doesn't, that camera's connect fails with a clear message. If the camera can't report it (404), the configured model is trusted.
- **The window's mode rows show only the FPV camera's table.** `ModePicker` and `_build_mode_rows` get `controller.fpv_catalog`. The TPV camera has no mode rows. Its mode is `tpv_camera.video_mode`, checked against its model's table, with the table default (and a warning) if invalid.
- The top-level `video_mode` stays the FPV mode. If it is invalid for the FPV model (e.g. after swapping cameras), the existing `load_mode` fallback picks that table's default.
- Swapping cameras is only a config or command-line change, e.g. `--fpv-model hero13 --fpv-serial 456 --no-tpv`.

## TPV state machine
`tpv_state.py` is pure and table-tested. The app feeds it events: button presses, worker results, deadlines. It carries out the actions it returns.

| State | Meaning | UI status | Pre-roll button | Reconnect / Reset |
|---|---|---|---|---|
| `disabled` | No TPV configured | (TPV row hidden) | hidden | hidden |
| `connecting` | Connect in flight | `TPV connecting…` | disabled | disabled |
| `idle` | Connected, not recording | `TPV <model> …123 ready` | **Pre-roll start** | disabled |
| `starting` | Start sent, no answer yet | `TPV starting…` | disabled | disabled |
| `recording` | Start **confirmed** by the camera | `● TPV recording 00:07` (+ `pre-roll` before Start) | **Cancel pre-roll** (pre-roll only) | disabled |
| `stopping` | Stop sent, no answer yet | `TPV stopping…` | disabled | disabled |
| `unknown` | A start/stop deadline passed, and the camera may or may not be recording | `TPV state unknown (no answer)` | disabled | disabled until the late result arrives, then per the new state. **Reset** if it never does (outside a take) |
| `failed` | Definite failure, or connection lost | `TPV not available: <reason>` / `TPV not recording: <reason>` | disabled | **Reconnect** (outside a take) |

Rules:
- **"TPV recording" is shown only after the camera confirms the start.** Before that it is `starting`. After a definite failure it is `failed`, and the FPV status line says `· TPV NOT recording`.
- A **late result** after `unknown` moves the state to `recording`, `idle` or `failed`, and is recorded in the take, even if the take has ended.
- **Pre-roll uses the same states.** "Cancel pre-roll" sends Stop. The UI shows `stopping` until the camera answers. It never shows the pre-roll as cancelled while a shutter command may still be in flight.
- An automatic cancel after `preroll_max_s` (default 120 s, so a forgotten pre-roll doesn't fill the SD card) goes through the same Stop path.

### Command ordering
- The worker queue holds **at most one in-flight command and one queued Stop**.
- **Stop while Start is pending** (`starting` or `unknown` after a start): Stop is queued behind Start, with its own deadline. The FPV camera stops and is processed at once, without waiting.
- Stop in `unknown` is always sent (best effort): stopping an idle camera is harmless, and it settles the state.
- Any other command while one is in flight is refused, and the refusal is logged. The UI already disables those controls.
- **Media diff:** the TPV file list is taken at the start of the TPV recording (pre-roll or Start) and compared again after Stop. If a start timed out but the camera did record, the diff still finds the file, which is then downloaded.

### Start without pre-roll
Start works as today on the FPV camera. If the TPV camera is `idle`, the app also posts a TPV Start at the same moment. It is not awaited, so the FPV shutter is never delayed. The TPV state then goes through `starting` → `recording`/`failed`/`unknown` on its own. That take records about 0 s of pre-roll.

## Reconnect
- **Reconnect** (state `failed`) and **Reset** (state `unknown` with a command that never returned) are allowed **only when no take is open and no TPV command is in flight**. Reset abandons the worker first. Both are disabled during pre-roll and recording, and the row shows the current state instead.
- **If the TPV connection is lost during a take,** the TPV outcome in the manifest is `failed` or `unknown`, and the FPV take finishes normally.
- **A camera that reconnects joins the next take only.** It is never attached to the take in progress.

## Take manifest: the contract
`<clip_dir>/<stamp>_take.json`. It is the **only** handoff from recording to the renderer.

### Lifecycle and writing
- **Single writer:** `TakeRecorder`, which runs on the Tk thread. Every update, from either camera thread, arrives through `_events`, so writes are never concurrent.
- **Atomic writes:** write `<name>.tmp` in the same folder, `flush` + `fsync`, then `os.replace`. A crash leaves either the old or the new version, never a broken file.
- **When it is written:**
  1. Right after the FPV stop answer: `status: "downloading"`, with every known start/stop time and error.
  2. After the FPV download, with local files.
  3. After the TPV download, or its failure: `status: "complete"` or `"incomplete"`.
  4. Whenever a late TPV result arrives for that take.

  A TPV download failure therefore leaves the FPV files and a useful manifest.
- **Take stamp:** the time of the first start in the take, i.e. the pre-roll press or Start. It prefixes every file of the take.

### Schema (version 1)
```jsonc
{
  "schema": "selkabot.take",          // required
  "version": 1,                       // required; readers refuse a higher major version
  "stamp": "20261209_152951",         // required
  "started_at": "2026-12-09T15:29:51+01:00", // required, wall clock of the first start
  "status": "complete",               // required: downloading | complete | incomplete
  "reference": "fpv",                 // required; times are seconds relative to this camera's start "ok"
  "motion": "updownup_port",          // nullable: no motion
  "motion_offset_s": 0.42,            // nullable: robot motion start within the FPV clip
  "preroll_keep_s": 2.5,              // required: the parameter used for this take (source data)
  "cameras": {
    "fpv": { ...camera... },          // required
    "tpv": { ...camera... }           // absent when no TPV camera was configured for this take
  },
  "sync": {                           // derived, rewritten on every save; readers may recompute
    "method": "shutter_times",        // the follow-up may write "audio"
    "tpv_offset_s": 9.25,             // nullable; seconds the TPV clip starts before the FPV clip
    "tpv_offset_window_s": [9.06, 9.37], // nullable; host-side bounds
    "tpv_trim_s": 6.75                // nullable; max(0, tpv_offset_s - preroll_keep_s)
  }
}
```
Camera object:
```jsonc
{
  "model": "hero13", "label": "TPV camera",
  "serial": "C353…123",               // nullable: never connected
  "outcome": "recorded",              // required: recorded | failed | unknown | not_started
  "preroll": true,                    // required: started by "Pre-roll start"
  "start": {"sent": -9.31, "ok": -9.12},   // nullable: no confirmed start
  "stop":  {"sent": 14.02, "ok": 14.40},   // nullable: no confirmed stop
  "start_error": null, "stop_error": null, "download_error": null,  // nullable strings, by operation
  "files": [                          // one entry per new camera file (chapters)
    {"camera_file": "100GOPRO/GX010045.MP4",
     "local_file": "20261209_152951_tpv_GX010045_original.mp4",  // nullable: not downloaded
     "downloaded": true}
  ],
  "complete": true                    // required: confirmed stop and every file downloaded
}
```

### Contract rules
- **Source data vs derived data:** start/stop times, `preroll_keep_s`, files and errors are source data. Everything under `sync` is **derived**. `tpv_trim_s` is always computed from the final `tpv_offset_s` and `preroll_keep_s`, never set on its own. When the follow-up refines the offset (audio), it sets `method` and `tpv_offset_s`, and `tpv_trim_s` is recomputed.
- **Offset estimate:** `tpv_offset_s` = midpoint of FPV start minus midpoint of TPV start. The window is `[fpv.sent − tpv.ok, fpv.ok − tpv.sent]`. Camera-side latency isn't covered; it's similar for two GoPros, so it mostly cancels.
- **Nullability:** every field marked nullable may be `null`. The `tpv` key may be absent. All other fields are always present.
- **Compatibility:** readers ignore unknown fields. New optional fields can be added without a version bump. Renaming or removing a field, or changing what it means, bumps `version`. `read_take()` validates required fields and refuses unknown major versions with a clear error.
- **Paths** are relative to the manifest's folder.
- **Errors by operation:** a camera can have recorded and still have `download_error` set. `outcome` and `complete` summarise the camera for the renderer: it uses the TPV camera only if its outcome is `recorded` and `complete` is true. Otherwise it renders FPV-only.

### Sync strategy for the follow-up PR (decided now, built later)
1. Coarse: `sync.tpv_offset_s` from the shutter times.
2. Fine: cross-correlate the clips' audio inside `tpv_offset_window_s` plus a margin, then write `method: "audio"`, the offset and a confidence.
3. Fallback: the shutter-time offset when confidence is low.
4. Edit: open with the TPV clip from `tpv_trim_s`, which leaves exactly `preroll_keep_s` before Start, then the FPV clip with TPV cutaways. This adds TPV fields to `EditSettings` (`sw/shotcut_pipeline.py:191`) in the follow-up.
5. Clock: each camera's clock is set from the host at connect, so MP4 creation times agree to about 1 s, as a sanity check.

## File naming (decision: rename for all takes)
Role markers are used **in every take, including FPV-only takes**, so the names are the same whether or not a TPV camera was used. This is a **breaking change in the names of new files only**. Existing files are untouched.

| File | Name |
|---|---|
| FPV original | `<stamp>_fpv_<GX…>_original.mp4` (was `<stamp>_<GX…>_original.mp4`) |
| FPV watermarked / QR | `<stamp>_fpv_<GX…>_watermarked.mp4`, `…_qr.png` |
| TPV original | `<stamp>_tpv_<GX…>_original.mp4` |
| Manifest | `<stamp>_take.json` |

Consumers, all updated and tested in this PR:
| Consumer | Effect | Change |
|---|---|---|
| `sync_uploads.py` (excludes `_original.mp4`) | Because the TPV file ends in `_original.mp4`, it is **never uploaded**. A plain `_tpv_<GX>.mp4` name *would* have been uploaded, so this name is deliberate. | Test: TPV originals and `_take.json` are not uploaded. FPV `_watermarked`/`_original` pairing still works. |
| Upload key (`Clip.key`, from the watermarked path) | New keys contain `_fpv_`, and old links are unaffected. | Test for the key format. |
| `shotcut_watermark.py --folder` (edits every `*_original.mp4`) | It would otherwise watermark TPV clips as if they were customer videos. | Skip `*_tpv_*_original.mp4`, with a test. |
| `shotcut_watermark.watermarked_name` | Suffix-based, so it keeps working. | Test with an `_fpv_` name. |
| `build_moi_v5.py` (`*_watermarked.mp4`) | Unaffected, since only FPV is watermarked. | None |
| Manual scripts outside the repo | Unknown. | Called out in the PR description as a breaking change. |

## UI
- **`PreviewPane`** (new class in `livestream.py`): label + `PreviewReader` + last frame, with `poll(show)`, `show_message`, `fit` and `pauses_while_recording`. It replaces `self.video`, `self.reader`, `_last_frame`, `_fit_to_video`, `_show_frame` and `_show_message`. The FPV pane works exactly as today.
- **Layout:** `_video_host` holds one or two panes. A pure function `preview_arrangement(width, height, aspect) -> "row" | "column"` picks whichever shows bigger frames: `min(w/2, h·a)` versus `min(w, h/2·a)`. The layout is recomputed when the host frame is resized and when the toggle changes. One pane fills the host. The window's minimum size is unchanged.
- **TPV row** (only when configured): status text from `tpv_state`, a **Reconnect**/**Reset** button (per § Reconnect) and a **"TPV preview"** checkbox. The checkbox is enabled in `idle`, and its value is saved to config. Turning it off stops the camera's preview stream, not just its pane. While the TPV camera is unavailable (`failed`/`unknown`, outside a take) the checkbox only hides or shows the pane, and the next connect applies the setting.
- **Buttons:** `[Pre-roll start]` before `[Start recording]`. Its label and state come from `tpv_state`. Pre-roll start opens the take: it needs a valid folder name and the previous FPV take finished (downloaded), and it locks the folder and image boxes until the take ends. A failed FPV start keeps the pre-roll running, so Start can be pressed again.
- **Status line:** the FPV texts are unchanged. While FPV records, the line ends with `· TPV recording`, `· TPV starting…`, `· TPV NOT recording` or `· TPV state unknown`.

## Configuration (`livestream_config.json`)
```jsonc
"fpv_camera": {                           // optional; without it: HERO10, --serial/auto, port 8554 (today's behaviour)
  "model": "hero10",
  "serial": null,                         // null: auto-discover (the camera that isn't the TPV one)
  "port": 8554,
  "beeps": "high"                         // off | low | medium | high | null (camera's own)
},
"tpv_camera": {
  "enabled": true,
  "model": "hero13",
  "serial": "123",                        // required: last 3+ digits of the serial
  "port": 8556,                           // must differ from the FPV preview port
  "label": "TPV camera",
  "preview": true,                        // saved by the TPV preview checkbox
  "pause_preview_while_recording": true,  // default from the model; set false once tested
  "video_mode": {"ratio": "16:9", "resolution": "4K", "fps": 60, "lens": "Wide", "zoom": 0},
  "preroll_keep_s": 2.5,                  // parameter: pre-roll kept in the rendered video (0–10 s)
  "preroll_max_s": 120,                   // auto-cancel a forgotten pre-roll
  "deadlines_s": {"connect": 40, "start": 5, "stop": 8, "preview": 5},  // reporting deadlines
  "beeps": "off"                          // the TPV camera is silent by default
}
```
- CLI: `--fpv-serial`/`--fpv-model` (`--serial` stays as an alias), `--tpv-serial`/`--tpv-model`, `--no-tpv`, and `--tpv-preroll-keep SECONDS`.
- `preroll_keep_s` is a parameter: config default 2.5 s, clamped to 0–10 s with a warning, overridable on the CLI, and **stored in each manifest**, so the renderer can be re-run with another value.
- The two roles must not use the same camera (`same_camera`) or the same preview port. If they do, the TPV camera is disabled with a warning.
- Downloads have no reporting deadline, since their duration depends on file size. They only run between takes, on the TPV worker, so they can't affect FPV.

## What this PR doesn't change
The `ui_state` robot flow, the `motion_offset_s` measurement, FPV watermarking, upload and QR, the FPV loop and its `_run`/`_busy` handling, and how the mode rows behave (only their catalog now comes from the FPV model).

## Existing draft files
Two draft files were written before the design step and are not used anywhere yet: `sw/camera/take.py` (uses `main`/`robot`) and `sw/camera/gopro_camera.py`. **No manifests or tools depend on them, so they are rewritten to this design with no migration:** `fpv`/`tpv` roles, the v1 schema above, per-operation errors, `preroll_keep_s` on `Take`, derived `sync`, and atomic writes.

## Phases
1. **Vocabulary + manifest contract + TPV state machine (pure code, no hardware):** `take.py` (schema, derived sync, atomic write, tolerant read), `tpv_state.py`, `models.py`, with full unit tests. This sets the role names and the schema before anything else.
2. **Camera split:** `GoProCamera` + `GoProBackend` (HERO10 only at first). `GoProController` runs the FPV camera through them, with no behaviour change. Existing tests stay green.
3. **File naming:** `_fpv_` names, the `sync_uploads` and `shotcut_watermark --folder` updates, consumer tests, and the manifest written for FPV-only takes via `TakeRecorder`.
4. **HERO13 table + probe:** `hero13_table.py` and `--model`. The operator runs the probe on the camera, and rejected rows are removed.
5. **TPV worker:** `tpv_worker.py` (thread, loop, queue, reporting deadlines, late results, abandon), connect/reconnect/reset, config and CLI. Single-camera guarantee tests with a TPV fake that hangs or fails.
6. **UI:** `PreviewPane`, layout, TPV row, Pre-roll start/cancel, status texts, all driven by `tpv_state`.
7. **Hardware check (operator):** step by step in `double-camera-recording-hardware-checks.md`.
   - (a) FPV only, with no TPV block.
   - (b) Both cameras: pre-roll, then Start with motion. Check the files and the manifest, and check `tpv_offset_s` against a hand clap seen by both cameras.
   - (c) Unplug the TPV camera during a take: FPV finishes, the TPV outcome is `failed`/`unknown`, and Reconnect works after the take.
   - (d) Press Stop while the TPV start is still pending.
   - (e) Whether the HERO13 survives `pause_preview_while_recording: false`.
   - (f) Swapped roles.
   - (g) What `get_camera_info` reports on each model.

## Verification
- `uv run pytest sw/tests -q`: the baseline was 926 passed before the change, and every test must still pass, plus the new tests.
- The manual checks in phase 7.

## Decisions log
| # | Decision (2026-12-09) |
|---|---|
| 1 | TPV video settings come from a fixed `video_mode` in config, checked against the TPV camera's model table. |
| 2 | "Pre-roll start" button: the TPV camera records before Start. The renderer trims it to `preroll_keep_s`. |
| 3 | The TPV camera is optional and never blocks FPV (hard requirement). The FPV serial can be auto-discovered. |
| 4 | Download only, no TPV post-processing. Role markers `_fpv_`/`_tpv_` in file names. |
| 5 | The TPV preview pauses while recording by default (configurable). |
| 6 | Any model (HERO10/HERO13) can be FPV or TPV. The window shows only the FPV camera's mode table. |
| 7 | `preroll_keep_s` = 2.5 s by default, as a config parameter (CLI override, stored in each manifest). |
| 8 | The TPV camera runs on its own worker thread and asyncio loop. SDK calls are never cancelled, and a timeout means an unknown outcome (review). |
| 9 | The manifest is a versioned contract: atomic writes, written in stages, per-operation errors, derived `sync` (review). |
| 10 | Explicit TPV state machine. "Recording" is shown only after confirmation. Stop is queued behind a pending Start (review). |
| 11 | Reconnect/Reset only outside a take. A reconnected camera joins the next take only (review). |
| 12 | `_fpv_`/`_tpv_` names for all new takes, a breaking change documented in the PR. TPV originals end in `_original.mp4`, so they are never uploaded (review). |
| 13 | `fpv`/`tpv` are the only role names. The draft files are rewritten with no migration (review). |
| 14 | (Phase 6) The TPV preview checkbox also works while the TPV camera is unavailable, to give its space back to the FPV preview. |
| 15 | (Phase 6) The TPV download starts after the FPV download, and a take can start while it runs (that take is FPV-only). |
| 16 | (2026-12-10) Only the FPV camera beeps: `beeps` per role, set at connect, default `high` for FPV and `off` for TPV. The HERO10 uses legacy setting 87 (0/40/70/100); the HERO13 uses setting 216 (70/85/100, no mute), so `off` on a HERO13 falls back to `low`. Best effort: a refused setting never fails the connect. |
