# Tenstorrent P100a character transitions

Implementation and experiment record, 2026-12-10. Status: working local prototype
with manually curated crops and masks; not yet an automatic production effect.

## Outcome and scope

Photobot can turn a few video frames into anime, fantasy, and armored game
characters locally on its Tenstorrent P100a. Animagine XL 3.1 performs image-to-image
generation, and a SegFormer person mask limits the final edit to the original
person silhouette. The surrounding footage remains original. Outputs are PNGs
and ordinary H.264 MP4s that have been rendered successfully through the existing
Shotcut/MLT pipeline.

The intended use is a short transition or held character keyframe, typically
fewer than ten generated frames, rather than transforming an entire video.
The user preferred fantasy and especially stronger armor results. Warm diffusion
costs approximately 3 seconds per frame, or 3.6 seconds for the stronger armor
configuration. Startup is substantially slower. All neural networks execute on
the P100a, but host dispatch and supporting operations still consume approximately
one CPU core during inference. The goal of negligible CPU use is not achieved.

The GUI and automatic recording/postprocessing workflow have not been modified.
This feature currently consists of command-line runners and reproducible experiment
scripts. The batch runner amortizes model loading across jobs within one process;
it is not a persistent service across invocations.

## Saved implementation and evidence

Paths below are relative to the repository root. Media and model weights remain
outside Git; source, configuration, timings, and notes are tracked.

| Path | Responsibility |
|---|---|
| `sw/ttfx_tenstorrent.py` | Native TTNN SegFormer bokeh and color-pop baseline |
| `sw/ttfx_faststyle_tt.py` | TT-XLA Fast Neural Style; video limited to its first second |
| `sw/ttfx_animegan_tt.py` | Earlier AnimeGANv2 experiments |
| `sw/ttfx_character_tt.py` | TT-XLA AnimeGANv3 Ghibli/sketch portrait runner |
| `sw/ttfx_diffusion_tt.py` | Native TTNN Animagine CLI for stills or 1–9 video frames |
| `experiments/tenstorrent/prepare_sample_batch.py` | Extract oriented frames and manually configured crops |
| `experiments/tenstorrent/make_person_masks.py` | P100a SegFormer inference and mask generation |
| `experiments/tenstorrent/clean_sample_masks.py` | Sample-specific polygon/component mask cleanup |
| `experiments/tenstorrent/render_sample_batch.py` | Load diffusion once, render jobs, composite, save metrics |
| `experiments/tenstorrent/package_sample_batch.py` | Comparison sheets, videos, and local HTML gallery |
| `experiments/tenstorrent/sample_jobs.json` | Exact sources, timestamps, crops, prompts, seeds, strengths, frame counts |
| `experiments/tenstorrent/bold_sample_jobs.json` | Stronger single-frame armor configurations |
| `experiments/tenstorrent/sample_batch_metrics.json` | Thirty-frame measured diffusion timings |
| `experiments/tenstorrent/bold_sample_metrics.json` | Five stronger-armor timings |
| `experiments/tenstorrent/sdxl_portrait_trial.py` | Earlier SDXL refiner investigation |
| `experiments/tenstorrent/PROGRESS.txt`, `RUNNING.txt` | Earlier checkpoints, commands, environment, observations |
| `experiments/tenstorrent/tt-xla-style-requirements.txt` | TT-XLA environment snapshot |

Related implementation commits:

- `28a2afb`: segmentation and neural-style baseline.
- `d437af5`: portrait cartoon runner and experiment preservation.
- `3d02197`: SDXL anime/fantasy runner and measured results.
- `c94b2bb`: five-video batch, person-mask compositing, prompts, and metrics.

The repository's untracked `generated/` contains TT-Metal inspector/watcher
runtime diagnostics, not feature source or deliverable media.

## Experiment progression and discoveries

### Initial large-model route

The user reported that `sunandbean/qwen-image-edit` failed to finish loading even
after more than 60 minutes. This was the motivation for trying other models; the
current implementation does not solve or diagnose that loading failure. Do not
interpret the successful SDXL path as evidence that Qwen works on this setup.

### Segmentation-only effects

SegFormer B0 ADE20K person segmentation ran through native TTNN. `pop` retains
color on people and desaturates the background; `bokeh` blurs the background.
Both worked, but the user considered them too basic, visually unappealing, and
bokeh too slow. Segmentation proved more useful as a component of the later
character pipeline than as the final effect.

