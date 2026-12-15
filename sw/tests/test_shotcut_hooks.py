"""Optional AI preparation must not leak across jobs or lose the base render."""

import queue
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from xml.etree import ElementTree as ET

import pytest

from experiments.tenstorrent.shotcut_reveal import Reveal, add_reveals
from sw import livestream, shotcut_pipeline, shotcut_watermark, two_camera
from sw.shotcut_hooks import prepare_project, project_transform

BASE = '<mlt><profile width="1920"/><tractor id="tractor0" out="89"/></mlt>'


def test_person_insert_keeps_the_camera_exposure():
    xml, _ = shotcut_pipeline.build_project_xml(
        Path("/source.mp4"),
        shotcut_pipeline.Probe(1920, 1080, 30, 1, 90),
        [],
        None,
        None,
        (0, 90),
        [],
        0.3,
        exposure=0.2,
        flash_enabled=False,
    )
    original = ET.fromstring(xml).find("producer[@id='main']/filter")
    patched = ET.fromstring(
        add_reveals(xml, [(Reveal(30, 30, 9, 34, "main"), Path("/ai.mp4"))])
    )
    copied = patched.find("producer[@id='ai_0']/filter")
    assert copied.attrib["id"] == "exposure_ai_0"
    assert [p.attrib for p in original] == [p.attrib for p in copied]
    assert [p.text for p in original] == [p.text for p in copied]


def changed(path: Path, text: str) -> str:
    tree = ET.fromstring(text)
    ET.SubElement(tree, "property", name="prepared").text = path.stem
    return ET.tostring(tree, encoding="unicode")


def test_no_hook_does_not_read_or_change_a_project(tmp_path):
    prepare_project(tmp_path / "missing.mlt")


def test_hook_commits_valid_xml_and_is_scoped(tmp_path):
    path = tmp_path / "a.mlt"
    path.write_text(BASE)
    with project_transform(changed):
        prepare_project(path)
    assert ET.fromstring(path.read_text()).find("property").text == "a"
    path.write_text(BASE)
    prepare_project(path)
    assert path.read_text() == BASE


@pytest.mark.parametrize(
    "bad",
    [
        lambda p, s: "invalid XML",
        lambda p, s: s.replace('out="89"', 'out="90"'),
        lambda p, s: s.replace('width="1920"', 'width="1080"'),
    ],
)
def test_failed_preparation_retains_original_project(tmp_path, bad):
    path = tmp_path / "a.mlt"
    path.write_text(BASE)
    with project_transform(bad):
        prepare_project(path)
    assert path.read_text() == BASE
    assert not path.with_name("a.mlt.prepared.tmp").exists()


def test_preparation_does_not_leak_into_other_threads(tmp_path):
    path = tmp_path / "a.mlt"
    path.write_text(BASE)
    with project_transform(changed), ThreadPoolExecutor(max_workers=1) as pool:
        pool.submit(prepare_project, path).result()
    assert path.read_text() == BASE


def test_hook_is_suppressed_for_rendering_inside_preparation(tmp_path):
    a, b = tmp_path / "a.mlt", tmp_path / "b.mlt"
    a.write_text(BASE)
    b.write_text(BASE)

    def outer(path, text):
        prepare_project(b)
        return changed(path, text)

    with project_transform(outer):
        prepare_project(a)
    assert b.read_text() == BASE
    assert "prepared" in a.read_text()


def test_both_renderers_prepare_before_starting_melt(tmp_path, monkeypatch):
    assert two_camera._run_melt is shotcut_pipeline._run_melt
    path = tmp_path / "a.mlt"
    path.write_text(BASE)

    class StopAtLaunch(Exception):
        pass

    def launch(*args, **kwargs):
        assert "prepared" in path.read_text()
        raise StopAtLaunch

    monkeypatch.setattr(shotcut_pipeline.subprocess, "Popen", launch)
    with project_transform(changed), pytest.raises(StopAtLaunch):
        two_camera._run_melt(["melt", str(path)], None)


# -- the livestream app's --ai-reveal option ------------------------------------


