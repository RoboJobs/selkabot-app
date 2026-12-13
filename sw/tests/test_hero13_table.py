"""Tests for the HERO13 mode table and its use through the model registry."""

import asyncio
from types import SimpleNamespace

import pytest

from sw import camera_probe as probe
from sw.camera import hero13_table as t
from sw.camera.gopro_backend import camera_values, state_mismatches
from sw.camera.models import model_by_name
from sw.camera.modes import VideoMode


def test_catalog_contains_the_default_and_only_16_9_modes():
    catalog = t.build_catalog()
    assert catalog.is_valid(t.DEFAULT_MODE)
    assert {m.ratio for m in catalog.modes} == {"16:9"}
    assert {m.resolution for m in catalog.modes} == {"5.3K", "4K", "2.7K", "1080"}


def test_every_mode_maps_to_distinct_camera_values():
    modes = t.build_catalog().modes
    assert all(None not in camera_values(m, t) for m in modes)
    assert len({camera_values(m, t) for m in modes}) == len(modes)


def test_enum_maps_have_no_duplicate_camera_values():
    for enum_map in (t.RESOLUTION_ENUM, t.FPS_ENUM, t.LENS_ENUM):
        assert len(set(enum_map.values())) == len(enum_map)


def test_5_3k_offers_30_and_60_fps_only():
    catalog = t.build_catalog()
    fps = {m.fps for m in catalog.modes if m.resolution == "5.3K"}
    assert fps == {30, 60}


def test_zoom_follows_the_rows():
    wide = VideoMode("16:9", "1080", 30, "Wide", 0)
    assert t.zoom_supported(wide)
    assert t.zoom_max(wide) == t.ZOOM_MAX_PERCENT
    # SuperView has no digital zoom.
    superview = VideoMode("16:9", "1080", 30, "SuperView", 0)
    assert not t.zoom_supported(superview)
    assert t.zoom_max(superview) == 0


def test_default_is_1080p_30_wide():
    assert t.DEFAULT_MODE == VideoMode("16:9", "1080", 30, "Wide", 0)


def test_superview_is_offered_at_1080p_30_only():
    catalog = t.build_catalog()
    superview = {(m.resolution, m.fps) for m in catalog.modes if m.lens == "SuperView"}
    assert superview == {("1080", 30)}


def test_registry_serves_the_hero13_table():
    model = model_by_name("hero13")
    assert model.table is t and model.display_name == "HERO13 Black"
    assert model.matches_reported("HERO13 Black")
    assert model.build_catalog().default == t.DEFAULT_MODE


def test_state_check_uses_the_hero13_enums():
    from open_gopro.models.constants import SettingId

    mode = t.DEFAULT_MODE
    state = {
        SettingId.VIDEO_RESOLUTION: t.RESOLUTION_ENUM[("16:9", "1080")],
        SettingId.FRAMES_PER_SECOND: t.FPS_ENUM[30],
        SettingId.VIDEO_LENS: t.LENS_ENUM["Wide"],
    }
    assert state_mismatches(mode, state, t) == ()


@pytest.mark.parametrize("ok", [True, False])
def test_probe_applies_hero13_cases_with_hero13_enums(ok):
    sent = []

    class Setting:
        def __init__(self, name):
            self.name = name

        async def set(self, value):
            sent.append((self.name, value))
            return SimpleNamespace(ok=ok, status="x")

    from open_gopro.models.constants import SettingId

    case = probe.probe_cases(t.ROWS)[0]
    gopro = SimpleNamespace(
        http_setting=SimpleNamespace(
            video_resolution=Setting("resolution"),
            frames_per_second=Setting("fps"),
            video_lens=Setting("lens"),
        ),
        http_command=SimpleNamespace(
            get_camera_state=lambda: _state(
                {
                    SettingId.VIDEO_RESOLUTION: t.RESOLUTION_ENUM[
                        (case.ratio, case.resolution)
                    ],
                    SettingId.FRAMES_PER_SECOND: t.FPS_ENUM[case.fps],
                    SettingId.VIDEO_LENS: t.LENS_ENUM[case.lens],
                }
            )
        ),
    )
    result = asyncio.run(probe._apply_case(gopro, case, t))
    assert result.accepted is ok
    assert sent[0] == ("resolution", t.RESOLUTION_ENUM[(case.ratio, case.resolution)])


async def _state(data):
    return SimpleNamespace(data=data)


def test_hero13_zooms_in_every_row():
    from sw.camera.modes import VideoMode

    assert t.zoom_supported(VideoMode("16:9", "1080", 60, "Wide", 0))
    assert t.zoom_supported(VideoMode("16:9", "2.7K", 240, "Linear", 0))
    assert t.zoom_supported(VideoMode("16:9", "4K", 30, "Linear", 0))
