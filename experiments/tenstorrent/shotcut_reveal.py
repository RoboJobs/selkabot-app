"""Opt-in experiment: place short person reveals in existing Shotcut projects.

No neural runtime is imported here. Generate the anchor with render_sample_batch.py
on the P100a first. Timeline operations use the actual MLT playlist, so smoothing,
opening stills and inserted tripod shots contribute their real rendered lengths.
"""

from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path
from xml.etree import ElementTree as ET


@dataclass(frozen=True)
class Reveal:
    source_start: int
    output_start: int
    frames: int
    anchor: int
    producer: str


def plan_reveals(
    xml: str,
    fpv_producers: set[str],
    slowdowns: list[tuple[int, int]],
    source_end: int,
    frames: int = 18,
    guard: int = 3,
    minimum_frames: int = 9,
) -> list[Reveal]:
    """One reveal per post-slowdown gap, entirely inside a normal FPV entry.

    All times are integer frames on the output-rate source grid. Callers explicitly
    identify normal-speed FPV producers (main, or the appropriate shot_N names).
    Prefer the gap midpoint; move within its longest usable piece after cutaways.
    Never bridge a cut, fade, slowdown, or a too-short interval.
    """
    if not 3 <= minimum_frames <= frames or guard < 0:
        raise ValueError("need at least three reveal frames and a nonnegative guard")
    windows = sorted(slowdowns)
    if any(a < 0 or b <= a or b > source_end for a, b in windows):
        raise ValueError("invalid slowdown range")
    if any(b > c for (_, b), (c, _) in zip(windows, windows[1:])):
        raise ValueError("overlapping slowdowns")
    root = ET.fromstring(xml)
    producers = {p.attrib["id"]: p for p in root.findall("producer")}
    playlist = root.find("playlist[@id='playlist_v1']")
    if playlist is None:
        raise ValueError("not a supported Shotcut pipeline project")
    visible = []
    cursor = 0
    for entry in playlist:
        if entry.tag == "blank":
            cursor += int(entry.attrib["length"])
        elif entry.tag == "entry":
            first = int(entry.attrib.get("in", 0))
            length = int(entry.attrib["out"]) - first + 1
            pid = entry.attrib["producer"]
            if pid in fpv_producers:
                producer = producers[pid]
                service = producer.findtext("property[@name='mlt_service']")
                if service != "avformat-novalidate":
                    raise ValueError("reveal producer must be normal-speed avformat")
                source = int(producer.attrib.get("in", 0)) + first
                visible.append((source, source + length, cursor, pid))
            cursor += length
    result = []
    for i, (_, low) in enumerate(windows):
        high = windows[i + 1][0] if i + 1 < len(windows) else source_end
        preferred = (low + high) // 2
        candidates = []
        for start, end, output, pid in visible:
            lo, hi = max(start, low) + guard, min(end, high) - guard
            length = min(frames, hi - lo)
            if length < minimum_frames:
                continue
            first = max(lo, min(preferred - length // 2, hi - length))
            anchor = first + length // 2
            candidates.append(
                (
                    abs(anchor - preferred),
                    -(hi - lo),
                    Reveal(first, output + first - start, length, anchor, pid),
                )
            )
        if candidates:
            result.append(min(candidates, key=lambda c: c[:2])[2])
    return result


def add_reveals(xml: str, inserts: list[tuple[Reveal, Path]]) -> str:
    """Add full-frame precomposited inserts under watermarks, keeping base audio.

    Sparse overlay blanks leave the original picture untouched elsewhere. Inputs
    must match the project's dimensions/rate and the declared reveal frame count;
    the experiment driver probes them before calling this function.
    """
    if not inserts:
        return xml
    root = ET.fromstring(xml)
    main = root.find("tractor[@id='tractor0']")
    if main is None or root.find("tractor[@id='ai_body']") is not None:
        raise ValueError("unsupported or already patched project")
    body_track = main.find("track[@producer='playlist_v1']")
    if body_track is None:
        raise ValueError("missing main video track")
    total = int(main.attrib["out"]) + 1
    overlay = ET.Element("playlist", id="ai_inserts")
    cursor = 0
    for i, (reveal, path) in enumerate(
        sorted(inserts, key=lambda p: p[0].output_start)
    ):
        first, length = reveal.output_start, reveal.frames
        if first < cursor or length < 1 or first + length > total:
            raise ValueError("overlapping or out-of-range reveal")
        if first > cursor:
            ET.SubElement(overlay, "blank", length=str(first - cursor))
        pid = f"ai_{i}"
        producer = ET.Element(
            "producer", id=pid, attrib={"in": "0", "out": str(length - 1)}
        )
        for name, value in (
            ("resource", path.resolve()),
            ("mlt_service", "avformat-novalidate"),
            ("length", length),
        ):
            ET.SubElement(producer, "property", name=name).text = str(value)
        # Full-frame inserts are made from the normalized, unexposed source.
        # Match the camera's exposure instead of making the room pulse darker.
        original_producer = root.find(f"producer[@id='{reveal.producer}']")
        if original_producer is not None:
            for effect in original_producer.findall("filter"):
                if effect.attrib.get("id", "").startswith("exposure_"):
                    copied = deepcopy(effect)
                    copied.set("id", f"exposure_{pid}")
                    producer.append(copied)
        root.insert(list(root).index(main), producer)
        ET.SubElement(
            overlay, "entry", producer=pid, attrib={"in": "0", "out": str(length - 1)}
        )
        cursor = first + length
    if cursor < total:
        ET.SubElement(overlay, "blank", length=str(total - cursor))
    root.insert(list(root).index(main), overlay)
    body = ET.Element(
        "tractor", id="ai_body", attrib={"in": "0", "out": str(total - 1)}
    )
    ET.SubElement(body, "track", producer="playlist_v1")
    ET.SubElement(body, "track", producer="ai_inserts", hide="audio")
    blend = ET.SubElement(body, "transition", attrib={"in": "0", "out": str(total - 1)})
    for name, value in (("a_track", "0"), ("b_track", "1"), ("mlt_service", "qtblend")):
        ET.SubElement(blend, "property", name=name).text = value
    root.insert(list(root).index(main), body)
    body_track.set("producer", "ai_body")
    ET.indent(root)
    return ET.tostring(root, encoding="unicode")