### Fast Neural Style

TransformerNet styles `mosaic`, `candy`, `rain_princess`, and `udnie` ran through
TT-XLA in BF16. Warm inference was approximately 0.31 seconds at 512 square and
1.15 seconds at 1024 square; first-call compilation takes tens of seconds.
Aspect-preserving resize, padding, crop, and upscale avoid stretching, but cannot
recover detail discarded before inference. Video inference is now capped at the
first second; `--max-frames` can further shorten it.

The user's `gangnam2.mp4` had black sidebars. Sending the full frame through a
512-square model reduced the actual portrait content to approximately 162×288.
This explained the low-resolution appearance without establishing that the input
file itself was corrupt. `69.mp4` is 2560×1440 at 60 fps without those sidebars.
Manual subject crops were adopted for more useful model resolution. A Shotcut
style sample used a repeated still: it validated compatibility, not motion quality.

### AnimeGAN experiments

AnimeGANv2 ran at 512 square, approximately 0.7 seconds warm; a 1024 experiment
exhausted device memory. AnimeGANv3 Ghibli and portrait-sketch ONNX graphs were
converted to PyTorch and compiled with TT-XLA. Conversion fixes included NHWC
reflection padding, constant reshape dimensions, and the original asymmetric
bilinear 2× upsampling coordinates rather than PyTorch's half-pixel convention.

One-time CPU reference comparisons against original ONNX outputs measured:

| Model | Maximum absolute error | Mean absolute error |
|---|---:|---:|
| Ghibli | 9.51e-6 | 1.12e-6 |
| Sketch | 1.18e-4 | 6.32e-7 |

These CPU runs were conversion validation, not the production inference path.
On P100a, eight-frame Ghibli output took 45.06 seconds for the first inference
and approximately 0.60 seconds warm; sketch took 68.35 seconds first and
approximately 0.52 seconds warm. No neural aten fallback counters were recorded;
sketch reported 14 scalar reads. Ghibli smoothed away eyes in the tested portrait,
and the same defect appeared in the original model reference. It was not fixed
by correcting the conversion. Prior notes record a noncommercial restriction for
AnimeGANv3; this document is not a fresh license review.

### Native SDXL and the warmup-state bug

An early SDXL refiner trial executed its neural pass but first failed while saving
a tensor as though it were a PIL image. A retry produced a corrupted image.
The important discovery was that `compile_image_processing()` mutates scheduler
and latent state during warmup. Inputs must be regenerated after warmup before
producing the first real output. The runner now follows this order:

```python
latents, pe, te = model.generate_input_tensors(**inputs)
if not model.image_processing_compiled:
    model.compile_image_processing()
    latents, pe, te = model.generate_input_tensors(**inputs)
model.prepare_input_tensors([latents, pe[0], te[0]])
images = model.generate_images()
result = pipeline.image_processor.postprocess(
    images[0].unsqueeze(0), output_type="pil"
)[0]
```

Animagine XL 3.1 then produced convincing anime and fantasy portraits from
`69.mp4` at 2 seconds, crop `(1020, 230, 490, 490)`. The first superhero sample
obscured/distorted the face and was rejected. Its revised preset was not visually
validated. The `cycle` preset changes prompts between frames and is a showcase,
not a coherent motion sequence.

Reusing a seed did not prevent clothing and background changes between consecutive
frames. The subsequent batch preserves the original background through compositing,
not through a temporal diffusion model or a prompt instruction.

## Current architecture and execution

```mermaid
flowchart TD
    A[Input video] --> B[FFmpeg seek and autorotate: 3 consecutive PNGs]
    B --> C[Manual square crop resized to 1024]
    C --> D[P100a SegFormer at 512]
    D --> E[CPU label selection and mask cleanup]
    C --> F[P100a Animagine img2img at 1024]
    P[Positive and negative prompts] --> F
    E --> G[Inward feather and composite]
    F --> G
    B --> G
    G --> H[Full-frame PNG and crop comparison]
    H --> I[H264 transition and review clips]
    I --> J[Existing Shotcut / MLT rendering]
```

### Frame preparation and rotation

