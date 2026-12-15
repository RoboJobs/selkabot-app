# P100a character reveals inside Shotcut edits

Experiment and code review, 11 December 2026. This extends
[the character pipeline](tenstorrent-character-transitions.md) and
[the quality/consistency trials](tenstorrent-quality-consistency.md).
The implementation is opt-in experimental tooling, not an enabled kiosk feature.

## Result and recommendation

Use one good P100a-generated character image at the midpoint of a normal-speed
FPV stretch after a slowdown. Carry its appearance backward and forward using
the source person's motion, reveal it quickly, hold it fully visible, then
return to the moving original. Composite only inside the transported person
mask. Keep the original soundtrack, room, timeline length and camera edits.

The distinction between **generated images** and **displayed video frames** is
essential: these trials use one diffusion image per style, displayed through
9 or 18 motion-propagated frames at 30 fps. They do not play a handful of
independent diffusion results at a low frame rate, and do not generate temporal
video with a video diffusion model.

The reviewed frames favor a quick dissolve for the default. The upward light
sweep is an alternative, with its highlight restricted to the person. Both
retain one costume throughout the insert. Generated faces/hands can still
differ from the person, and a dissolve briefly blends two facial shapes. A
short attack and release limits this double-image period; it is not a fix for
an unsuitable generated keyframe.

The local review gallery is `/home/juan/Pictures/tt-shotcut-reveal/index.html`:

| Artifact | Purpose |
|---|---|
| `compare-preset.mp4` | Original, armor and fantasy with the current `updownup_port` preset timing; 9-frame reveal |
| `compare-armor.mp4` | Original, quick dissolve and upward sweep; 18-frame reveal |
| `single-guardian-dissolve.mp4` | Full-size portrait armor example |
| `single-fantasy-sweep.mp4` | Full-size portrait emerald fantasy character example |
| `dual-guardian-dissolve.mp4` | Real two-camera shot planner/writer, **synthetic labelled TPV placeholder** |
| `*.mlt` | Editable projects with the insert as a separate layer |
| `experiment.json`, `preset-*.json`, `validation.json` | Placement, performance, and render verification |

## What the current application actually does

The repository was traced using the **CodeGraph MCP**, including verbatim source
and caller paths, rather than assuming the older single-camera implementation
still described the application.

`PostProcessor._process` in `sw/livestream.py` builds recording-specific edit
settings, tries `_try_two_camera`, and falls back to the existing single-camera
editor on any two-camera failure. Rendering is on the post-processing thread;
recording/downloading can continue. Consent checks and uploading follow the
completed render. The AI experiment does not change those paths.

### Single camera

1. `settings_for_recording` in `sw/shotcut_watermark.py` reads the selected
   motion's keyframe times and scales design seconds to compiled motion seconds.
2. `motion_slowdowns` centers a slowdown inside each adjacent keyframe interval,
   using the recording's motion offset and slowdown percentage.
3. `edit_clip` in `sw/shotcut_pipeline.py` probes the source, applies clip bounds,
   clamps slowdown windows around the opening/closing fades, and normalizes
   orientation, dimensions and frame rate.
4. Native/high smoothing may make separate slowdown files from the original
   high-frame-rate footage. `build_project_xml` uses their actual frame counts;
   otherwise it makes MLT timewarp entries.
5. MLT assembles the body playlist, still fades, exposure, flashes, watermarks
   and optional music. `melt` writes a temporary MP4, renamed on success.

The normal source producer is `main`. Its playlist entries can start at arbitrary
source frames because of trimming and slowdowns. Source time is not output time.

### Two cameras

`render_two_camera` in `sw/two_camera.py` waits for the TPV download, recomputes
and checks timecode sync, rejects unsupported multipart takes, and builds a
`ClipTiming`. An untrusted shutter-command estimate is not used for cuts.

`plan_shots` in `sw/render_plan.py` returns camera-specific frame ranges and
speeds on the output frame-rate grid. It prepends a TPV opening and can insert
TPV cutaways around interior motion keyframes. A cutaway **pauses FPV playback**
and resumes it at the same source position afterward; it extends output time.
The default limits include two cutaways, 15% TPV share after the opening,
0.4-second minimum FPV pieces and three seconds between cuts.

