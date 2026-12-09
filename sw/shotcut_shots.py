"""The MLT project of a two-camera render: one producer per shot of render_plan.py.

The FPV-only render keeps using shotcut_pipeline.build_project_xml unchanged. This
module builds the same kind of project from a shot list instead:

- every shot is its own producer, so it carries its own exposure, its own camera
  flashes (FPV shots only) and short audio fades at cuts when there is no
  soundtrack;
- a slowdown shot uses its pre-smoothed file when there is one, and MLT's timewarp
  otherwise, as the FPV-only path does;
- the fade-in and fade-out stills crossfade into the first and last shots, as in the
  FPV-only path;
- watermarks, the soundtrack and the output profile are built as in that path.

All times in the project are frames of the output frame rate.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from xml.sax.saxutils import quoteattr

from sw.render_plan import FPV, Shot
from sw.shotcut_pipeline import (
    FADE_STILL_SECONDS,
    FADE_TRANSITION_SECONDS,
    Probe,
    _exposure_filter,
    _fit_filter,
    _prop,
    _video_frames,
    _watermark_box_height,
    _watermark_filters,
    flash_events,
    flash_scale_for_exposure,
)

AUDIO_FADE_SECONDS = 0.02  # short fades at each cut when there is no soundtrack
AUDIO_FADE_FLOOR_DB = -60  # the level an audio fade starts from or ends at
FLASH_SEED = 18473


@dataclass(frozen=True)
class CameraSource:
    """One camera's output-format clip, as normalize_source made it."""

    path: Path
    total_frames: int  # frames in the file, at the output frame rate
    exposure: float = 0.0  # stops, applied to this camera's shots only


@dataclass(frozen=True)
class ShotProject:
    """Everything the project needs besides the shots and their sources."""

    fps: int
    width: int
    height: int
    output_probe: Probe  # the output format, for the watermark sizes
    watermarks: list[tuple[Path, tuple[str, ...]]] = field(default_factory=list)
    fadein_image: Path | None = None
    fadeout_image: Path | None = None
    music: tuple[Path, int, int] | None = None  # (file, first frame, length)
    # Camera flash bursts, in FPV clip seconds. Only FPV shots are flashed.
    flash_windows_s: tuple[tuple[float, float], ...] = ()
    flash_enabled: bool = True
    # Shot index -> the pre-smoothed file for that slowdown shot.
    smoothed: Mapping[int, Path] = field(default_factory=dict)


@dataclass(frozen=True)
class _Shot:
    """One shot, built: its producer's XML and the frames the playlist plays."""

    producer: str
    xml: str
    first: int  # first position in the producer that is played
    last: int  # last position played, inclusive, within the producer

    @property
    def length(self) -> int:
        return self.last - self.first + 1


def _shot_length(shot: Shot, smoothed: Path | None) -> int:
    """Frames a shot plays in the output."""
    if smoothed is not None:
        return _video_frames(smoothed)
    if shot.speed == 1.0:
        return shot.out_frame - shot.in_frame
    return round((shot.out_frame - shot.in_frame) / shot.speed)


def _flash_events(
    shot: Shot, windows_s: Sequence[tuple[float, float]], fps: int, length: int
) -> list[tuple[int, int, float]]:
    """Flash pulses of one FPV shot, in the shot's own frames.

    Each window is cut to the part inside the shot's FPV time, so a flash never runs
    across a cut-away or past the shot's end.
    """
    shot_from = shot.in_frame / fps
    shot_to = shot.out_frame / fps
    local: list[tuple[float, float]] = []
    for start, end in windows_s:
        lo, hi = max(start, shot_from), min(end, shot_to)
        if hi > lo:
            local.append(((lo - shot_from) / shot.speed, (hi - shot_from) / shot.speed))
    if not local:
        return []
    events = flash_events(tuple(local), fps, length, seed=FLASH_SEED)
    return [(a, b, level) for a, b, level in events if b > a]