`prepare_sample_batch.py` copies the curated configuration, seeks with FFmpeg,
and extracts three consecutive decoded PNGs per video. FFmpeg autorotation yields
2160×3840 portrait PNGs for the GoPro sources whose encoded dimensions are
3840×2160 with 90-degree rotation metadata. Crop coordinates refer to these
oriented images. Square crops are resized to 1024×1024 with Lanczos.

The earlier raw-video path in `sw/ttfx_diffusion_tt.py` probes encoded width/height
without accounting for rotation, although FFmpeg can autorotate decoded bytes.
Use the PNG-based batch for these rotated GoPro sources; do not assume the older
CLI has been fixed for this case. The batch uses square manual crops; arbitrary
non-square configurations would be resized to square and could distort content.

### Person segmentation

The model is `nvidia/segformer-b0-finetuned-ade-512-512`. Input RGB is resized to
512×512, scaled to [0,1], and normalized with ImageNet mean `(0.485,0.456,0.406)`
and standard deviation `(0.229,0.224,0.225)`. The class ID is looked up from the
model configuration's `person` label rather than hardcoded.

`SegformerTrace2CQ` runs on device 0 with two command queues,
`l1_small_size=79104`, and `trace_region_size=6434816`. The existing runner is
adapted using `infra.is_wormhole_b0 = lambda: True` to select the tested compatible
path on P100a. This is a version-sensitive workaround, not a general declaration
that P100a is Wormhole. The runner's CPU reference `validate` method is disabled
for normal inference. Logits are copied to host, reshaped, and reduced with argmax.
The binary mask is enlarged to 1024 with nearest-neighbor interpolation and closed
with a 5×5 morphological kernel. Torch and OpenCV thread counts are set to one.

Manual review found false-positive festival decorations in `82` and detached
signage in another sample. `clean_sample_masks.py` intersects `82` masks with a
manually specified polygon and keeps the largest connected component, or the two
largest for `GX012206`. These rules are specific to these scenes and can remove
valid regions on other inputs. They are not automatic tracking or general matting.
Masks are cached once per source frame and reused across styles, including bold.
The segmentation process closes its device before diffusion starts.

### Diffusion

The checkpoint is `cagliostrolab/animagine-xl-3.1`, loaded through
`StableDiffusionXLImg2ImgPipeline` in host float32 with safetensors. The scheduler
is `EulerDiscreteScheduler`. Native `TtSDXLImg2ImgPipeline` uses a 1×1 mesh,
`l1_small_size=32768`, no trace region, `capture_trace=False`, `is_galaxy=False`,
`vae_on_device=True`, and `encoders_on_device=True`.

Text encoders, VAE image encoder, denoiser, and VAE decoder run on P100a. The host
loads weights and performs tokenization, preprocessing, scheduler/noise support,
CPU-side orchestration, file I/O, and compositing. Merely seeing a CPU PyTorch
package does not imply CPU neural inference; the TTNN implementation runs the
network operations on the accelerator.

The batch uses 24 configured inference steps, guidance 7, and seed 42. Effective
img2img denoising work depends on strength, so stronger edits cost more. Each job
encodes its prompts once and reuses embeddings for its frames. `set_strength()`
switches jobs; image latents and scheduler inputs are regenerated for each frame.
Only the first image-processing warmup needs the extra regeneration described above.

### Compositing and its guarantee

For binary source-person mask `M`, compute the inward distance transform and
`alpha = min(distance(M) / 8, 1)`. At 1024-square comparison resolution:

```text
composite = round(source * (1 - alpha) + generated * alpha)
```

Alpha is exactly zero outside the mask. The renderer asserts exact equality of
those output/source pixels before saving each crop PNG. For full-frame output,
it resizes the generated crop and alpha back to the manual crop dimensions and
blends them into the original full-resolution frame. Pixels beyond the crop stay
original. Full-frame alpha interpolation can extend the blend slightly relative
to nearest-neighbor mask boundaries; the exact binary-mask assertion is on the
1024 crop, not a separate full-frame binary mask.

This is output compositing, not diffusion inpainting: the model still generates
the whole crop. Removing the mask does not reduce the expensive diffusion work.
Only pixels outside the estimated mask are guaranteed unchanged. False positives,
mask holes, silhouette changes, and misaligned generated anatomy can still alter
nearby background or leave fragments of the original person. JPEG/H264 compression
also changes pixels; exact equality applies to lossless PNG comparisons.

### Packaging and Shotcut