Each camera is normalized independently; portrait TPV uses its configured crop.
`sw/shotcut_shots.py` builds a producer for each shot (`shot_N`), using separate
smoothed files for slow FPV shots. Exposure is per camera, flashes are restricted
to FPV shots, and camera audio gets short fades at cuts when music is absent.

**Placement consequence:** the AI planner must know which `shot_N` producers
are normal-speed FPV, and must never propagate a mask across a TPV cut. It must
also account for the TPV opening and cutaways when computing the final position.
AI failure should eventually skip the effect, not discard a successful
two-camera plan or force a single-camera fallback.

## A constraint discovered in the real presets

At the current 70% slow-motion setting, internal normal-speed gaps are small:

| Motion | Gaps in compiled source seconds |
|---|---|
| `br2tl_land` | 0.562, 0.562 |
| `br2tl_port` | 0.500, 0.500 |
| `updownup_land` | 0.510 |
| `updownup_port` | 0.500 |
| `up_down_land`, `up_down_port` | No internal gap between slowdowns |

Therefore, a fixed 0.6-second reveal with margins would silently produce no
internal effects on these presets. The planner now uses up to 18 frames but can
shrink to nine, with three normal frames of clearance at each end. The 0.50-second
gaps fit nine frames; the 0.562-second gaps fit eleven after frame rounding.
An eligible tail after the last slowdown can also be used, provided it is visible
normal footage before any closing fade. Short tails are skipped.

The default cutaway constraints also need at least 0.8 seconds of FPV room around
a candidate. At 70%, the above short internal gaps are too short for default
cutaways. This matters when interpreting "two-camera": the opening can still
appear even when no middle cutaway qualifies. Different percentages or motion
durations can create the competition between a cutaway and an AI reveal.

If a longer transformation is desired, reducing the slowdown percentage to about
50% on the 1.67-second intervals would leave about 0.83 seconds between slowdowns,
enough for an 18-frame reveal plus margins. This is a proposed operator choice;
the experiment does not alter stored motion settings. Reserving one suitable gap
for the reveal would also be preferable to forcing AI after every slowdown.

## Implementation

The new files are under `experiments/tenstorrent/`:

- `shotcut_reveal.py`: pure frame-based placement and MLT insertion.
- `reveal_motion.py`: midpoint-anchored flow, mask transport, dissolve/sweep,
  Rec.709 insert encoding and per-frame measurements.
- `run_shotcut_reveal.py`: calls the existing single- and two-camera planners and
  project writers, generates inserts, renders with the installed Shotcut melt,
  and checks actual video frame counts.
- `package_shotcut_reveal.py`: compares output video/audio against baselines,
  renders synchronized comparison videos and writes the local gallery.

`plan_reveals` reads the **actual `playlist_v1` entries** after the project has
been built. This includes the true lengths of smoothed files, still transitions
and inserted TPV shots. Callers explicitly supply normal-speed FPV producer IDs.
Producer-local `in` offsets and entry offsets are both respected. For each
post-slowdown gap it intersects those visible entries, leaves the guard frames,
prefers the original gap midpoint, and picks the nearest feasible component.
It returns source start, source anchor, output start, frame count and producer.
It rejects invalid/overlapping slowdown ranges and timewarp producers.

`make_insert` extracts only the short interval, uses a 1024-square person crop,
and computes backward/forward DIS optical flow at 384 square with one OpenCV
thread. The generated anchor is warped directly to each source frame, on either
side of the midpoint, rather than recursively warping the preceding result.
Forward/backward inconsistency reduces opacity; invalid flow coordinates are
excluded. This favors the original video over a badly warped character.

The mask is feathered inward before transport. Alpha-zero pixels are checked
against the current source frame before encoding, and both endpoint frames must
equal the original exactly. A transported mask is only an estimate of the moving
person: these checks do **not** prove per-frame segmentation accuracy. Occlusions,
large motion and newly exposed body regions still need a skip decision or a new
anchor.

The envelope has a short smoothstep attack, a fully visible hold and a slightly
longer smoothstep release. The optional sweep reveals upward with a broad edge
and a subtle warm rim confined to the mask. There is no whole-screen AI background
or white flash hiding the transition.

