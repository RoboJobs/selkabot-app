# Tenstorrent Kai robot-arm hero pipeline

## Decision

Kai footage is a strong match for a short, identity-preserving “hero moment”
product. The recordings are vertical 1080×1920 GoPro clips at 30 fps with audio,
bright event lighting, a mostly stationary branded backdrop, and people who hold
poses for several seconds. Re-running diffusion on every frame is the wrong
trade-off on a single P100a: it is slow, flickers, and changes identity. The
recommended product edit is one generated anchor plus a short optical-flow
transport, composited into the ordinary Shotcut/MLT timeline.

## Kai footage review

The eight clips in `/home/juan/Downloads/kai` are 9.7–17.6 seconds long and all
have audio. They contain:

* single-person poses (GX012667, GX012669, GX012690, GX012698),
* two-person poses (GX012681, GX012684),
* a three-person pose (GX012687), and
* a mother/son-style two-person pose (GX012701).

The camera moves inward or sideways while the subject is on the red-carpet area.
The backdrop has large Korean/English lettering, QR codes and a visible SelkaBot
watermark. Those details make a per-frame generated background especially risky:
diffusion will rewrite text and the background will visibly jump. The person is
the only region that should change during a hero reveal.

## Edit recipe

1. Pick a stable pose at an existing slowdown-gap midpoint (normally 4–6 seconds).
2. Extract one 1024-square subject crop. Do not include a neighbour's hand or face;
   crowded event crops cause PhotoMaker to invent a group.
3. Run SegFormer person segmentation on the P100a once for the anchor. Feather the
   mask inward so the background remains byte-for-byte unchanged outside the matte.
4. Generate one RealVisXL SDXL-Img2Img anchor with PhotoMaker V1. Use strength
   0.65 for identity-first character delivery; use the `enhance` style at 0.35
   for a restrained face/lighting cleanup, or 0.8 only as an optional “more
   costume” variant.
   The model input is neutralized outside the person mask by default; this keeps
   booth lettering and QR codes out of the diffusion problem while the original
   background is restored during compositing.
5. Transport the generated anchor over 9–18 frames (0.3–0.6 s) with DIS optical
   flow. Use a smooth attack/hold/release envelope, exact source frames at the two
   ends, and confidence-weighted fallback to the live frame.
6. Add the insert as a hidden-audio overlay in the existing MLT project. Shotcut
   keeps the original soundtrack, watermark filters, camera exposure, and any
   single-/dual-camera edit intact.
7. Reject an anchor automatically when it contains multiple people, a missing face,
   a cropped head, or low flow confidence. The customer-facing fallback is the
   existing non-AI Shotcut render.

The implementation is [`experiments/tenstorrent/kai_product_pipeline.py`](../../../experiments/tenstorrent/kai_product_pipeline.py).
For iterative tuning, [`kai_prompt_search.py`](../../../experiments/tenstorrent/kai_prompt_search.py)
generates six candidates in one accelerator session, records face-count gates,
and produces a contact sheet before the expensive video render.
It calls the existing [`make_person_masks.py`](../../../experiments/tenstorrent/make_person_masks.py),
[`render_sample_batch.py`](../../../experiments/tenstorrent/render_sample_batch.py),
[`reveal_motion.py`](../../../experiments/tenstorrent/reveal_motion.py), and
[`shotcut_reveal.py`](../../../experiments/tenstorrent/shotcut_reveal.py), so the
same code path works for a future Take manifest and for the current FPV-only Kai
files.

## Reproduction

The first run downloads the RealVisXL snapshot and compiles TTNN graphs. Run one
P100a-owning process at a time:

```bash
TT_METAL_ARCH_NAME=blackhole \
PYTHONPATH=/home/juan/repos/photobot:/home/juan/repos/tt-metal \
/home/juan/repos/tt-metal/.venv/bin/python \
experiments/tenstorrent/kai_product_pipeline.py \
/home/juan/Downloads/kai/kai2026day2_20261212_114322_fpv_GX012669_watermarked.mp4 \
/home/juan/Pictures/kai-product/GX012669-armor \
--anchor 5.0 --style armor --identity-word man \
--subject-description 'adult man with rectangular black glasses, short dark hair, friendly round face'
```

Use `--input-background original` only when a generated background is desired;
`neutral` is the product default.

The crop is detected automatically in this example. For a profile, hat, child,
or crowded frame, pass an explicit square crop after reviewing the contact sheet.
The pilot used `[0, 379, 886, 886]`; the value is recorded in `manifest.json`.