def _flash_xml(
    filter_id: str, events: list[tuple[int, int, float]], scale: float
) -> str:
    """A camera-flash brightness ramp, the same look as the FPV-only path."""
    if not events:
        return ""
    keyframes = ["0=1"]
    for start, end, level in events:
        peak = 1 + (level - 1) * scale
        keyframes.extend((f"{start}=1", f"{start + 1}={peak:.3f}", f"{end}=1"))
    return (
        f"    <filter id={quoteattr(filter_id)}>\n"
        f"{_prop('mlt_service', 'brightness')}\n"
        f"{_prop('level', ';'.join(keyframes))}\n"
        f"{_prop('alpha', '1')}\n"
        "    </filter>\n"
    )


def _audio_fade_xml(filter_id: str, length: int, fade: int, fade_in: bool) -> str:
    """A volume ramp at the start (fade_in) or at the end of a producer. The volume
    filter's level is in dB; keyframes are in the producer's frames. Keyframes must be
    at least one frame apart: with two on the same frame MLT drops the ramp."""
    fade = max(2, min(fade, (length - 2) // 2))
    if fade_in:
        keys = f"0={AUDIO_FADE_FLOOR_DB};{fade}=0"
    else:
        keys = f"{length - 1 - fade}=0;{length - 1}={AUDIO_FADE_FLOOR_DB}"
    return (
        f"    <filter id={quoteattr(filter_id)}>\n"
        f"{_prop('mlt_service', 'volume')}\n"
        f"{_prop('level', keys)}\n"
        "    </filter>\n"
    )


def _shot(
    index: int,
    shot: Shot,
    source: CameraSource,
    project: ShotProject,
) -> _Shot:
    """Build the producer for one shot."""
    pid = f"shot_{index}"
    smoothed = project.smoothed.get(index)
    length = _shot_length(shot, smoothed)
    filters = _exposure_filter(f"exposure_{pid}", source.exposure)
    if shot.camera == FPV and project.flash_enabled and project.flash_windows_s:
        events = _flash_events(shot, project.flash_windows_s, project.fps, length)
        scale = flash_scale_for_exposure(source.exposure)
        filters += _flash_xml(f"flash_{pid}", events, scale)
    if project.music is None:
        fade = max(1, round(AUDIO_FADE_SECONDS * project.fps))
        filters += _audio_fade_xml(f"afade_in_{pid}", length, fade, fade_in=True)
        filters += _audio_fade_xml(f"afade_out_{pid}", length, fade, fade_in=False)

    if smoothed is not None:
        xml = (
            f'  <producer id="{pid}" in="0" out="{length - 1}">\n'
            f"{_prop('length', length)}\n"
            f"{_prop('resource', smoothed)}\n"
            f"{_prop('mlt_service', 'avformat-novalidate')}\n"
            f"{filters}  </producer>"
        )
        return _Shot(pid, xml, 0, length - 1)

    if shot.speed == 1.0:
        first, last = shot.in_frame, shot.out_frame - 1
        xml = (
            f'  <producer id="{pid}" in="{first}" out="{last}">\n'
            f"{_prop('length', source.total_frames)}\n"
            f"{_prop('resource', source.path)}\n"
            f"{_prop('mlt_service', 'avformat-novalidate')}\n"
            f"{filters}  </producer>"
        )
        return _Shot(pid, xml, 0, last - first)

    # A slowdown without a smoothed file: MLT's timewarp, in the warped timeline.
    warped_in = int(shot.in_frame / shot.speed)
    warped_total = round(source.total_frames / shot.speed) + 1
    xml = (
        f'  <producer id="{pid}" in="{warped_in}" out="{warped_in + length - 1}">\n'
        f"{_prop('length', warped_total)}\n"
        f"{_prop('resource', f'{shot.speed}:{source.path}')}\n"
        f"{_prop('mlt_service', 'timewarp')}\n"
        f"{_prop('warp_resource', source.path)}\n"
        f"{_prop('warp_speed', shot.speed)}\n"
        f"{_prop('warp_pitch', '1')}\n"
        f"{filters}  </producer>"
    )
    return _Shot(pid, xml, 0, length - 1)


def _still(pid: str, image: Path, frames: int) -> str:
    return (
        f'  <producer id="{pid}" in="0" out="{frames - 1}">\n'
        f"{_prop('length', frames)}\n"
        f"{_prop('resource', image)}\n"
        f"{_prop('mlt_service', 'qimage')}\n"
        f"{_fit_filter(f'{pid}_fit', frames - 1)}\n"
        f"  </producer>"
    )


def _crossfade(
    tid: str,
    kind: str,
    out_track: tuple[str, int, int],
    in_track: tuple[str, int, int],
    trans: int,
) -> str:
    """A luma-then-mix crossfade between two tracks, as the FPV-only path builds it."""
    (out_p, out_in, out_last), (in_p, in_in, in_last) = out_track, in_track
    return (
        f'  <tractor id="{tid}" in="0" out="{trans - 1}">\n'
        f'    <track producer="{out_p}" in="{out_in}" out="{out_last}" />\n'
        f'    <track producer="{in_p}" in="{in_in}" out="{in_last}" />\n'
        f'    <transition id="{kind}_luma" out="{trans - 1}">\n'
        f"{_prop('a_track', '0')}\n"
        f"{_prop('b_track', '1')}\n"
        f"{_prop('mlt_service', 'luma')}\n"
        f"    </transition>\n"
        f'    <transition id="{kind}_mix" out="{trans - 1}">\n'
        f"{_prop('a_track', '0')}\n"
        f"{_prop('b_track', '1')}\n"
        f"{_prop('start', '-2')}\n"
        f"{_prop('accepts_blanks', '1')}\n"
        f"{_prop('mlt_service', 'mix')}\n"
        f"    </transition>\n"
        f"  </tractor>"
    )


def build_shot_project_xml(
    shots: Sequence[Shot],
    sources: Mapping[str, CameraSource],
    project: ShotProject,
) -> tuple[str, int]:
    """The MLT project for a shot list; also returns its length in frames.

    Raises:
        ValueError: no shots, a shot whose camera has no source, or a first or last
            shot too short for its fade crossfade.
    """
    if not shots:
        raise ValueError("a shot project needs at least one shot")
    fps = project.fps
    trans = round(FADE_TRANSITION_SECONDS * fps)
    still = round(FADE_STILL_SECONDS * fps)
    solo = still - trans
    has_fadein = project.fadein_image is not None
    has_fadeout = project.fadeout_image is not None

    built: list[_Shot] = []
    for index, shot in enumerate(shots):
        if shot.camera not in sources:
            raise ValueError(f"no source for the {shot.camera} camera")
        built.append(_shot(index, shot, sources[shot.camera], project))
    if has_fadein and built[0].length < trans:
        raise ValueError("the first shot is too short for the fade-in crossfade")
    if has_fadeout and built[-1].length < trans:
        raise ValueError("the last shot is too short for the fade-out crossfade")

    producers = [s.xml for s in built]
    entries: list[str] = []
    cursor = 0

    def add(entry: str, length: int) -> None:
        nonlocal cursor
        entries.append(entry)
        cursor += length

    # Lead: the fade-in still's solo part, then a crossfade into the first shot.
    fade_in_start = fade_in_end = 0
    if has_fadein:
        producers.append(_still("fadein_still", project.fadein_image, still))
        if solo > 0:
            add(f'    <entry producer="fadein_still" in="0" out="{solo - 1}" />', solo)
        fade_in_start = cursor
        producers.append(
            _crossfade(
                "lead_transition",
                "lead",
                ("fadein_still", solo, still - 1),
                (built[0].producer, 0, trans - 1),
                trans,
            )
        )
        add(f'    <entry producer="lead_transition" in="0" out="{trans - 1}" />', trans)
        fade_in_end = cursor - 1

    # The body: each shot in order. The first shot starts after the crossfade, and
    # the last one stops before the fade-out crossfade.
    for index, shot in enumerate(built):
        first, last = shot.first, shot.last
        if index == 0 and has_fadein:
            first = trans
        if index == len(built) - 1 and has_fadeout:
            last = shot.last - trans
        if last >= first:
            add(
                f'    <entry producer="{shot.producer}" in="{first}" out="{last}" />',
                last - first + 1,
            )

    # Trail: a crossfade out of the last shot, then the fade-out still's solo part.
    fade_out_start = cursor
    trail_end = cursor - 1
    if has_fadeout:
        last_shot = built[-1]
        producers.append(_still("fadeout_still", project.fadeout_image, still))
        producers.append(
            _crossfade(
                "trail_transition",
                "trail",
                (last_shot.producer, last_shot.last - trans + 1, last_shot.last),
                ("fadeout_still", 0, trans - 1),
                trans,
            )
        )
        add(
            f'    <entry producer="trail_transition" in="0" out="{trans - 1}" />', trans
        )
        trail_end = cursor - 1
        if solo > 0:
            add(
                f'    <entry producer="fadeout_still" in="{trans}" '
                f'out="{still - 1}" />',
                solo,
            )

    total = cursor
    alpha = f"0={0 if has_fadein else 1};"
    if has_fadein:
        alpha += f"{fade_in_start}=0;{fade_in_end}=1;"
    alpha += f"{fade_out_start}=1;"
    if has_fadeout:
        alpha += f"{trail_end}=0;"
    alpha = alpha.rstrip(";")

    watermark_tracks: list[str] = []
    corner_pairs: list[tuple[int, int]] = []
    for i, (image, corners) in enumerate(project.watermarks):
        box_h = _watermark_box_height(image, project.output_probe)
        for j, corner in enumerate(corners):
            wm = f"wm_{i}_{j}"
            producers.append(
                f'  <producer id="{wm}" in="0" out="{total - 1}">\n'
                f"{_prop('length', total)}\n"
                f"{_prop('resource', image)}\n"
                f"{_prop('mlt_service', 'qimage')}\n"
                + _watermark_filters(
                    f"{wm}_t", f"{wm}_o", total - 1, corner, alpha, box_h
                )
                + "\n"
                "  </producer>"
            )
            watermark_tracks.append(
                f'  <playlist id="pl_{wm}">\n'
                f'    <entry producer="{wm}" in="0" out="{total - 1}" />\n'
                "  </playlist>"
            )
            corner_pairs.append((i, j))

    music_xml = ""
    v1_track = '    <track producer="playlist_v1" />\n'
    music_track = ""
    if project.music is not None:
        music_path, music_in, music_len = project.music
        v1_track = '    <track producer="playlist_v1" hide="audio" />\n'
        music_xml = (
            f'  <producer id="music" in="0" out="{music_len - 1}">\n'
            f"{_prop('length', music_len)}\n"
            f"{_prop('resource', music_path)}\n"
            f"{_prop('mlt_service', 'avformat-novalidate')}\n"
            "  </producer>\n"
            '  <playlist id="pl_music">\n'
            f'    <entry producer="music" in="{music_in}" '
            f'out="{music_in + total - 1}" />\n'
            "  </playlist>\n"
        )
        music_track = '    <track producer="pl_music" />\n'

    tracks = "\n".join(
        f'    <track producer="pl_wm_{i}_{j}" />' for i, j in corner_pairs
    )
    transitions = "\n".join(
        f'    <transition id="composite_{i}_{j}">\n'
        f"{_prop('a_track', '0')}\n"
        f"{_prop('b_track', str(1 + k))}\n"
        f"{_prop('mlt_service', 'qtblend')}\n"
        "    </transition>"
        for k, (i, j) in enumerate(corner_pairs)
    )
    w, h = project.width, project.height
    profile = (
        f'<profile description="{w}x{h}" width="{w}" height="{h}" '
        f'progressive="1" sample_aspect_num="1" sample_aspect_den="1" '
        f'display_aspect_num="{w}" display_aspect_den="{h}" '
        f'frame_rate_num="{fps}" frame_rate_den="1" colorspace="709" />'
    )
    xml = (
        "<?xml version='1.0' encoding='utf-8'?>\n"
        '<mlt LC_NUMERIC="C" producer="tractor0">\n'
        f"  {profile}\n"
        + "\n".join(producers)
        + "\n"
        + '  <playlist id="playlist_v1">\n'
        + "\n".join(entries)
        + "\n  </playlist>\n"
        + music_xml
        + "\n".join(watermark_tracks)
        + "\n"
        + f'  <tractor id="tractor0" in="0" out="{total - 1}">\n'
        + v1_track
        + tracks
        + "\n"
        + music_track
        + transitions
        + "\n  </tractor>\n"
        "</mlt>\n"
    )
    return xml, total
