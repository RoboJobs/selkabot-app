# Review — v2

## Measured

- All three outputs: 1080x1920, 30 fps, 17.536 s authored duration, H.264 video and AAC audio.
- HyperFrames check: 0 errors for lint, runtime, layout, craft, and audio; the full report is under `.hyperframes/artifacts/checks/`.
- Review frames were captured at 3.95, 4.65, 4.90, 5.30, 8.65, 14.90, and 16.068 seconds.

## Looked

- The source booth and watermark remain stable outside the intentional AI insert.
- The generated armor is identifiable at 4.90 s and the gold ring/scan makes the short transition legible on a phone-sized frame.
- The lower title block stays away from the face and hands; the end mark is readable without becoming a second logo.

## Weakest shot and next experiment

The weakest moment is the final source-only tail after the title fades: it is clean but not as memorable as the reveal. A next cycle should test a very short final pose-freeze or a second, lower-amplitude glint, while preserving the original audio and avoiding another diffusion pass. Do not extend the P100a-generated interval until identity stability is measured on another single-person clip.

Review artifacts:

- `review-v1/review-beats.jpg` — initial pass and timing problem.
- `review-v2/contact-sheet.jpg` — exact-time v2 review.
- `renders/v2/armor-v2.mp4` — selected output.
- `renders/v2/storybook-v2.mp4` and `renders/v2/cyberpunk-v2.mp4` — alternate product directions.