Styles currently provided are `armor`, `storybook`, `cyberpunk`, and experimental
`enhance`. The first three have been visually reviewed on GX012669. `enhance`
uses strength 0.35 and is a useful starting point for face/lighting cleanup, but
it remains behind the acceptance gate until a face-only retouch/inpainting pass
removes occasional generated clothing/background artifacts. The output folder
contains the generated anchor, propagated insert, editable `.mlt`, rendered MP4,
contact sheet, `jobs.json`, and `manifest.json` with the exact prompt (including
the identity description), crop, timeline and propagation metrics.

Reviewed pilot outputs:

* `kai-armor.mp4`: identity-preserving sapphire/gold hero armor.
* `kai-storybook.mp4`: the safest cute family-animation treatment.
* `kai-cyberpunk.mp4`: a higher-contrast social-share treatment.
* `kai-enhance.mp4`: experimental natural retouch; do not sell it until the
  face-only mask is tightened.

## Experiments and findings

The first Kai pilot used GX012669 at 5.0 s. SegFormer took about 0.07 s for one
anchor mask, optical-flow propagation took about 10 s for 18 frames using one CPU
thread, and the P100a generated one RealVisXL + PhotoMaker anchor in about 49 s
after model compilation. The full Shotcut/MLT render preserved the source audio.

Two deliberately diagnostic runs exposed an important quality gate: a full-width
crop or a weak identity description made PhotoMaker synthesize several armored
people. The generated pixels were attractive but unusable when composited. The
pipeline therefore tightens the crop, uses `one <identity> only`, adds group/crowd
negatives, uses explicit visible identity cues, and defaults to strength 0.65. A
multi-person or low-confidence anchor should be rejected rather than sold.

The first controlled search tested strengths 0.45, 0.55, 0.65 and 0.75, a cute
prompt suffix, and original versus neutral diffusion backgrounds. The 0.45 and
0.55 original-background candidates produced two and three detected faces and
were rejected. The neutral-background 0.65 candidate retained one face, produced
the strongest armor detail, and kept booth text stable; it was promoted to the
full render in `GX012669-armor-neutral065-final`.

For two- and three-person Kai clips, the product should either generate one
identity per person in separate person masks, or offer a “group storybook” mode
whose prompt explicitly asks for the same number of people. Applying a one-person
anchor to a group is not acceptable.

## Model and licensing choices

* **Current P100a path:** RealVisXL V4 + PhotoMaker V1 + SegFormer. This is the
  only path already exercised on the installed single device and gives the best
  identity/style balance so far.
* **Anime option:** Animagine XL 4 is a useful illustrated variant, but it tends to
  crop or deform full bodies; use it only for a portrait hero moment.
* **Speed option:** DreamShaper XL Lightning is a fast fallback when a customer
  prefers a lighter style over maximum fidelity.
* **Do not make CodeFormer or InsightFace-pretrained PhotoMaker V2 the paid default
  without a separate commercial license review.** Their upstream repositories
  describe non-commercial restrictions on the released pretrained assets.
* **Background switching:** keep the original background for the hero reveal. A
  generated background plate can be added later, but it must be camera-motion
  warped and held stable; rediffusing a full portrait frame is likely to rewrite
  booth text and QR codes.

The Tenstorrent `tt-local-generator` catalogue documents newer diffusion/video
models, but its image/video examples target Blackhole QB2 or multi-chip systems.
They are not yet a drop-in single-P100a identity-edit path, so this pipeline does
not claim support for them.

## Shotcut integration boundary

`sw.livestream.PostProcessor` already accepts a per-clip project transform, and
the MLT helper inserts a video-only overlay under the existing audio/watermark
tracks. In production, the Take manifest should provide the FPV/TPV source and
the slowdown windows. The planner can then place one hero reveal in the centre of
each post-slowdown normal-speed interval, while the dual-camera compositor keeps
the TPV/FPV synchronization unchanged.

## Acceptance gates

Before shipping an edit, measure:

* identity: face embedding similarity against the anchor and no unintended second
  face in the matte;
* temporal: flow confidence above 0.75 for the middle frames and exact source at
  the boundaries;
* background: pixels outside the person matte unchanged except for codec noise;
* timeline: source frame count, FPS and audio hash equal to the base Shotcut render;
* visual: no text/QR-code rewrite, hand deformation, eye asymmetry or hard matte
  rectangle in a frame-by-frame review.

Only anchors passing all five gates should be included in a paid output. The
contact sheet and `manifest.json` make every prompt and setting auditable.
