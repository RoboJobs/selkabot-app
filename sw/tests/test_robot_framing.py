import math

import numpy as np
import pytest

from sw.robot.framing import (
    CameraView,
    FramingPolicy,
    FramingRule,
    SubjectRegion,
    aim_points,
    contact_sheet,
    evaluate_framing,
    load_camera_setup,
    policy_from_dict,
)
from sw.robot.pose import level_rotation

K = np.array([[1000.0, 0, 960], [0, 1000.0, 540], [0, 0, 1]])


def view(distortion=(0, 0, 0, 0, 0), crop=(0, 0, 1, 1)):
    return CameraView("test", 1920, 1080, K, np.array(distortion, float), crop)


def person(head=(0, -3, 0.2), feet=True, radius=0.0):
    x, y, z = head
    marks = {
        "head_top": ((x, y, z), radius),
        "nose": ((x, y, z - 0.15), radius),
        "shoulders": ((x, y, z - 0.35), radius),
        "hips": ((x, y, z - 0.8), radius),
    }
    if feet:
        marks["feet"] = ((x, y, z - 1.6), radius)
    return SubjectRegion(
        "anna", {k: (np.array(p, float), r) for k, (p, r) in marks.items()}
    )


def look(roll_deg=0.0, tilt=0.0, n=5):
    """A still camera at the origin that looks towards -y."""
    rotation = level_rotation(-90.0, tilt, roll_deg)
    return np.linspace(0, 1, n), np.zeros((n, 3)), np.repeat(rotation[None], n, axis=0)


def check(policy, subjects, camera=None, roll_deg=0.0, tilt=0.0):
    poses = look(roll_deg, tilt)
    return evaluate_framing(
        *poses, camera or view(), math.radians(roll_deg), policy, subjects
    )


def test_a_higher_point_is_higher_in_both_formats():
    for roll in (0.0, 90.0):
        _, positions, rotations = look(roll)
        points = np.array([[0, -3, 0.2], [0, -3, -0.2], [-0.5, -3, 0]])
        uv = view().project((points - positions[0]) @ rotations[0], math.radians(roll))
        assert uv[0, 1] < 0.5 < uv[1, 1]
        # Base -x is on the right of a camera that looks along -y.
        assert uv[2, 0] > 0.5
        assert uv[2, 1] == pytest.approx(0.5)


def test_crop_and_distortion_change_the_picture():
    point = np.array([1.0, 0.5, 3.0])
    plain = view().project(point, 0.0)
    assert plain == pytest.approx([(960 + 1000 / 3) / 1920, (540 + 500 / 3) / 1080])
    cropped = view(crop=(0.1, 0.1, 0.9, 0.9)).project(point, 0.0)
    assert cropped == pytest.approx((plain - 0.1) / 0.8)
    assert view(distortion=(-0.2, 0, 0, 0, 0)).project(point, 0.0)[0] < plain[0]


def test_points_behind_or_far_outside_the_lens_are_not_in_the_picture():
    bent = view(distortion=(-0.3, 0, 0, 0, 0))
    assert np.isnan(bent.project(np.array([0, 0, -1.0]), 0.0)).all()
    assert np.isnan(bent.project(np.array([9.0, 0, 1.0]), 0.0)).all()


def test_full_body_close_up_needs_portrait():
    policy = FramingPolicy((FramingRule("full_body"),))
    subject = (person(head=(0, -1.6, 0.8)),)
    (landscape,) = check(policy, subject)
    (portrait,) = check(policy, subject, roll_deg=90.0)
    assert landscape.status == "fail"
    assert portrait.status == "pass"


def test_uncertainty_uses_up_the_margin():
    policy = FramingPolicy((FramingRule("head"),))
    assert check(policy, (person(head=(0, -3, 1.2)),))[0].status == "pass"
    assert check(policy, (person(head=(0, -3, 1.2), radius=0.3),))[0].status == "fail"


def test_unobserved_feet_never_pass_as_full_body():
    (result,) = check(FramingPolicy((FramingRule("full_body"),)), (person(feet=False),))
    assert result.status == "fail" and "feet" in result.detail


def test_every_member_of_a_group_counts():
    policy = FramingPolicy()
    far_right = person(head=(-2.8, -3, 0.2))
    assert check(policy, (person(),))[0].status == "pass"
    assert check(policy, (person(), far_right))[0].status == "fail"


def test_anchor_and_size():
    centred = FramingRule("head", anchor=(0.5, 0.5), size=(0.02, 0.2))
    results = check(FramingPolicy((centred,)), (person(head=(0, -3, 0.075)),))
    assert [c.status for c in results] == ["pass"] * 3
    results = check(FramingPolicy((centred,)), (person(head=(0.5, -3, 0.075)),))
    assert [c.status for c in results] == ["pass", "fail", "pass"]


def test_a_rule_only_applies_during_its_part_of_the_shot():
    t, positions, rotations = look(n=11)
    rotations = rotations.copy()
    rotations[:5] = level_rotation(0.0, 0.0)  # looks away at first
    late, whole = FramingRule("head", start=0.5), FramingRule("head")
    for rule, status in ((late, "pass"), (whole, "fail")):
        (result,) = evaluate_framing(
            t, positions, rotations, view(), 0.0, FramingPolicy((rule,)), (person(),)
        )
        assert result.status == status


def test_policy_file_and_aim():
    policy = policy_from_dict(
        {"version": 1, "rules": [{"coverage": "full_body", "anchor": [0.5, 0.5]}]}
    )
    assert aim_points((person(),), policy)[0] == pytest.approx([0, -3, -0.6])
    with pytest.raises(ValueError, match="feet"):
        aim_points((person(feet=False),), policy)
    with pytest.raises(ValueError):
        policy_from_dict({"version": 2})
    with pytest.raises(ValueError):
        policy_from_dict({"version": 1, "zoom": 2})


def test_contact_sheet_and_unmeasured_setup():
    _, positions, rotations = look(90.0)
    sheet = contact_sheet(
        positions, rotations, view(), math.pi / 2, FramingPolicy(), (person(),)
    )
    assert sheet.ndim == 3 and sheet.max() > 200
    assert not load_camera_setup().measured
