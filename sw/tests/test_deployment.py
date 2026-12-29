import pytest

from sw.robot.deployment import (
    REAL_PROFILE,
    DeploymentTarget,
    check_allowed,
    profile_for,
)


def test_each_target_has_its_own_robot_and_ros_domain():
    sim, rehearsal, real = (profile_for(t) for t in ("sim", "rehearsal", "real"))
    assert sim.endpoint == rehearsal.endpoint == "192.168.50.2"
    assert sim.expected_robot == rehearsal.expected_robot == "V6.0"
    assert real.endpoint == "192.168.58.2" and real.expected_robot == "V5.0"
    assert sim.ros_domain != real.ros_domain
    # A rehearsal checks exactly what the real arm would do.
    assert rehearsal.robot_model == real.robot_model != sim.robot_model


def test_real_robot_needs_the_operator_and_a_measured_scene():
    with pytest.raises(RuntimeError, match="operator"):
        check_allowed(REAL_PROFILE, operator_confirmed=False, scene_measured=True)
    with pytest.raises(RuntimeError, match="measured surroundings"):
        check_allowed(REAL_PROFILE, operator_confirmed=True, scene_measured=False)
    check_allowed(REAL_PROFILE, operator_confirmed=True, scene_measured=True)
    for target in (DeploymentTarget.SIMULATOR, DeploymentTarget.REHEARSAL):
        check_allowed(
            profile_for(target), operator_confirmed=False, scene_measured=False
        )