`add_reveals` creates a sparse insert playlist with blanks elsewhere and a nested
`ai_body` tractor. It composites over `playlist_v1`, then substitutes that tractor
for the existing body track. Existing watermark tracks, global filters, music,
body audio and total duration remain in the project. The insert track hides audio.
Nothing is appended to the timeline. Removing the layer restores the base edit.

This adapter is demonstrated at zero exposure with flashes disabled. Before
connecting it to all app settings, inserts need the same per-camera exposure as
the original, and shot-local flashes must either be applied to inserts or avoided
by placement. The current two-camera writer applies those filters on individual
producers, so simply overlaying a raw-source insert would bypass them.

## Model and actual experiment

Two new images were generated locally on P100a with the existing TTNN SDXL runner:

- `Lykon/dreamshaper-xl-lightning`, fp16 weight variant loaded by the host pipeline;
- native on-device text encoders, VAE encoder/decoder and UNet;
- eight configured Euler steps, trailing schedule, guidance 2, strength 0.65;
- neutral background in the diffusion input, original room restored by compositing;
- bold guardian seed 42 and emerald fantasy ranger seed 73;
- previously validated SegFormer-derived person mask reused from the prior batch.

Exact prompts, negative prompts, model arguments and measurements are saved in
`experiments/tenstorrent/shotcut-reveal/`. No model downloads, source media or
rendered videos are committed.

Source: `cakeshoptest_20261207_145827_GX012554_watermarked.mp4`, reviewed keyframe
at 7.3 seconds, person crop `[250, 450, 830, 830]`. This is already delivered,
watermarked footage, not a new raw robot capture. Two controlled edit experiments
were performed:

1. A three-second excerpt with deliberately wider normal gaps: slowdown windows
   `[6,21)` and `[69,81)` at 30 fps, speed 0.3. The reveal uses source `[36,54)`,
   anchor 45, output `[71,89)`. Output: 153 frames / 5.1 seconds.
2. The current `updownup_port` compiled timing at 70%, re-enacted on an excerpt
   positioned around the same reviewed keyframe: windows `[8,43)`, `[58,93)`,
   100 source frames. Reveal source `[46,55)`, anchor 50, output `[128,137)`.
   Output: 264 frames / 8.8 seconds. This verifies realistic available time, not
   that the source recording used that robot motion.

Both use MLT timewarp for the baseline slowdowns. Their 30 fps source cannot
demonstrate the smoothness of the application's usual high-frame-rate raw footage
or optional FFmpeg interpolation. The AI interval itself stays at 30 fps and uses
each successive source frame.

No local copy of the documented synchronized FPV/TPV take was found. The dual
test therefore uses an explicitly labelled color-card TPV source with the real
`plan_shots` and `build_shot_project_xml`, a 0.8-second opening and a 0.4-second
cutaway. Its short-shot setting is 0.2 seconds for this controlled example.
The same reveal appears at `[95,113)`; the cutaway starts later. Output: 189
frames / 6.3 seconds. Camera sync, physical TPV framing and real take download
are **not** validated by this placeholder test.

## Measurements and validation

The warm fantasy diffusion call took **1.322 seconds**, with **1.326 CPU seconds**
for host dispatch. The first guardian call took **107.506 seconds including native
kernel compilation**, excluding model loading and prompt encoding. Keeping the
worker/model warm is essential; 1.32 seconds is not the cold-start or end-to-end
render time.

Flow plus full-frame blending is about **0.04 seconds per output frame** on one
CPU thread. The initial diagnostic implementation, which saves every source and
output frame as a PNG, took approximately **4.7–5.0 seconds per nine-frame insert**
and **9–11 seconds per eighteen-frame insert** including extraction and encoding.
Its Python CPU totals were about 2.8 and 5.5–5.7 seconds respectively, excluding
FFmpeg child CPU. This is small compared with processing a whole video, but is
not negligible CPU usage. A production worker should pipe frames and retain only
selected diagnostics; that optimization has not been benchmarked here.

The minimum mean forward/backward flow confidence was about **0.779** over the
nine-frame interval versus **0.520** over eighteen. These are consistency scores,
not an accuracy metric, but support keeping the effect short. The longer interval
more often blends portions of the original back into the character.

Two integration issues were discovered and fixed during rendering:

1. PNG-to-H.264 encoding initially used an implicit color matrix. Shotcut interpreted
   the HD insert differently from the Rec.709 camera footage, changing even the
   room's colors during the effect. Inserts now explicitly convert and tag Rec.709.
