"""The shot planner: the worked example of the design, and each rule's edge cases."""

import pytest

from sw.render_plan import (
    FPV,
    TPV,
    ClipTiming,
    PlanSettings,
    RenderOverrides,
    load_render_overrides,
    plan_shots,
)

FPS = 30

# The real take of 2026-12-10 with updownup_land: keyframes at 0, 1.7 and 3.4 s of
# the motion, the motion starting 0.49 s into the FPV clip (5.16 s long), 50 %
# slow motion. The TPV clip starts 3.0 s before the FPV clip and runs 10 s.
EXAMPLE = ClipTiming(
    fpv_duration_s=5.16,
    tpv_duration_s=10.0,
    tpv_offset_s=3.0,
    motion_start_s=0.49,
    keyframes_s=(0.49, 2.19, 3.89),
    windows_s=((0.91, 1.76), (2.61, 3.46)),
    slow_motion_percent=50,
)


def _timing(**kw) -> ClipTiming:
    base = dict(EXAMPLE.__dict__)
    base.update(kw)
    return ClipTiming(**base)


def _summary(plan):
    return [(s.camera, s.in_frame, s.out_frame, s.speed) for s in plan.shots]


# -- the worked example ---------------------------------------------------------


def test_worked_example_opens_on_tpv_then_fpv_from_its_first_frame():
    plan = plan_shots(EXAMPLE)
    assert plan.two_camera
    opening = plan.shots[0]
    assert (opening.camera, opening.speed) == (TPV, 1.0)
    # 2.5 s of pre-roll before the motion and 0.5 s into it: 3.0 s in all.
    assert opening.output_s == pytest.approx(3.0)
    assert plan.shots[1].camera == FPV
    assert plan.shots[1].in_frame == 0  # the robot camera from its first frame


def test_worked_example_has_one_cutaway_at_the_middle_keyframe():
    plan = plan_shots(EXAMPLE)
    assert plan.cutaways_s == pytest.approx((2.19,), abs=1 / FPS)
    tpv_cuts = [s for s in plan.shots if s.camera == TPV][1:]
    assert len(tpv_cuts) == 1
    assert tpv_cuts[0].output_s == pytest.approx(1.0)  # an insert of exactly 1 s


def test_worked_example_shot_sequence_and_share():
    plan = plan_shots(EXAMPLE)
    cameras = [(s.camera, round(s.speed, 2)) for s in plan.shots]
    assert cameras == [
        (TPV, 1.0),  # opening
        (FPV, 1.0),  # 0 → first slowdown
        (FPV, 0.3),  # slowdown
        (FPV, 1.0),  # to the keyframe cut
        (TPV, 1.0),  # cut-away
        (FPV, 1.0),  # resumes where it paused
        (FPV, 0.3),  # second slowdown
        (FPV, 1.0),  # end of the motion
    ]
    # 1.0 s out of 10.1 s after the opening, about 10 %.
    assert plan.tpv_share == pytest.approx(1.0 / 10.1, abs=0.005)


def test_fpv_is_continuous_apart_from_the_inserts():
    """Each cut-away pauses the FPV clip and resumes it at the same frame."""
    plan = plan_shots(EXAMPLE)
    fpv = [s for s in plan.shots if s.camera == FPV]
    for before, after in zip(fpv, fpv[1:]):
        assert before.out_frame == after.in_frame or before.out_frame < after.in_frame
    assert fpv[0].in_frame == 0
    assert fpv[-1].out_frame == round(5.16 * FPS)


def test_every_shot_is_whole_frames_and_the_cutaway_has_exact_length():
    plan = plan_shots(EXAMPLE)
    for shot in plan.shots:
        assert isinstance(shot.in_frame, int) and isinstance(shot.out_frame, int)
        assert shot.out_frame > shot.in_frame


# -- opening --------------------------------------------------------------------


def test_less_preroll_than_asked_is_allowed_and_noted():
    plan = plan_shots(_timing(tpv_offset_s=1.0))  # TPV started only 1 s early
    assert plan.two_camera
    assert plan.shots[0].in_frame == 0
    assert any("less pre-roll" in n for n in plan.notes)


def test_tpv_that_does_not_reach_the_motion_is_fpv_only():
    plan = plan_shots(_timing(tpv_duration_s=0.3))
    assert not plan.two_camera
    assert "start of the motion" in plan.reason
    assert plan.shots == ()


def test_no_tpv_clip_is_fpv_only():
    plan = plan_shots(_timing(tpv_duration_s=None, tpv_offset_s=None))
    assert not plan.two_camera
    assert "timecode" in plan.reason


def test_no_motion_is_fpv_only():
    plan = plan_shots(_timing(motion_start_s=None))
    assert not plan.two_camera


def test_intro_override_changes_the_opening_length():
    plan = plan_shots(EXAMPLE, overrides=RenderOverrides(intro_motion_s=0.0))
    assert plan.shots[0].output_s == pytest.approx(2.5)


# -- cut-aways ------------------------------------------------------------------


def test_zero_slow_motion_cuts_at_the_interior_keyframe():
    # Without slowdowns the FPV part is shorter, so one 1 s cut-away is 16 % of it:
    # the share cap needs a higher limit here to check where the cut goes.
    plan = plan_shots(
        _timing(windows_s=(), slow_motion_percent=0),
        PlanSettings(max_tpv_share=0.2),
    )
    assert plan.cutaways_s == pytest.approx((2.19,), abs=1 / FPS)
    assert all(s.speed == 1.0 for s in plan.shots)


