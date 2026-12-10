# P100a character quality and consistency follow-up

The next experiment integrates these generated keyframes with the real single-
and two-camera Shotcut project writers:
[short character reveals between slowdowns](tenstorrent-shotcut-reveals.md).

This experiment compares the existing Animagine XL 3.1 pipeline with two new
checkpoints and a different temporal strategy. It uses the same source crops and
neutral-background inputs from GX012554, GX012475, and GX012481. Both strengths
0.65 and 0.82 are tested on two consecutive frames: 12 generations per candidate.
These are small qualitative pipeline comparisons, not statistical model rankings.
Prompts and guidance differ between model families, so this does not isolate the
checkpoint as the only cause of differences.

## Candidates and evidence

- DreamShaper XL Lightning: https://huggingface.co/Lykon/dreamshaper-xl-lightning
  Cached revision `561086c22aba3925b1e8803a73857f061635c7c3`. Uses FP16 weight files
  loaded into the existing float32 host pipeline and converted to native TTNN.
  The author demonstrates 4 steps, guidance 2, and DPM-Solver. Our tested native
  adaptation uses 8 configured Euler steps, trailing spacing, guidance 2, and
  img2img strength 0.65 or 0.82 (5 or 6 effective denoising steps). This is not the
  author's exact sampler recipe.
- Animagine XL 4.0: https://huggingface.co/cagliostrolab/animagine-xl-4.0
  Cached revision `2b7c1b397761bf5bd3cc42e5b39ec99314a75a96`. Model-family claims of
  improved anatomy/stability motivated testing; they are not taken as measured
  improvements on this hardware. The trial uses 28 configured Euler steps,
  leading spacing, guidance 5, two strengths, and shorter tag-based prompts.
- FLUX was researched but not represented as tested on P100a. The available
  native implementation describes multi-device QuietBox/Galaxy configurations:
  https://github.com/tenstorrent/tt-metal/blob/main/models/tt_dit/models/Flux1.md
  No single-card port or performance claim is made here.

All candidate neural encoding, denoising, and decoding executes on the P100a.
No cloud image generation is involved. CPU handles the existing preprocessing,
I/O, compositing, scheduling, and the explicitly described optical flow below.

## Implementation discoveries

`render_sample_batch.py` now accepts `--model`, `--variant`, `--steps`,
`--guidance`, and `--timestep-spacing`, and records `run-config.json`.
Defaults retain the previous Animagine 3.1/24-step/guidance-7/leading setup.

The first Lightning attempt failed: native `TtEulerDiscreteScheduler` asserts
that its constructor uses leading timestep spacing. Its custom-timestep path is
supported, however. The runner builds a reference Diffusers Euler schedule,
constructs the native scheduler through its leading-compatible path, then passes
the requested explicit timesteps into `generate_input_tensors`. A runtime
`torch.allclose` assertion checks the native sigma schedule against the reference
at tolerance 1e-5 for non-leading schedules. This preserves the Euler schedule;
it does not implement DPM-Solver or Euler ancestral. All denoising stays on P100a.
The first-image warmup/input-regeneration fix remains necessary.

CLIP warnings showed that long positive prompts were truncated after 77 tokens,
including trailing pose-preservation wording. The Lightning trial retains these
logged truncations; its recorded prompts should not be assumed fully consumed.
The Animagine 4 trial uses compact subject/anatomy/armor tags. Prompt instructions
still do not enforce pose or identity even when they fit the context.

## Temporal strategy

`experiments/tenstorrent/propagate_character.py` generates no new neural images.
It takes an existing P100a-generated first frame and transports it through eight
consecutive decoded source frames using 512-square OpenCV DIS optical flow.
Forward/backward flow consistency produces a confidence mask; uncertain regions
blend toward the original footage. The source person matte is warped with the
keyframe, with inward feathering and bounds handling. Original full-resolution
footage supplies the surrounding background. The result is encoded at 12 fps.

This preserves the keyframe's costume and face instead of asking diffusion to
redraw them independently. It cannot reconstruct newly revealed surfaces and can
show original/generated mixtures at boundaries. Large motion, occlusions, scene
cuts, and an incorrectly posed first-frame character remain failure cases. Flow
computed on the real person is only an approximation for a changed silhouette.
This is not a temporal diffusion model, a tracking guarantee, or eight independent
P100a generations. CPU OpenCV threads are capped at one.

The optical-flow timer includes gray conversion, two flow passes, confidence,
warping, and crop compositing. It excludes decoding, PNG I/O, full-frame resize,
and encoding. Initial observations were around 0.04 seconds/frame on GX012554;
full measurements remain in each output's `temporal/JOB/metrics.json`.

## Preliminary measured results

DreamShaper XL Lightning completed all 12 P100a generations. Warm generation
was 1.316–1.485 seconds/frame (median 1.481), compared with the previous bold
Animagine 3.1 pass at approximately 3.6 seconds. First measured inference was
45.47 seconds including image warmup but excluding earlier model initialization.
Timer boundaries are unchanged from the batch runner; these are not end-to-end
job latencies. Lower strengths and fewer effective steps contribute to speed.