Each ordinary job produces `raw-NN.png`, `crop-NN.png`, `frame-NN.png`, and metrics.
`transition.mp4` contains three full-frame images at 12 fps (0.25 seconds).
`slow-review.mp4` plays the three crop images at 2 fps (1.5 seconds) for inspection.
Neither is a real-time throughput claim. Frames are consecutive source frames,
with no optical-flow interpolation or synthesized intermediate frames. The clips
have no source audio. H264 uses libx264, CRF 16, yuv420p, and faststart.

The gallery shows source, anime, fantasy, and optional bold-armor stills, links
full-resolution PNGs and full-frame transitions, and includes slow review videos.
The batch's internal `armor` job name is displayed as `Fantasy` for the gentler
column; the optional `bold/` directory supplies the stronger column.

## Samples and prompt configurations

Sources below are local and are not distributed with the repository.

| Source | Start | Oriented crop: x, y, width, height | Character concept |
|---|---:|---|---|
| `/home/juan/Downloads/82.mp4` | 8s | 850,260,1100,1100 | Emerald elven knight |
| `/home/juan/Videos/GamiphyAI_KSGC.mp4` | 8s | 300,0,864,864 | White/cyan sci-fi engineer |
| `/home/juan/Downloads/GX012198.mp4` | 15s | 400,1150,1760,1760 | Gunmetal/sapphire royal guardian |
| `/home/juan/Downloads/GX012206.mp4` | 10s | 0,1680,2160,2160 | Paired blue/ivory knights |
| `/home/juan/Downloads/GX012211.mp4` | 22s | 0,1500,2160,2160 | Black/crimson samurai-inspired hero |

`82` deliberately excludes the first seven seconds containing a company logo.
Gamiphy was found under `Videos`, not the originally requested `Downloads` path.
Each source has three anime frames at strength 0.58, three fantasy frames at
0.65, and one bold-armor frame at 0.82: 35 outputs in total. Bold reuses the first
source frame and is not a validated multi-frame motion sequence.

The exact subject descriptions and prompts are in the two job JSON files. For
example, the complete `82` fantasy positive prompt is:

```text
1woman, solo, adult woman, black hair, smiling, standing, hand on hip, visible face, elven royal knight, fitted emerald and silver plate armor, engraved leaf motifs, green gemstone brooch, fantasy character illustration, masterpiece, best quality, very aesthetic, preserve pose and composition
```

Bold prepends this to each fantasy prompt, as well as raising strength to 0.82:

```text
masterpiece, best quality, anime fantasy RPG character illustration, detailed fitted plate armor, metallic armored chestplate, engraved metal gauntlets,
```

The common negative prompt is:

```text
lowres, blurry, bad anatomy, malformed face, deformed hands, extra fingers, missing fingers, extra limbs, extra people, duplicate face, helmet, face mask, covered face, giant shoulder armor, wings, altered pose, text, watermark, oversaturated, nude, nsfw
```

Bold appends `business suit, ordinary shirt, plain dress, casual clothing`.
Prompt and strength changed together; these experiments do not isolate their
individual contributions. Instructions such as `preserve pose and composition`
and negative `altered pose` are requests to the model, not enforced constraints.

## Performance and interpretation

| Measurement | Recorded result | Scope |
|---|---:|---|
| SegFormer mask generation | About 0.04–0.13s/frame | Warm loop including input read, preprocessing, transfer, postprocessing, mask save; excludes runner startup |
| Anime/fantasy diffusion | 2.628–3.210s/frame; median 2.957s | 29 frames after initial warmup |
| Bold armor diffusion | 3.616–3.622s/frame; median 3.620s | Four frames after initial warmup |
| First ordinary batch frame | 47.900s | Image warmup plus first generation; excludes earlier model load/text encoding |
| First bold batch frame | 47.429s | Same timing boundary |
| Ordinary warm host CPU | Median 2.948 CPU seconds/frame | Approximately one core busy |
| Bold warm host CPU | Median 3.643 CPU seconds/frame | Approximately one core busy |
| Earlier three-frame showcase | 141.21s total | Earlier CLI loading/warmup/run measurement |
| Earlier four-frame anime run | 93.62s total | Earlier CLI initialization and output run |

