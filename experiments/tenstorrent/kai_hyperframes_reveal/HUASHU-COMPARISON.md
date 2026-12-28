# Huashu vs HyperFrames comparison

Both versions are local renders of the same Shotcut/MLT + P100a armor source, so the comparison isolates motion design rather than model output.

| Dimension | HyperFrames armor v2 | Huashu Cinematic Morph |
| --- | --- | --- |
| Hook | “Meet your hero” | “The frame remembers” |
| Reveal cue | Gold scan + halo | Identity-lock ring that contracts into the title |
| AI explanation | Editorial label: “Fantasy armor / identity preserved” | Explicit process card: “Keep the person. Change the world.” |
| Motion rhythm | Fast social reveal, restrained overlays | Slow–fast–boom–stop, with a deliberate pause before the result |
| Typography | Sans-serif, product/editorial | Serif narrative headline + sans-serif process labels |
| Ending | Small fade-in/fade-out footer | Firm end-card hold: “Recast, not replaced” |
| Best use | Immediate social hook and recognizable armor payoff | Premium product story that communicates identity preservation |

## Validation

- Both compositions use the same 1080×1920, 30 fps, 17.536 s source and preserve AAC audio.
- HyperFrames check was run on the project; the Huashu composition is executed through the same deterministic HyperFrames backend recommended by Huashu's motion module.
- Review frames are captured at the generated interval (3.95, 4.65, 4.90, 5.30 s), the hero hold (8.65 s), and the ending (14.90, 16.068 s).

## Decision

Keep HyperFrames armor v2 as the fast default. Keep Huashu Cinematic Morph as the premium tier candidate: its process card and hard end hold make the identity-preservation promise clearer, while the HyperFrames version is more immediately legible in a short social feed.
