"""Run the actual livestream PostProcessor with a scoped P100a reveal preparation.

No robot connection and no uploads. The two-camera sync/planner, fallback,
normalization, slowdowns, watermarks, soundtrack and melt invocation are the app's.
The person crop is an explicitly reviewed experiment input, not auto-detection.
"""

import argparse
import json
import logging
import queue
from pathlib import Path

from experiments.tenstorrent.live_reveal import RevealPreparation
from sw.livestream import Clip, PostProcessor
from sw.shotcut_hooks import project_transform
from sw.shotcut_watermark import watermarks_for


class LiveExperimentProcessor(PostProcessor):
    """Only supplies the scoped hook; the inherited processing path does the work."""

    def _process(self, clip):
        with project_transform(self.preparation):
            super()._process(clip)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument(
        "--crop",
        type=int,
        nargs=4,
        default=None,
        help="x y w h; default: fits the frame shape",
    )
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    root = args.root.resolve()
    capture = json.loads((root / "capture.json").read_text())
    output = Path(capture["output"])
    clip = Clip(
        original=Path(capture["fpv"]),
        watermarked=output,
        qr_file=output.with_suffix(".png"),
        key=output.name,
        watermarks=watermarks_for(None),
        fadein_image=Path(capture["fadein"]) if capture["fadein"] else None,
        fadeout_image=Path(capture["fadeout"]) if capture["fadeout"] else None,
        motion=capture["motion"],
        motion_offset_s=capture["motion_offset_s"],
        slow_motion_percent=capture["slow_motion_percent"],
        exposure=capture["exposure"],
        take_manifest=Path(capture["manifest"]),
    )
    events = queue.Queue()
    done = []
    errors = []
    processor = LiveExperimentProcessor(
        upload=False,
        events=events,
        on_done=done.append,
        on_error=lambda clip, error: errors.append(str(error)),
    )
    preparation = RevealPreparation(root / "ai", clip, args.crop)
    processor.preparation = preparation
    processor.submit(clip)
    processor.stop()
    try:
        while processor._thread.is_alive() or not events.empty():
            try:
                events.get(timeout=0.5)()
            except queue.Empty:
                pass
    finally:
        processor._thread.join()
    if errors or not done or not preparation.success:
        raise RuntimeError(
            f"Live AI experiment incomplete: {errors}; AI={preparation.success}"
        )
    print(f"FINAL VIDEO: {output}", flush=True)


if __name__ == "__main__":
    main()