Batch diffusion timers begin after image preprocessing and prompt encoding and
end after PIL postprocessing. They exclude segmentation, model initialization,
prompt encoding, PNG saving, compositing, and video packaging. The metrics are
not end-to-end response latency. The earlier CLI timings have different boundaries
and should not be directly substituted for batch measurements.

Skipping person segmentation saves only its approximately 0.04–0.13 seconds per
frame, plus unmeasured cleanup/compositing overhead, and avoids a separately
unmeasured model startup. It does not save the 3–3.6-second diffusion pass. The
rough 1–4% comparison is against diffusion time, not a measured complete-pipeline
speedup. Keep masks for visual quality; caching/reusing them is already supported.

## Tests performed and visual results

- Actual hardware runs produced the GAN and native TTNN diffusion outputs; this
  is not a CPU-only demonstration with an unused accelerator.
- ONNX/PyTorch numerical comparisons validated the GAN conversion fixes; they do
  not establish SDXL numerical parity with a CPU reference.
- All 30 ordinary and five bold composite crop PNGs passed exact equality checks
  outside their respective binary person masks.
- FFprobe verified ten ordinary transition clips, each containing three frames:
  2560×1440 for `82`, 1920×864 for Gamiphy, and 2160×3840 for the three GoPros.
- `sw.shotcut_pipeline.edit_clip` rendered the four-frame 1024×1024 `69` anime
  clip successfully. It also rendered `82-anime/transition.mp4` to
  `82-shotcut.mp4`: H264, 1280×720, 12 fps, three frames, approximately six seconds
  for that compatibility run. No claim of automatic timeline insertion is made.
- All gallery media targets were checked to exist. Comparison sheets and masks
  were visually inspected, including consecutive `GX012211` frames.
- Formatting and Ruff checks passed. The `c94b2bb` pre-commit regression run
  reported 881 passed, 6 skipped, and 45 deselected in 57.96 seconds. These are
  repository regression tests, not automated image-quality or P100a coverage.

Visual findings:

- `82`: the anime conversion follows the source pose well. Gentle fantasy barely
  changes the outfit; bold produces distinct engraved emerald armor but changes
  face/gaze and can leave edge artifacts.
- Gamiphy: the stronger white/cyan exosuit is convincing, retaining glasses;
  stylization still changes identity details.
- `GX012198`: stronger silver/gunmetal armor is one of the best results.
- `GX012206`: paired armor works, but certificate edges and person boundaries are
  imperfect. The source document is partly excluded by segmentation.
- `GX012211`: some ordinary frames lose eye detail. Bold changes pose and leaves
  original-hand remnants. The gallery explicitly flags this as a weak result.

Local evidence: `/home/juan/Pictures/69-diffusion-comparison.jpg`,
`/home/juan/Pictures/69-anime-shotcut.mp4`, and
`/home/juan/Pictures/tt-character-samples/index.html`. The latter directory also
contains per-video comparisons, source PNGs/masks, both batch manifests, runtime
metrics, full-frame outputs, reviews, and the `82-shotcut.mp4`/MLT project.

## Reproduction

Validated native environment:

- TT-Metal checkout: `72a6e8bd74bfec75aac7efcf3ecf4ec88b6b753f`.
- Python: `/home/juan/repos/tt-metal/.venv/bin/python`.
- torch `2.7.1+cpu`; ttnn `0.65.1rc17.dev4998`; diffusers `0.35.1`;
  transformers `4.53.0`; safetensors `0.7.0`.
- Cached Animagine revision: `483f0c322568ed13697ed01dd0be07204746d12b`.
  The scripts name the model repository but do not pin `revision=`; retain the
  recorded cache or explicitly pin it when reproducing elsewhere.
- TT-XLA alternatives use `/home/juan/.venvs/tt-xla-style` and
  `pjrt-plugin-tt 1.4.0`; do not mix that environment with native TTNN casually.
- FFmpeg/FFprobe, Pillow, NumPy, and OpenCV are required by the batch; gallery
  labels use `/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf`.

From the repository root, use a fresh output directory. Scripts overwrite named
outputs and are experiments rather than resumable job management. Preparation
copies the checked-in source manifest, whose paths are machine-specific.

