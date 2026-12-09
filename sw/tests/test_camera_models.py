"""Tests for the camera model registry."""

import pytest

from sw.camera import hero10_table
from sw.camera.models import DEFAULT_FPV_MODEL, MODELS, model_by_name


def test_hero10_is_registered_with_its_table():
    model = model_by_name("hero10")
    assert model.table is hero10_table
    assert model.build_catalog().default == hero10_table.DEFAULT_MODE
    assert model.pause_preview_while_recording  # known firmware bug


def test_default_fpv_model_is_registered():
    assert DEFAULT_FPV_MODEL in MODELS


def test_unknown_model_names_the_known_ones():
    with pytest.raises(ValueError, match="hero10"):
        model_by_name("hero7")


def test_reported_name_matching_ignores_case_and_spaces():
    model = model_by_name("hero10")
    assert model.matches_reported(" hero10 black ")
    assert not model.matches_reported("HERO13 Black")


def test_beep_levels_fall_back_to_what_the_model_offers():
    hero10, hero13 = model_by_name("hero10").beeps, model_by_name("hero13").beeps
    assert hero10.option_for("off") == ("off", 0)
    assert hero10.option_for("high") == ("high", 100)
    # The HERO13 refuses 0: "off" becomes its quietest level.
    assert hero13.option_for("off") == ("low", 70)
    assert hero13.option_for("medium") == ("medium", 85)
    assert hero13.option_for("high") == ("high", 100)
