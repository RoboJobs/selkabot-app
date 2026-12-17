"""fpv_camera / tpv_camera config blocks: defaults, overrides, and every invalid
TPV setup falling back to FPV-only instead of stopping the app."""

import pytest

from sw.camera.rig_config import Overrides, load_rig_config
from sw.camera.take import TPV
from sw.camera.tpv_worker import Deadlines

TPV_BLOCK = {"model": "hero13", "serial": "123"}


def test_no_blocks_is_todays_single_hero10():
    rig = load_rig_config({})
    assert rig.fpv_model.name == "hero10"
    assert (rig.fpv_serial, rig.fpv_port, rig.tpv) == (None, 8554, None)
    assert rig.preroll_keep_s == 2.5


def test_full_tpv_block():
    rig = load_rig_config(
        {
            "fpv_camera": {"model": "hero10", "serial": "C3461324698034", "port": 8554},
            "tpv_camera": {
                "enabled": True,
                "model": "hero13",
                "serial": 456,
                "port": 8600,
                "label": "Tripod",
                "preview": False,
                "pause_preview_while_recording": False,
                "video_mode": {
                    "ratio": "16:9",
                    "resolution": "1080",
                    "fps": 30,
                    "lens": "Linear",
                    "zoom": 0,
                },  # fmt: skip
                "preroll_keep_s": 3,
                "preroll_max_s": 60,
                "deadlines_s": {"start": 2, "stop": 4},
            },
        }
    )
    assert rig.fpv_serial == "C3461324698034"
    tpv = rig.tpv
    assert tpv is not None
    spec = tpv.spec
    assert (spec.role, spec.model.name, spec.serial, spec.port, spec.label) == (
        TPV, "hero13", "456", 8600, "Tripod",
    )  # fmt: skip
    assert spec.preview is False and spec.pauses_preview is False
    assert (tpv.video_mode.resolution, tpv.video_mode.fps) == ("1080", 30)
    assert tpv.preroll_max_s == 60
    assert tpv.deadlines == Deadlines(connect=40, start=2, stop=4, preview=5)
    assert rig.preroll_keep_s == 3


def test_tpv_defaults():
    tpv = load_rig_config({"tpv_camera": TPV_BLOCK}).tpv
    assert tpv is not None
    assert (tpv.spec.port, tpv.spec.label, tpv.spec.preview) == (
        8556, "TPV camera", True,
    )  # fmt: skip
    assert tpv.spec.pauses_preview is True  # the model's default
    assert tpv.video_mode == tpv.spec.model.build_catalog().default
    assert tpv.deadlines == Deadlines()


@pytest.mark.parametrize(
    "block",
    [
        {**TPV_BLOCK, "enabled": False},
        {**TPV_BLOCK, "enabled": "yes"},
        {"model": "hero13"},  # no serial
        {**TPV_BLOCK, "serial": "12"},  # too short
        {**TPV_BLOCK, "model": "hero99"},
        {**TPV_BLOCK, "port": 8554},  # the FPV preview port
        "not a block",
    ],
)
def test_invalid_or_disabled_tpv_means_fpv_only(block):
    rig = load_rig_config({"tpv_camera": block})
    assert rig.tpv is None
    assert rig.fpv_model.name == "hero10"


def test_tpv_serial_that_addresses_the_fpv_camera_is_refused():
    rig = load_rig_config(
        {"fpv_camera": {"serial": "C3461324698123"}, "tpv_camera": TPV_BLOCK}
    )
    assert rig.tpv is None


def test_invalid_tpv_video_mode_falls_back_to_the_table_default():
    tpv = load_rig_config(
        {"tpv_camera": {**TPV_BLOCK, "video_mode": {"resolution": "8K"}}}
    ).tpv
    assert tpv is not None
    assert tpv.video_mode == tpv.spec.model.build_catalog().default


def test_numbers_are_clamped_and_bad_values_use_defaults():
    rig = load_rig_config(
        {
            "fpv_camera": {"port": "x", "model": "nope"},
            "tpv_camera": {
                **TPV_BLOCK,
                "preroll_keep_s": 99,
                "preroll_max_s": "soon",
                "deadlines_s": {"start": 0, "stop": True},
                "preview": "maybe",
            },
        }
    )
    assert (rig.fpv_port, rig.fpv_model.name) == (8554, "hero10")
    assert rig.preroll_keep_s == 10
    assert rig.tpv is not None
    assert rig.tpv.preroll_max_s == 120
    assert (rig.tpv.deadlines.start, rig.tpv.deadlines.stop) == (0.5, 8)
    assert rig.tpv.spec.preview is True


