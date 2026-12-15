# P100a portrait identity and product-quality study

Started 2026-12-15. This is an experimental comparison, not a declaration that
the live feature is ready for sale. The existing Shotcut reveal remains opt-in.
The objective is a recognizable customer transformed into a compelling character,
rather than an attractive character sharing only their glasses or hairstyle.

## Candidate selection

The study uses the existing native TTNN SDXL implementation on one P100a.
All images are generated locally. No customer image is uploaded to a model API.

| Candidate | Reason to test | Revision |
|---|---|---|
| DreamShaper XL Lightning | Current fast game-character baseline | `561086c22aba3925b1e8803a73857f061635c7c3` |
| Animagine XL 4.0 | Specialized anime rendering | `2b7c1b397761bf5bd3cc42e5b39ec99314a75a96` |
| RealVisXL 4.0 | More natural facial proportions and skin; new checkpoint | `26dfe44930964cd70d0a817b6d1cc945c130e38d` |
| RealVisXL + PhotoMaker V1 | Explicit reference-image conditioning | adapter `f68f8e6309bf213d28d68230abff0ccc92de9f30` |

These are hypotheses to evaluate visually, not model-card claims accepted as
measured improvements. Model-specific guidance and step counts mean comparisons
rank recipes, not a checkpoint in isolation.

Primary research:

- [PhotoMaker model card](https://huggingface.co/TencentARC/PhotoMaker): reference
  images condition SDXL through an identity encoder and rank-64 UNet attention
  LoRA. The card explicitly acknowledges weaker customization of Asian male faces
  and remaining hand defects. The adapter is Apache-2.0.
- [PhotoMaker V2](https://github.com/TencentARC/PhotoMaker/blob/main/README_pmv2.md)
  adds InsightFace and claims better identity fidelity. The upstream
  [InsightFace terms](https://github.com/deepinsight/insightface#license) distinguish
  MIT code from pretrained models limited to noncommercial research. V2,
  InstantID and FaceID-based alternatives therefore need dependency/license
  review before a paid deployment; they are not drop-in product choices here.
- [RealVisXL](https://huggingface.co/SG161222/RealVisXL_V4.0) recommends at least
  25 steps; [Animagine](https://huggingface.co/cagliostrolab/animagine-xl-4.0)
  recommends 28 steps and guidance 5 with tag-based prompts. These base models,
  and [DreamShaper](https://huggingface.co/Lykon/dreamshaper-xl-lightning), publish
  Open RAIL++ terms; Apache licensing of an adapter does not replace base terms.
- [Tenstorrent local generator hardware documentation](https://docs.tenstorrent.com/tt-local-generator/)
  lists FLUX, Motif and Z-Image on QB2/multiple Blackhole chips. These are not
  evidence of working identity-preserving generation on this single P100a.
- A separate, newer [TT-XLA Z-Image implementation](https://github.com/tenstorrent/tt-forge-models/blob/main/z_image/pytorch/pipeline.py)
  explicitly supports one Blackhole chip and reports 23.22 GiB resident on a
  31.83-GiB device. This is a credible further candidate, unlike assuming the
  multi-chip demo runs unchanged. Its published path is text-to-image; P100a
  memory headroom, img2img and identity conditioning still require validation.
  [Upstream benchmark investigation](https://github.com/tenstorrent/tt-xla/issues/6010)
  also explains why repeated component eviction can make reported warm times
  misleading. No local Z-Image measurement is claimed here.

## Controlled study

`prepare_identity_study.py` prepares two previously reviewed source portraits:
the real live-camera crouching man (`first_take`, normalized source crop
`[250,0,1080,1080]`) and the smiling woman from GX012523. Cached full frames,
1024-square crops and person masks are reused unchanged. The stored source-video
path is provenance; these experiments operate on the cached normalized images.

Five prompts cover sapphire guardian armor, hand-painted anime, restrained
cyberpunk techwear, Van Gogh oil paint and charcoal/graphite. Three strengths
(0.35, 0.50, 0.65) and seed 42 produce 30 outputs per recipe. Exact prompts and
negatives live in each `jobs.json`; they describe visible features without
inventing a new facial identity. Original surroundings supply generation context.
The existing inward-feathered source-person mask preserves the background exactly
outside the mask in PNG composites. Masks can still contain segmentation errors.

The offline gallery includes an original/generated slider, same-coordinate face
enlargements, full-resolution links, contact sheets, prompts and measured timing.
Generated face enlargement is not face recognition or a likeness score. Human
review must judge face geometry, age, expression, glasses, hairline, anatomy,
costume quality, edge integration and whether the transformation is substantial
enough to sell. A single attractive seed is not a reliability estimate.

## Identity conditioning implementation

`photomaker_reference.py` loads the V1 encoder from an explicit upstream checkout
(`060b4fcb10b76a4554edf565d6106b7e36c968f0`). It loads the checkpoint with
`weights_only=True`, merges the LoRA into host SDXL weights, then removes adapter
metadata before TTNN conversion. Native SDXL sees ordinary fused weights; there
is no CPU UNet or per-step CPU LoRA evaluation.

For one reference image, the class word (`man` or `woman`) occupies the same
position as the official pipeline's prompt after removing its `img` trigger.
Both CLIP tokenizers must agree on that position, and the class token must occur
exactly once. The identity encoder projects the cropped head into 768 + 1280
dimensions. The learned fusion module replaces that positive-prompt token;
negative and pooled embeddings are retained. This experimental first variant
conditions every denoising step, rather than delaying identity injection.

The initial reference backend is single-thread CPU, cached once per person.
`tt_photomaker_vision.py` adds a native P100a implementation of the actual V1
checkpoint's 24-layer, 1024-wide CLIP vision architecture, including patch
projection, attention, QuickGELU MLPs, layer norms and both output projections.
The 257 image tokens are padded to 288; padded keys are masked from attention.
Pixel normalization/patch rearrangement and small prompt fusion remain on CPU.
Device weights are released explicitly. This is an experimental port, not an
upstream-supported PhotoMaker pipeline.

`validate_photomaker_vision.py` compares two references against the original
PyTorch model and requires cosine similarity and Pearson correlation >= 0.995.
Those measurements assess implementation equivalence of reference embeddings;
they do **not** measure resemblance of the final generated faces. An actual
validation report is required before accepting the P100a reference backend.

## Timing boundaries and reproduction

Outputs go to `~/Pictures/tt-product-identity/`. Run one device-owning process at
a time. The render runner records model/text initialization separately in
`startup.json`; first-image compilation remains in the first frame's metric.
Per-frame model-call time excludes text encoding, reference extraction, loading,
PNG I/O and compositing. Reference extraction has separate wall/CPU measurements.
CPU seconds divided by wall seconds describes aggregate CPU use during the
timed region; it is not a count of neural operations offloaded to the host.

The first attempt encountered severe disk waits while system `fstrim` was active
on the host's SATA disk. The user stopped that service. Import/load delays from
this period must not be quoted as P100a inference performance.

```bash
.venv/bin/python experiments/tenstorrent/prepare_identity_study.py \
  ~/Pictures/tt-product-identity/lightning

TT_METAL_ARCH_NAME=blackhole PYTHONPATH=/home/juan/repos/tt-metal \
 /home/juan/repos/tt-metal/.venv/bin/python \
 experiments/tenstorrent/render_sample_batch.py \
 ~/Pictures/tt-product-identity/lightning \
 --model Lykon/dreamshaper-xl-lightning --variant fp16 \
 --steps 8 --guidance 2 --timestep-spacing trailing

TT_METAL_ARCH_NAME=blackhole PYTHONPATH=/home/juan/repos/tt-metal \
 /home/juan/repos/tt-metal/.venv/bin/python \
 experiments/tenstorrent/validate_photomaker_vision.py \
 ~/Pictures/tt-product-identity/lightning

.venv/bin/python experiments/tenstorrent/package_identity_study.py \
 ~/Pictures/tt-product-identity
```

## Results

The first 30-image DreamShaper comparison showed that low img2img strength
preserves clothing, glasses and broad lighting more reliably than it preserves
identity. The model can redraw eyes, facial proportions and hands at every
strength. The stronger 40-image PhotoMaker/RealVisXL comparison improved
glasses, hair and smile continuity, but remained mostly a polished semi-real
portrait. Warm P100a generation was approximately 1.15 seconds for DreamShaper
and 4.6 seconds for the 28-step PhotoMaker/RealVisXL recipe.

The cute family-animation recipe was tested with RealVisXL at strengths 0.65,
0.80 and 0.90 for both reviewed subjects. The full prompt and negative prompt
are shown beside every output in the generated HTML gallery. It produced warmer
faces and more appealing costumes. The woman at 0.80 retained a recognizable
smile and produced a clean decorated costume; the man at 0.90 retained glasses,
hair and beard but still changed facial geometry. A separate Animagine XL 4
batch used the same identity conditioning, three cute styles and the same three
strengths. It produced clearer illustrated linework but introduced severe crop
and face errors on some subjects.

The full-body cute-armor follow-up added explicit “same camera framing”, “same
pose”, “full body visible” and close-up/cropping negatives. It produced six
additional P100a images. The woman held a coherent composition and costume;
the man still became a close portrait. This demonstrates that text alone does
not provide structural pose control for this img2img path. The next product
candidate should therefore combine a pose/layout control path with explicit
identity protection, or use a source-person composite with a harmonized face,
rather than continue increasing prompt strength.

Prompt-labeled galleries:

- `/home/juan/Pictures/tt-product-identity/photomaker-high-strength/results.html`
- `/home/juan/Pictures/tt-product-identity/storybook-photomaker/results.html`
- `/home/juan/Pictures/tt-product-identity/cute-animagine/results.html`
- `/home/juan/Pictures/tt-product-identity/fullbody-cute/results.html`

The most useful follow-up is `/home/juan/Pictures/tt-product-identity/full-reference/results.html`.
Here PhotoMaker receives the entire 1024-square source crop instead of a tight
face crop. At strength 0.90 the live man retains recognizable curly hair,
rectangular glasses, beard and a plausible crouching action while receiving a
coherent silver/blue armored costume. At strength 0.65 the pose is closest to
the source. The woman retains her smile and hair across the settings, although
the same armor wording often becomes a ceremonial jacket rather than plate armor.
This whole-crop reference is currently the preferred identity recipe.

`identity_pose_lock.py` was also tested as a postprocess. It aligns the source
face with a generated face and constrains the AI pixels to the source silhouette.
It is useful for diagnosing the identity/pose tradeoff, but the face angle and
lighting mismatch can create a visible seam, so it is not promoted to product
output. A robust production lock needs facial landmarks or an identity-aware
inpainting/control model instead of bounding-box compositing.

No candidate has been promoted to the livestream defaults. The current evidence
supports a paid-product direction only after a face/pose lock is added and human
review rejects outputs with altered eye geometry, changed age, or detached hands.
