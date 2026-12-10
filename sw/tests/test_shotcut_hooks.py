"""Optional AI preparation must not leak across jobs or lose the base render."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from xml.etree import ElementTree as ET

import pytest

from experiments.tenstorrent.shotcut_reveal import Reveal, add_reveals
from sw import shotcut_pipeline, two_camera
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
