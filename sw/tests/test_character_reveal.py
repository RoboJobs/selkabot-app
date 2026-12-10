"""Timeline correctness for the opt-in P100a/Shotcut experiment."""

from pathlib import Path
from xml.etree import ElementTree as ET

import pytest

from experiments.tenstorrent.shotcut_reveal import Reveal, add_reveals, plan_reveals
from sw.render_plan import Shot
from sw.shotcut_pipeline import Probe, build_project_xml
from sw.shotcut_shots import CameraSource, ShotProject, build_shot_project_xml


def single(*, fade=False, clip=(0, 120), windows=((10, 20), (80, 90)), smoothed=None):
    return build_project_xml(
        Path("/source.mp4"),
        Probe(1920, 1080, 30, 1, 120),
        [],
        Path("/intro.png") if fade else None,
        None,
        clip,
        [(a, b, smoothed) for a, b in windows],
        0.3,
        flash_enabled=False,
    )[0]


def test_single_maps_source_midpoint_after_retiming():
    xml = single()
    reveals = plan_reveals(xml, {"main"}, [(10, 20), (80, 90)], 120)
    assert reveals[0] == Reveal(41, 64, 18, 50, "main")
    assert reveals[1].anchor == 105


def test_trim_and_opening_crossfade_use_actual_playlist_offsets():
    xml = single(fade=True, clip=(5, 115), windows=((40, 50), (100, 110)))
    reveal = plan_reveals(xml, {"main"}, [(40, 50), (100, 110)], 120)[0]
    assert reveal.source_start == 66
    # 30 extra intro frames, minus 5 trimmed source frames, +23 slowdown frames.
    assert reveal.output_start == 66 + 30 - 5 + 23


def test_smoothed_file_actual_length_controls_output_offset(monkeypatch):
    monkeypatch.setattr("sw.shotcut_pipeline._video_frames", lambda _: 37)
    xml = single(smoothed=Path("/smooth.mp4"))
    reveal = plan_reveals(xml, {"main"}, [(10, 20), (80, 90)], 120)[0]
    assert reveal.output_start == reveal.source_start + 27


def test_dual_cut_is_excluded_and_reveal_moves_into_visible_fpv():
    shots = [
        Shot("tpv", 0, 30, 1, 30),
        Shot("fpv", 0, 20, 0.3, 30),
        Shot("fpv", 20, 50, 1, 30),
        Shot("tpv", 60, 90, 1, 30),
        Shot("fpv", 50, 80, 1, 30),
        Shot("fpv", 80, 90, 0.3, 30),
    ]
    xml, _ = build_shot_project_xml(
        shots,
        {role: CameraSource(Path(f"/{role}.mp4"), 120) for role in ("fpv", "tpv")},
        ShotProject(30, 1920, 1080, Probe(1920, 1080, 30, 1, 120), flash_enabled=False),
    )
    reveals = plan_reveals(xml, {"shot_2", "shot_4"}, [(0, 20), (80, 90)], 90)
    assert len(reveals) == 1
    r = reveals[0]
    assert r.source_start == 29 and r.anchor == 38
    assert r.output_start == 30 + 67 + 9
    assert r.source_start + r.frames <= 47


def test_short_gaps_and_no_slowdowns_produce_no_insert():
    xml = single(windows=((10, 40), (50, 120)))
    assert plan_reveals(xml, {"main"}, [(10, 40), (50, 120)], 120) == []
    assert plan_reveals(single(), {"main"}, [], 120) == []


@pytest.mark.parametrize("gap,expected", [(15, 9), (17, 11), (14, None)])
def test_reveal_adapts_to_real_motion_gap_sizes(gap, expected):
    windows = [(10, 40), (40 + gap, 120)]
    reveals = plan_reveals(single(windows=windows), {"main"}, windows, 120)
    if expected is None:
        assert not reveals
    else:
        assert reveals[0].frames == expected
        assert reveals[0].source_start >= 43
        assert reveals[0].source_start + expected <= 40 + gap - 3


def test_invalid_windows_and_timewarp_are_rejected():
    with pytest.raises(ValueError, match="overlapping"):
        plan_reveals(single(), {"main"}, [(10, 30), (20, 40)], 120)
    with pytest.raises(ValueError, match="normal-speed"):
        plan_reveals(single(), {"timewarp"}, [(10, 20)], 120)


def test_overlay_preserves_duration_original_audio_and_playlist():
    xml = single()
    original = ET.fromstring(xml)
    r = plan_reveals(xml, {"main"}, [(10, 20), (80, 90)], 120)[0]
    patched = ET.fromstring(add_reveals(xml, [(r, Path("/armor.mp4"))]))
    assert (
        original.find("tractor[@id='tractor0']").attrib
        == patched.find("tractor[@id='tractor0']").attrib
    )
    assert (
        ET.tostring(original.find("playlist[@id='playlist_v1']")).strip()
        == ET.tostring(patched.find("playlist[@id='playlist_v1']")).strip()
    )
    tracks = patched.findall("tractor[@id='ai_body']/track")
    assert tracks[0].attrib == {"producer": "playlist_v1"}
    assert tracks[1].attrib == {"producer": "ai_inserts", "hide": "audio"}
    assert patched.find("playlist[@id='ai_inserts']/blank").attrib["length"] == str(
        r.output_start
    )


def test_overlay_rejects_overlaps_and_duplicate_application():
    xml = single()
    r = Reveal(41, 64, 18, 50, "main")
    with pytest.raises(ValueError, match="overlapping"):
        add_reveals(xml, [(r, Path("/a.mp4")), (r, Path("/b.mp4"))])
    once = add_reveals(xml, [(r, Path("/a.mp4"))])
    with pytest.raises(ValueError, match="already patched"):
        add_reveals(once, [(r, Path("/a.mp4"))])