2. AAC padding made the MP4 container duration imply 154 frames for a 153-frame
   video. The experimental renderer now checks the actual video `nb_frames`, not
   `probe_video`'s container-duration estimate. Production probe behavior is unchanged.

`sw/tests/test_character_reveal.py` covers retimed source/output mapping, trimmed
clips with opening fades, actual smoothed lengths, camera-cut clearance, adaptive
short gaps, invalid windows, audio-track preservation and overlap rejection.
The rendered validation checks resolution, rate, actual frame count, video
duration, decoded audio equality, a visible change at the intended person/time,
and background/outside-interval differences. Small encoded-picture differences
remain because H.264 and compositing are not lossless; pixel equality is only
asserted before encoding. See the saved validation JSON for measured values.

All seven edited renders passed: four long single-camera variants, two short
preset variants, and the dual-camera placeholder example. Decoded audio was
identical to its corresponding baseline in every case. On 270×480 comparison
frames, mean absolute RGB differences were 0.095–0.318 outside the insert interval
and 1.456–1.472 in distant background pixels during it (0–255 scale). The person
ROI at the reveal midpoint differed by 15.68–16.72. These measurements confirm
placement and bound incidental image changes; they do not rate artistic quality.
The targeted planner/project tests passed: 66 tests, including 11 new reveal tests.

## Reproduction and next integration step

Use the existing native TT-Metal environment for generation:

```sh
TT_METAL_ARCH_NAME=blackhole PYTHONPATH=/home/juan/repos/tt-metal \
  /home/juan/repos/tt-metal/.venv/bin/python \
  experiments/tenstorrent/render_sample_batch.py \
  /home/juan/Pictures/tt-shotcut-reveal \
  --model Lykon/dreamshaper-xl-lightning --variant fp16 \
  --steps 8 --guidance 2 --timestep-spacing trailing

.venv/bin/python -m experiments.tenstorrent.run_shotcut_reveal \
  /home/juan/Pictures/tt-shotcut-reveal
.venv/bin/python -m experiments.tenstorrent.package_shotcut_reveal \
  /home/juan/Pictures/tt-shotcut-reveal
```

The root needs `jobs.json`, the matching `sources/` crops/masks and generated
`guardian/raw-01.png` and `fantasy/raw-01.png`. `SHOTCUT_MELT_PATH` must point to
the installed Shotcut-compatible melt. These scripts are specific to the reviewed
portrait source and crop, not an automatic person detector for arbitrary footage.

For app integration, build the base project first, resolve eligible windows and
select a good source anchor (face visible, acceptable mask and limited movement),
request generation from one serialized P100a worker, then attach completed inserts
before the existing melt invocation. Give the AI job a deadline and retain the
base XML on failure. Cache by source identity/frame, crop, mask, model revision,
prompt, seed and settings. Serialize device ownership; do not start competing
TTNN processes. Reuse an anchor appearance only within its own camera shot.

Before enabling this in the kiosk, the remaining checks are a real synchronized
two-camera take, exposure/flash parity, automatic anchor/mask quality rejection,
and sustained processing latency while recording/control are busy. Keep the
feature disabled by default until the operator chooses the visual treatment.

The approach is consistent with keyframe-and-propagation research such as
[Rerender A Video](https://www.mmlab-ntu.com/project/rerender/index.html) and
[EbSynth](https://ebsynth.com/advanced-settings-guide). This experiment uses its
own simple DIS warp and confidence blend, not either project's full algorithm,
diffusion attention constraints or patch synthesis.

## Livestream app option

`uv run python -m sw.livestream --ai-reveal [--ai-crop X Y W H]` runs the same
preparation as `experiments/tenstorrent/render_live_take.py` on every clip.
`PostProcessor` scopes a per-clip `RevealPreparation`
(`experiments/tenstorrent/live_reveal.py`) around the render; `_run_melt` applies
it just before melt starts, and any failure keeps the base edit. AI files go to
`<watermarked stem>_ai/` beside the video. The prompt describes only the costume;
the person's face, hair and pose come from the img2img source, so it is not tied
to one person. The limits listed above (fixed reviewed crop, added latency on the
serial post-processing queue, no deadline, the hard-coded tt-metal path) still
apply.
