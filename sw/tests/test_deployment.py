import pytest

from sw.robot.deployment import (
    REAL_PROFILE,
    SIMULATOR_PROFILE,
    DeploymentTarget,
    profile_for,
    require_explicit_real,
    require_simulator,
)


def test_simulator_profile_is_the_fixed_prequalification_endpoint():
    profile = profile_for(DeploymentTarget.SIMULATOR)
    assert profile is SIMULATOR_PROFILE
    assert profile.endpoint == "192.168.50.2"
    require_simulator(profile)


def test_simulator_gate_rejects_real_robot():
    with pytest.raises(RuntimeError, match="simulator gate"):
        require_simulator(REAL_PROFILE)


def test_real_robot_requires_explicit_operator_confirmation():
    with pytest.raises(RuntimeError, match="explicit operator"):
        require_explicit_real(REAL_PROFILE, operator_confirmed=False)
    require_explicit_real(REAL_PROFILE, operator_confirmed=True)