def test_command_line_overrides():
    rig = load_rig_config(
        {"tpv_camera": TPV_BLOCK},
        Overrides(
            fpv_serial="789",
            fpv_model="hero13",
            fpv_port=9000,
            tpv_serial="456",
            tpv_model="hero10",
            preroll_keep_s=-1,
        ),
    )
    assert (rig.fpv_serial, rig.fpv_model.name, rig.fpv_port) == ("789", "hero13", 9000)
    assert rig.tpv is not None
    assert (rig.tpv.spec.serial, rig.tpv.spec.model.name) == ("456", "hero10")
    assert rig.preroll_keep_s == 0


def test_tpv_serial_on_the_command_line_enables_the_tpv_camera():
    rig = load_rig_config(
        {"tpv_camera": {"enabled": False}}, Overrides(tpv_serial="456")
    )
    assert rig.tpv is not None and rig.tpv.spec.serial == "456"
    assert load_rig_config({}, Overrides(tpv_serial="456")).tpv is not None


def test_no_tpv_wins_but_keeps_the_preroll_parameter():
    rig = load_rig_config(
        {"tpv_camera": {**TPV_BLOCK, "preroll_keep_s": 2}}, Overrides(no_tpv=True)
    )
    assert rig.tpv is None
    assert rig.preroll_keep_s == 2


def test_roles_can_swap_models():
    rig = load_rig_config(
        {
            "fpv_camera": {"model": "hero13", "serial": "456"},
            "tpv_camera": {"model": "hero10", "serial": "123"},
        }
    )
    assert rig.fpv_model.name == "hero13"
    assert rig.tpv is not None and rig.tpv.spec.model.name == "hero10"


def test_hero10_as_tpv_gets_its_fixed_port_and_fpv_moves():
    # The HERO10 streams its preview to 8554 whatever port it is asked for.
    rig = load_rig_config(
        {
            "fpv_camera": {"model": "hero13", "serial": "456"},
            "tpv_camera": {"model": "hero10", "serial": "123"},
        }
    )
    assert rig.tpv is not None
    assert (rig.tpv.spec.port, rig.fpv_port) == (8554, 8556)


def test_hero10_as_fpv_always_uses_8554():
    rig = load_rig_config({"fpv_camera": {"port": 9000}, "tpv_camera": TPV_BLOCK})
    assert rig.fpv_port == 8554
    assert rig.tpv is not None and rig.tpv.spec.port == 8556


def test_two_hero10s_cannot_share_the_preview_port():
    rig = load_rig_config(
        {"tpv_camera": {"model": "hero10", "serial": "123"}},
        Overrides(fpv_serial="456"),
    )
    assert rig.tpv is None
    assert rig.fpv_port == 8554


def test_only_the_fpv_camera_beeps_by_default():
    rig = load_rig_config({"tpv_camera": TPV_BLOCK})
    assert rig.fpv_beeps == "high"
    assert rig.tpv.spec.beeps == "off"


def test_beeps_can_be_set_per_role_or_left_to_the_camera():
    rig = load_rig_config(
        {
            "fpv_camera": {"beeps": "medium"},
            "tpv_camera": {**TPV_BLOCK, "beeps": None},
        }
    )
    assert rig.fpv_beeps == "medium"
    assert rig.tpv.spec.beeps is None


def test_an_invalid_beep_level_falls_back_to_the_role_default(caplog):
    rig = load_rig_config(
        {"fpv_camera": {"beeps": "loud"}, "tpv_camera": {**TPV_BLOCK, "beeps": 3}}
    )
    assert (rig.fpv_beeps, rig.tpv.spec.beeps) == ("high", "off")
    assert "Ignoring invalid fpv_camera.beeps 'loud'" in caplog.text


def test_both_cameras_use_60hz_anti_flicker_by_default():
    rig = load_rig_config({"tpv_camera": TPV_BLOCK})
    assert rig.fpv_anti_flicker == "60Hz"
    assert rig.tpv.spec.anti_flicker == "60Hz"


def test_anti_flicker_can_be_set_per_role_or_left_to_the_camera(caplog):
    rig = load_rig_config(
        {
            "fpv_camera": {"anti_flicker": "50Hz"},
            "tpv_camera": {**TPV_BLOCK, "anti_flicker": None},
        }
    )
    assert (rig.fpv_anti_flicker, rig.tpv.spec.anti_flicker) == ("50Hz", None)
    rig = load_rig_config({"fpv_camera": {"anti_flicker": 60}})
    assert rig.fpv_anti_flicker == "60Hz"
    assert "Ignoring invalid fpv_camera.anti_flicker 60" in caplog.text