GX012554 at strength 0.65 produced a much clearer game-style face and fitted armor
with more plausible hands than the prior anime result. Higher strength changes
identity and outfit more. GX012475's lower-strength frames retain the arrangement
better; higher strength enlarges heads and changes proportions. GX012481 remains
an important counterexample: independent frames can change armor/shield even with
the same seed. Faster, detailed generation does not itself solve temporal stability.

## Reproduction and artifacts

Use the native environment documented in `tenstorrent-character-transitions.md`.
New weights require additional download time and disk space. Each candidate uses
its own output root, with a `sources` symlink to the existing A/B sources and a
copied job manifest from `experiments/tenstorrent/quality/`.

```bash
TT_METAL_ARCH_NAME=blackhole PYTHONPATH=/home/juan/repos/tt-metal \
 /home/juan/repos/tt-metal/.venv/bin/python \
 experiments/tenstorrent/render_sample_batch.py /home/juan/Pictures/tt-quality-lightning \
 --model Lykon/dreamshaper-xl-lightning --variant fp16 \
 --steps 8 --guidance 2 --timestep-spacing trailing

TT_METAL_ARCH_NAME=blackhole PYTHONPATH=/home/juan/repos/tt-metal \
 /home/juan/repos/tt-metal/.venv/bin/python \
 experiments/tenstorrent/render_sample_batch.py /home/juan/Pictures/tt-quality-anim4 \
 --model cagliostrolab/animagine-xl-4.0 --steps 28 --guidance 5 \
 --timestep-spacing leading

/home/juan/repos/tt-metal/.venv/bin/python \
 experiments/tenstorrent/propagate_character.py /home/juan/Pictures/tt-quality-lightning \
 GX012554-lightning-0.65 --frames 8
```

Run device-owning processes sequentially. Model revisions are recorded above but
not enforced by `revision=` in the loader. The gallery packager is specific to
these local experiment paths: `experiments/tenstorrent/package_quality_trials.py`.

## Completed candidate comparison and export checks

Animagine 4 completed all 12 generations. Its warm range was 3.452–4.134 seconds
(median 4.107), with 46.61 seconds for the measured first inference/warmup. It is
not a speed improvement. At 0.65, GX012554 has a cleaner anime face and hand than
the earlier pass; two-person results still lose some outfit transformation and
can change proportions. Lightning at 0.65 is the preferred tested candidate for
a detailed game-character look with fewer severe anatomy changes. Higher strength
can exaggerate heads, change identities, and introduce shields or different outfits.

The final gallery at `/home/juan/Pictures/tt-quality-comparison/index.html` compares
source, Animagine 3.1, Lightning at both strengths, and Animagine 4 at both strengths.
It also includes eight-frame keyframe-propagation clips for GX012554. These use
one generated anchor plus source motion; they are not independent diffusion frames.
Flow/blend median was 0.0495s for the Lightning export and 0.0407s for Animagine 4.
Mean forward/backward confidence over the initial person region falls as low as
0.409 by frame eight, so fallback blending is material, not merely theoretical.
Visual inspection of frames 1, 4, and 8 found stable costume/face appearance with
some source-detail mixing at uncertain edges. This is evidence for a short-burst
use case, not general video tracking or occlusion handling.

Optional matte refinement was tested separately: copy the six lower-strength
Lightning raw outputs to `generated-mask-inputs/CASE-crop-NN.png`, run the existing
P100a `make_person_masks.py` on that folder, then run `refine_generated_mattes.py`
on the Lightning output root. The refined alpha uses the intersection of source
and generated person masks, followed by inward feathering. It retains about
96.1–99.4% of the original mask across these samples. This gives small boundary
cleanup, does not repair anatomy, and is not enabled as the default. Original
results remain intact for comparison.

All 24 candidate crop composites passed exact outside-source-mask pixel equality.
The six optional refined crops passed the same assertion. Both single-person
propagation MP4s contain eight H264 frames. Gallery links were checked to exist.
The Lightning GX012554 transition was rendered with `sw.shotcut_pipeline.edit_clip`
to `temporal/GX012554-lightning-0.65/shotcut.mp4`: 1080×1920, 12 fps, eight frames.
These are export/integration checks; none proves correct anatomy or identity.

Measured records, complete job prompts, configurations, and validation summaries
are saved under `experiments/tenstorrent/quality/`. The tests favor Lightning plus
reviewed-keyframe propagation for brief transitions. Native ControlNet/pose control,
identity embeddings, and true temporal diffusion were not implemented or claimed
as working. Reliable handling of new poses and occlusions remains unresolved.

An additional eight-frame GX012475 two-person Lightning-0.82 propagation test
also retained both costumes/faces across inspected frames 1, 4, and 8. The stronger
keyframe's enlarged heads/proportions remain: propagation stabilizes existing
appearance, including defects. Its H264 export has eight frames; timing records
are saved as `quality/two_person_flow_metrics.json` and the clip is in the gallery.