def _render_through_processor(tmp_path, monkeypatch, transform_for):
    """Run PostProcessor._process with a fake FPV-only render that calls melt."""
    project = tmp_path / "a.mlt"
    project.write_text(BASE)
    launched = []

    def fake_add_watermark(original, output, watermarks, settings, **kwargs):
        # The real renderer writes the project and starts melt through _run_melt.
        shotcut_pipeline._run_melt(["melt", str(project)], None)

    def fake_popen(cmd, **kwargs):
        launched.append(project.read_text())
        raise RuntimeError("stop before running melt")

    monkeypatch.setattr(shotcut_watermark, "add_watermark", fake_add_watermark)
    monkeypatch.setattr(shotcut_pipeline.subprocess, "Popen", fake_popen)
    processor = livestream.PostProcessor(
        upload=False,
        events=queue.Queue(),
        on_done=lambda s: None,
        on_error=lambda c, e: None,
        project_transform_for=transform_for,
    )
    clip = livestream.Clip(
        original=tmp_path / "fpv_original.mp4",
        watermarked=tmp_path / "fpv_watermarked.mp4",
        qr_file=tmp_path / "fpv.png",
        key="fpv_watermarked.mp4",
        watermarks=[],
        fadein_image=None,
        fadeout_image=None,
    )
    try:
        processor._process(clip)
    finally:
        processor.stop()
    return launched, clip


def test_postprocessor_prepares_the_project_of_each_clip(tmp_path, monkeypatch):
    seen = []

    def transform_for(clip):
        seen.append(clip.original.name)
        return changed

    launched, _ = _render_through_processor(tmp_path, monkeypatch, transform_for)
    assert seen == ["fpv_original.mp4"]
    assert "prepared" in launched[0]
    # The preparation is scoped to that clip's render.
    project = tmp_path / "a.mlt"
    project.write_text(BASE)
    prepare_project(project)
    assert project.read_text() == BASE


def test_a_failing_preparation_factory_keeps_the_base_edit(tmp_path, monkeypatch):
    def broken(clip):
        raise ImportError("no tt-metal")

    launched, _ = _render_through_processor(tmp_path, monkeypatch, broken)
    assert launched == [BASE]


def test_without_ai_reveal_the_project_is_untouched(tmp_path, monkeypatch):
    launched, _ = _render_through_processor(tmp_path, monkeypatch, None)
    assert launched == [BASE]


def test_ai_reveal_works_next_to_the_rendered_video(tmp_path):
    pytest.importorskip("cv2")
    from experiments.tenstorrent.live_reveal import RevealPreparation

    clip = livestream.Clip(
        original=tmp_path / "x_original.mp4",
        watermarked=tmp_path / "x_watermarked.mp4",
        qr_file=tmp_path / "x.png",
        key="x_watermarked.mp4",
        watermarks=[],
        fadein_image=None,
        fadeout_image=None,
    )
    prep = livestream.ai_reveal_transform([250, 0, 1080, 1080])(clip)
    assert isinstance(prep, RevealPreparation)
    assert prep.root == tmp_path / "x_watermarked_ai"
    assert prep.crop == [250, 0, 1080, 1080]


@pytest.mark.parametrize(
    ("size", "crop"),
    [
        ((1920, 1080), [250, 0, 1080, 1080]),  # the reviewed landscape crop
        ((1080, 1920), [0, 200, 1080, 1080]),  # the reviewed portrait crop
        ((1280, 720), [167, 0, 720, 720]),
        ((720, 1280), [0, 133, 720, 720]),
        ((1080, 1080), [0, 0, 1080, 1080]),
    ],
)
def test_default_crop_fits_the_frame_shape(size, crop):
    pytest.importorskip("cv2")
    from experiments.tenstorrent.live_reveal import default_crop

    assert default_crop(*size) == crop
    x, y, w, h = crop
    assert w == h and x + w <= size[0] and y + h <= size[1]


def test_ai_reveal_without_a_crop_defers_to_the_frame(tmp_path):
    pytest.importorskip("cv2")
    clip = livestream.Clip(
        original=tmp_path / "x_original.mp4",
        watermarked=tmp_path / "x_watermarked.mp4",
        qr_file=tmp_path / "x.png",
        key="x_watermarked.mp4",
        watermarks=[],
        fadein_image=None,
        fadeout_image=None,
    )
    assert livestream.ai_reveal_transform()(clip).crop is None


def test_ai_reveal_prompt_does_not_describe_one_person():
    pytest.importorskip("cv2")
    from experiments.tenstorrent.live_reveal import PROMPT

    words = set(PROMPT.replace(",", " ").split())
    for specific in ("man", "1man", "woman", "hair", "eyeglasses", "stubble"):
        assert specific not in words