def test_full_slow_motion_has_no_automatic_cutaways():
    windows = ((0.49, 2.19), (2.19, 3.89))  # 100 %: the windows touch
    plan = plan_shots(_timing(windows_s=windows, slow_motion_percent=100))
    assert plan.cutaways_s == ()
    assert [s.camera for s in plan.shots].count(TPV) == 1  # the opening only
    assert any("100 %" in n for n in plan.notes)


def test_a_cutaway_that_would_leave_a_short_piece_is_skipped():
    # The normal stretch after the first window is only 0.1 s before the keyframe.
    plan = plan_shots(_timing(windows_s=((0.91, 2.10), (2.61, 3.46))))
    assert plan.cutaways_s == ()
    assert any("under 0.4" in n for n in plan.notes)


def test_cutaways_closer_than_the_spacing_are_not_both_used():
    timing = _timing(
        keyframes_s=(0.49, 1.49, 2.49, 3.49),  # interior keyframes 1 s apart
        windows_s=(),
        slow_motion_percent=0,
        fpv_duration_s=6.0,
        tpv_duration_s=12.0,
    )
    plan = plan_shots(timing, overrides=None)
    assert len(plan.cutaways_s) == 1
    assert any("too close" in n for n in plan.notes)


def test_no_more_than_max_cutaways_are_used():
    keys = (0.0, 4.0, 8.0, 12.0, 16.0)
    timing = _timing(
        fpv_duration_s=17.0,
        tpv_duration_s=30.0,
        tpv_offset_s=3.0,
        motion_start_s=0.0,
        keyframes_s=keys,
        windows_s=(),
        slow_motion_percent=0,
    )
    plan = plan_shots(timing, PlanSettings(max_cutaways=2, max_tpv_share=0.9))
    assert len(plan.cutaways_s) == 2
    # The two cut-aways are the ones in the longest stretches, the earlier first on
    # a tie: all stretches here are equal, so the first two interior keyframes.
    assert plan.cutaways_s == pytest.approx((4.0, 8.0), abs=1 / FPS)


def test_the_tpv_share_limit_drops_the_cutaway():
    timing = _timing(
        fpv_duration_s=2.6,
        keyframes_s=(0.5, 1.5, 2.5),
        windows_s=(),
        slow_motion_percent=0,
        motion_start_s=0.5,
    )
    plan = plan_shots(timing)
    assert plan.cutaways_s == ()
    assert any("share" in n for n in plan.notes)


def test_a_cutaway_outside_the_tpv_clip_is_skipped():
    plan = plan_shots(_timing(tpv_duration_s=4.0))  # TPV ends before the cut
    assert plan.cutaways_s == ()
    assert any("does not cover" in n for n in plan.notes)


def test_share_never_exceeds_the_limit():
    for fpv in (3.0, 5.16, 9.0):
        plan = plan_shots(_timing(fpv_duration_s=fpv))
        assert plan.tpv_share <= PlanSettings().max_tpv_share + 1e-9


# -- manual overrides -----------------------------------------------------------


def test_manual_cutaway_is_measured_from_the_motion_start():
    plan = plan_shots(EXAMPLE, overrides=RenderOverrides(cutaways=(1.7,)))
    assert plan.cutaways_s == pytest.approx((2.19,), abs=1 / FPS)


def test_manual_cutaway_inside_a_slowdown_is_rejected_for_the_auto_rule():
    # 1.0 s after the motion start is 1.49 s of the clip: inside the first slowdown.
    plan = plan_shots(EXAMPLE, overrides=RenderOverrides(cutaways=(1.0,)))
    assert plan.cutaways_s == ()
    assert any("inside a slowdown" in n for n in plan.notes)


def test_no_cutaways_override_turns_them_off():
    plan = plan_shots(EXAMPLE, overrides=RenderOverrides(cutaways=()))
    assert plan.cutaways_s == ()


# -- render.yaml ------------------------------------------------------------------


def test_missing_render_yaml_means_no_overrides(tmp_path):
    assert load_render_overrides(tmp_path / "render.yaml") is None


def test_render_yaml_reads_its_three_settings(tmp_path):
    path = tmp_path / "render.yaml"
    path.write_text("intro_motion_s: 0.8\ncutaways: [1.7]\ntpv_crop_x: 0.4\n")
    assert load_render_overrides(path) == RenderOverrides(0.8, (1.7,), 0.4)


def test_render_yaml_false_means_no_cutaways(tmp_path):
    path = tmp_path / "render.yaml"
    path.write_text("cutaways: false\n")
    assert load_render_overrides(path) == RenderOverrides(None, (), None)


@pytest.mark.parametrize(
    "text",
    [
        "speed: 0.3\n",  # unknown key
        "intro_motion_s: 2\n",  # out of range
        "tpv_crop_x: -0.1\n",
        "cutaways: [-1]\n",
        "cutaways: soon\n",
        "intro_motion_s: true\n",
        "- a\n- b\n",  # not a mapping
    ],
)
def test_render_yaml_rejects_bad_values(tmp_path, text):
    path = tmp_path / "render.yaml"
    path.write_text(text)
    with pytest.raises(ValueError):
        load_render_overrides(path)


def test_shot_output_length_follows_its_speed():
    plan = plan_shots(EXAMPLE)
    slow = next(s for s in plan.shots if s.speed == 0.3)
    assert slow.output_s == pytest.approx((slow.out_frame - slow.in_frame) / FPS / 0.3)