```bash
export TT_METAL_ARCH_NAME=blackhole
export PYTHONPATH=/home/juan/repos/tt-metal
TT_PY=/home/juan/repos/tt-metal/.venv/bin/python
TT_OUTPUT=/home/juan/Pictures/tt-character-reproduction

"$TT_PY" experiments/tenstorrent/prepare_sample_batch.py "$TT_OUTPUT"
"$TT_PY" experiments/tenstorrent/make_person_masks.py "$TT_OUTPUT/sources"
"$TT_PY" experiments/tenstorrent/clean_sample_masks.py "$TT_OUTPUT/sources"
"$TT_PY" experiments/tenstorrent/render_sample_batch.py "$TT_OUTPUT"

mkdir -p "$TT_OUTPUT/bold"
ln -s ../sources "$TT_OUTPUT/bold/sources"
cp experiments/tenstorrent/bold_sample_jobs.json "$TT_OUTPUT/bold/jobs.json"
"$TT_PY" experiments/tenstorrent/render_sample_batch.py "$TT_OUTPUT/bold"
"$TT_PY" experiments/tenstorrent/package_sample_batch.py "$TT_OUTPUT"
```

Run device-owning commands sequentially on the single card. First-time downloads,
weight loading, and compilation are additional costs. For new media, configure
source paths, starts, square crops, person descriptions, and frame counts, then
review masks before generation. Do not apply the curated `82` polygon to unrelated
footage. The experimental batch itself does not enforce a nine-frame cap; its
checked-in jobs use three or one. The standalone diffusion CLI enforces 1–9.

For the original unmasked portrait demonstration:

```bash
"$TT_PY" -m sw.ttfx_diffusion_tt \
  --in /home/juan/Downloads/69.mp4 \
  --out /home/juan/Pictures/reproduced-fantasy.mp4 \
  --start 2 --crop 1020 230 490 490 --max-frames 4 \
  --steps 24 --strength 0.7 --preset fantasy
```

The CLI outputs a square insert, not the batch's person-composited full frame.
Its presets describe the original demo subject; use `--prompt` and
`--negative-prompt` for other people.

## Remaining engineering work

The current feature is suitable for selected keyframes and short reviewed inserts.
Production work would need a persistent device worker to avoid repeated startup,
automatic crop/tracking and better masks, resource scheduling alongside camera and
robot workloads, explicit model revision pinning, and measured end-to-end latency.
Pose conditioning or a temporal model would be needed to address changing hands,
faces, costumes, and silhouette; a fixed seed alone is insufficient. Actual
concurrent control/rendering latency has not been benchmarked. None of these future
capabilities is implied by the current Shotcut compatibility test.

## Upstream references used during the experiments

These identify the implementations/models investigated, not new compatibility or
license certifications:

- https://huggingface.co/cagliostrolab/animagine-xl-3.1
- https://huggingface.co/nvidia/segformer-b0-finetuned-ade-512-512
- https://github.com/tenstorrent/tt-metal
- https://docs.tenstorrent.com/tt-forge/model-bring-up-guide.html
- https://github.com/pytorch/examples/tree/main/fast_neural_style
- https://github.com/bryandlee/animegan2-pytorch
- https://github.com/TachibanaYoshino/AnimeGANv3_Portrait_Inference
- https://github.com/TachibanaYoshino/AnimeGANv3

## Background-input A/B follow-up

Branch promoted to `feature/tenstorrent-image-edits`, with PR
https://github.com/RoboJobs/selkabot-app/pull/15 targeting `master`.

The next experiment separates two meanings of background removal: removing the
background before diffusion versus exporting a transparent subject afterward.
`render_sample_batch.py` now accepts optional job field `input_background`:
`original` (default, previous behavior) or `neutral`. Neutral uses the same source
person mask to replace background pixels with RGB (127,127,127) before image
encoding. Both variants are composited over the original source afterward, and
both export RGBA `cutout-NN.png` using the inward-feathered source mask. This is
not a generated-person matte: substantial pose changes can leave incorrect cutout
boundaries. Saved `input-NN.png` records exactly what was supplied to diffusion.

The comparison uses identical frame, crop, prompt, seed 42, and strength within
each original/neutral pair. Fantasy strength is 0.65; bold armor is 0.82. Each
condition contains two consecutive frames, so each usable video produces eight
generated results. The prompt is not changed to request a studio background;
this avoids confounding the background-input comparison with a prompt change.

Source discovery found these discrepancies in the requested six-video list:

- `GX012523` and `GX012515` match the requested December 7 filenames.
- `GX012475` and `GX012481` exist with November 25 prefixes; these matching clip
  IDs are used, with exact filenames stored in the manifest.
- `GX012386` was not found under `/home/juan` during file discovery.
- The available `GX012463` has a November 25 prefix and shows an empty room/title
  cards at the reviewed timestamps, not a person. No character result is claimed.

After the user corrected the list, GX012486 replaces GX012386 and GX012554
replaces GX012463. The six videos are configured in
`experiments/tenstorrent/background_ab_jobs.json`. Component cleanup and a manual
constraint for the darker `GX012481` scene are stored in
`background_ab_mask_cleanup.json` and applied by `clean_background_ab_masks.py`.
These constraints remain sample-specific. The gallery includes original and
neutral model inputs, composites on the source background, checkerboard views of
transparent cutouts, raw diffusion outputs, full-resolution stills, and two-frame
side-by-side reviews at 2 fps. No source audio is included.

Reproduce using the native environment defined above and a fresh output root:

```bash
TT_OUTPUT=/home/juan/Pictures/tt-background-ab-reproduction
"$TT_PY" experiments/tenstorrent/prepare_sample_batch.py "$TT_OUTPUT" \
  --jobs experiments/tenstorrent/background_ab_jobs.json
"$TT_PY" experiments/tenstorrent/make_person_masks.py "$TT_OUTPUT/sources"
"$TT_PY" experiments/tenstorrent/clean_background_ab_masks.py "$TT_OUTPUT/sources"
"$TT_PY" experiments/tenstorrent/render_sample_batch.py "$TT_OUTPUT"
"$TT_PY" experiments/tenstorrent/package_background_ab.py "$TT_OUTPUT"
```

Local output root: `/home/juan/Pictures/tt-background-ab`. The package script
checks exact background preservation for every composite crop and records the
checks in `validation.json`. Transparent cutouts and composites are alternative
exports from the same generated frame, not additional model calls.

The follow-up runs add a further 16 outputs for the two corrected video IDs, for
48 final A/B frames. GX012486 needed an explicit `transpose=2` extraction filter
because the picture itself is sideways. The extraction helper now accepts an
optional per-job `extraction_filter`. Its dark doorway subject was missed by
SegFormer, which selected the colorful poster instead. A manually traced polygon
is recorded in the cleanup configuration for this diagnostic case; do not count
it as an automatic segmentation success. GX012554 provides a clear bespectacled
person shot from the event.

Review rejected the initial GX012481 manual cleanup because it clipped the head.
Its mask constraint was corrected and all eight conditions/frames for that case
were rerun. The final comparison uses the corrected mask. Old trial artifacts are
retained separately in the local output archive, not presented as final results.

Final A/B observations (qualitative, two adjacent frames per condition; not a
statistical model evaluation):

- GX012523: both fantasy variants work; bold versions differ in gaze/costume.
- GX012515: fantasy variants are relatively similar; removing the background is
  not a universal improvement.
- GX012475: the bold original-background pass severely changes the standing
  person's head/pose; neutral input retains the two-person arrangement better.
- GX012481: after correcting the mask, neutral input produces a much clearer
  face and armored figure. Original input still produces major face/silhouette
  errors. Mask/background remnants remain visible in transparent exports.
- GX012554: original input produces fitted dark armor; neutral input introduces
  a large shield and a more stylized character. The neutral fantasy sample can
  introduce an extra hand near the face. Original context can help retain pose.
- GX012486: a dark, distant, partially occluded subject remains an unsuitable
  showcase even with the manual mask. Keep this as a failure diagnostic.

All 48 final crop composites passed exact outside-mask source-pixel equality.
All saved model inputs preserve source pixels within the mask; neutral inputs
are exactly RGB 127 outside it, and original inputs match the entire source crop.
All transparent exports have alpha zero outside their mask. Twelve side-by-side
H264 reviews were probed and contain two frames each. Gallery media links exist.
`background_ab_metrics.json` and `background_ab_validation.json` retain the
measurements and validation summary. These checks establish controlled inputs and
export integrity, not accurate anatomy, identity, or segmentation boundaries.

For the subsequent DreamShaper Lightning, Animagine 4, scheduler compatibility,
mask-intersection, and keyframe-propagation experiments, see
[Quality and consistency follow-up](tenstorrent-quality-consistency.md).
