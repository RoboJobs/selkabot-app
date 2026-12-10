"""The two-camera MLT project: its structure, checked without melt."""

from pathlib import Path
from xml.etree import ElementTree as ET

import pytest

from sw.render_plan import FPV, TPV, Shot
from sw.shotcut_pipeline import Probe
from sw.shotcut_shots import CameraSource, ShotProject, build_shot_project_xml

FPS = 30
PROBE = Probe(width=1920, height=1080, fps_num=30, fps_den=1, total_frames=1)
FPV_SRC = CameraSource(Path("/clips/fpv.mp4"), total_frames=600)
TPV_SRC = CameraSource(Path("/clips/tpv.mp4"), total_frames=600, exposure=-0.5)
SOURCES = {FPV: FPV_SRC, TPV: TPV_SRC}


def _project(**kw) -> ShotProject:
    base = dict(fps=FPS, width=1920, height=1080, output_probe=PROBE)
    base.update(kw)
    return ShotProject(**base)


def _shots() -> list[Shot]:
    """The shape of the worked example, in frames: TPV opening, FPV to a slowdown,
    a TPV cut-away, FPV to the end."""
    return [
        Shot(TPV, 0, 90, 1.0, FPS),  # 3 s opening
        Shot(FPV, 0, 27, 1.0, FPS),  # 0.9 s
        Shot(FPV, 27, 52, 0.3, FPS),  # slowdown: 0.83 s of footage, 2.8 s out
        Shot(FPV, 52, 66, 1.0, FPS),  # 0.47 s, up to the cut
        Shot(TPV, 30, 60, 1.0, FPS),  # 1 s cut-away
        Shot(FPV, 66, 90, 1.0, FPS),  # resumes where it paused
    ]


def _parse(xml: str) -> ET.Element:
    return ET.fromstring(xml)


def _producer(root: ET.Element, pid: str) -> ET.Element:
    for producer in root.iter("producer"):
        if producer.get("id") == pid:
            return producer
    raise KeyError(pid)


def _entries(root: ET.Element) -> list[ET.Element]:
    playlist = next(p for p in root.iter("playlist") if p.get("id") == "playlist_v1")
    return list(playlist.iter("entry"))


def test_the_project_is_well_formed_and_its_playlist_adds_up():
    xml, total = build_shot_project_xml(_shots(), SOURCES, _project())
    root = _parse(xml)
    lengths = [int(e.get("out")) - int(e.get("in")) + 1 for e in _entries(root)]
    assert sum(lengths) == total
    # No fades: the playlist is the shots in output frames: 90 opening, 27 normal,
    # 83 slowed (25 frames at 0.3), 14 normal, 30 cut-away, 24 resumed.
    assert total == 90 + 27 + round(25 / 0.3) + 14 + 30 + 24


def test_each_shot_is_its_own_producer_from_the_right_camera():
    xml, _ = build_shot_project_xml(_shots(), SOURCES, _project())
    root = _parse(xml)
    fpv_path = str(FPV_SRC.path)
    tpv_path = str(TPV_SRC.path)
    for i, shot in enumerate(_shots()):
        producer = _producer(root, f"shot_{i}")
        resources = [
            p.text for p in producer.iter("property") if p.get("name") == "resource"
        ]
        expected = tpv_path if shot.camera == TPV else fpv_path
        assert any(r and expected in r for r in resources), i


def test_normal_shots_play_their_own_frame_range():
    xml, _ = build_shot_project_xml(_shots(), SOURCES, _project())
    producer = _producer(_parse(xml), "shot_1")
    assert producer.get("in") == "0" and producer.get("out") == "26"


def test_the_cutaway_plays_the_tpv_clip_at_its_own_frames():
    xml, _ = build_shot_project_xml(_shots(), SOURCES, _project())
    producer = _producer(_parse(xml), "shot_4")
    assert (producer.get("in"), producer.get("out")) == ("30", "59")


def test_slowdown_without_smoothed_file_uses_timewarp_in_warped_frames():
    xml, _ = build_shot_project_xml(_shots(), SOURCES, _project())
    producer = _producer(_parse(xml), "shot_2")
    services = [
        p.text for p in producer.iter("property") if p.get("name") == "mlt_service"
    ]
    assert services[0] == "timewarp"
    assert producer.get("in") == str(int(27 / 0.3))


def test_slowdown_with_smoothed_file_plays_that_file(tmp_path, monkeypatch):
    smoothed = tmp_path / "slow.mp4"
    smoothed.write_bytes(b"")
    monkeypatch.setattr("sw.shotcut_shots._video_frames", lambda p: 83)
    xml, total = build_shot_project_xml(
        _shots(), SOURCES, _project(smoothed={2: smoothed})
    )
    producer = _producer(_parse(xml), "shot_2")
    assert producer.get("in") == "0" and producer.get("out") == "82"
    assert str(smoothed) in ET.tostring(producer, encoding="unicode")


def test_exposure_is_per_camera(tmp_path):
    xml, _ = build_shot_project_xml(_shots(), SOURCES, _project())
    root = _parse(xml)
    tpv_exposure = _producer(root, "shot_0").find(".//filter[@id='exposure_shot_0']")
    fpv_exposure = _producer(root, "shot_1").find(".//filter[@id='exposure_shot_1']")
    assert tpv_exposure is not None  # the TPV shot has exposure -0.5
    assert fpv_exposure is None  # the FPV source has none


def test_flashes_are_only_on_fpv_shots():
    flash = ((0.5, 3.0),)  # FPV seconds: covers the first FPV shots
    xml, _ = build_shot_project_xml(_shots(), SOURCES, _project(flash_windows_s=flash))
    root = _parse(xml)
    for i, shot in enumerate(_shots()):
        filters = [f.get("id") for f in _producer(root, f"shot_{i}").iter("filter")]
        flashed = any(f.startswith("flash_") for f in filters)
        if shot.camera == TPV:
            assert not flashed, i
    # The first FPV shot (0-0.9 s) is inside the flash window, so it is flashed.
    first_fpv = [f.get("id") for f in _producer(root, "shot_1").iter("filter")]
    assert "flash_shot_1" in first_fpv


def test_a_flash_never_runs_past_its_own_shot():
    # A window from 0.2 to 1.5 s crosses the 0.9 s end of the first FPV shot: only the
    # part inside the shot's own time is used, so no event passes the shot's end.
    from sw.shotcut_shots import _flash_events

    shot = Shot(FPV, 0, 27, 1.0, FPS)  # 0 - 0.9 s
    events = _flash_events(shot, ((0.2, 1.5),), FPS, 27)
    assert events
    assert max(end for _, end, _ in events) <= 27


def test_flash_is_off_when_disabled():
    xml, _ = build_shot_project_xml(
        _shots(),
        SOURCES,
        _project(flash_windows_s=((0.5, 3.0),), flash_enabled=False),
    )
    assert "flash_shot_" not in xml


def test_audio_fades_at_cuts_only_without_a_soundtrack(tmp_path):
    xml, _ = build_shot_project_xml(_shots(), SOURCES, _project())
    assert "afade_in_shot_4" in xml and "afade_out_shot_4" in xml
    music = tmp_path / "music.mp3"
    xml_music, total = build_shot_project_xml(
        _shots(), SOURCES, _project(music=(music, 0, 300))
    )
    assert "afade_in_shot_4" not in xml_music
    assert f'out="{total - 1}"' in xml_music  # the soundtrack covers the output
    assert 'hide="audio"' in xml_music


def test_fades_crossfade_into_the_first_and_last_shots(tmp_path):
    still = tmp_path / "still.png"
    still.write_bytes(b"")
    # The last shot is long enough for the fade-out crossfade.
    shots = _shots()[:-1] + [Shot(FPV, 66, 166, 1.0, FPS)]
    xml, total = build_shot_project_xml(
        shots,
        SOURCES,
        _project(fadein_image=still, fadeout_image=still),
    )
    root = _parse(xml)
    ids = {e.get("id") for e in root.iter() if e.get("id")}
    assert {
        "fadein_still",
        "fadeout_still",
        "lead_transition",
        "trail_transition",
    } <= ids
    body = sum(int(e.get("out")) - int(e.get("in")) + 1 for e in _entries(root))
    assert body == total


def test_a_first_shot_too_short_for_the_fade_is_refused(tmp_path):
    still = tmp_path / "still.png"
    still.write_bytes(b"")
    shots = [Shot(TPV, 0, 5, 1.0, FPS)] + _shots()[1:]
    with pytest.raises(ValueError, match="fade-in"):
        build_shot_project_xml(shots, SOURCES, _project(fadein_image=still))


def test_a_shot_without_its_camera_is_refused():
    with pytest.raises(ValueError, match="no source"):
        build_shot_project_xml(_shots(), {FPV: FPV_SRC}, _project())


def test_no_shots_is_refused():
    with pytest.raises(ValueError):
        build_shot_project_xml([], SOURCES, _project())


def test_portrait_crop_is_taken_from_the_full_source_frame(tmp_path, monkeypatch):
    """normalize_source cuts the vertical slice before scaling, at the requested
    position, so the slice keeps the source's resolution."""
    from sw import shotcut_pipeline as sp

    seen: dict[str, str] = {}

    def fake_run(cmd, duration, progress):
        seen["vf"] = cmd[cmd.index("-vf") + 1]
        Path(cmd[-1]).write_bytes(b"")

    monkeypatch.setattr(sp, "_run_ffmpeg", fake_run)
    monkeypatch.setattr(sp, "probe_video", lambda p: PROBE)
    source = tmp_path / "tpv.mp4"
    source.write_bytes(b"")
    sp.normalize_source(
        source,
        Probe(3840, 2160, 60, 1, 600),
        30,
        1080,
        1920,
        cache_dir=tmp_path,
        crop_x=0.25,
    )
    vf = seen["vf"]
    assert vf.startswith("fps=30,crop=ih*1080/1920:ih:(0.2500)*(iw-ih*1080/1920):0")
    assert "scale=1080:1920" in vf
