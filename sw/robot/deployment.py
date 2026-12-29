"""Which robot a session talks to. Chosen once at startup, never changed or guessed.

The simulator is the default and comes before any real trial. The two robots have
different arms, so a profile carries its own model, and nothing falls back from one
to the other.
"""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass
from enum import Enum


class DeploymentTarget(Enum):
    SIMULATOR = "sim"
    REHEARSAL = "rehearsal"  # the simulator playing plans made for the real arm
    REAL = "real"


@dataclass(frozen=True)
class DeploymentProfile:
    target: DeploymentTarget
    endpoint: str
    robot_model: str  # file in models/
    expected_robot: str  # must be in the model the controller reports
    ros_domain: int  # so that no client reaches the other robot by accident
    driver_package: str = "fairino_hardware_v3_9_4"
    update_rate: int = 100  # Hz: what was tested; higher rates need qualification
    mock: bool = False  # ros2_control's own mock joints, no controller at all


SIMULATOR_PROFILE = DeploymentProfile(
    DeploymentTarget.SIMULATOR, "192.168.50.2", "fr5_v6_sim", "V6.0", 61
)
REAL_PROFILE = DeploymentProfile(
    DeploymentTarget.REAL, "192.168.58.2", "fr5_v5", "V5.0", 62
)
# Plans are made and checked for the real arm, then played on the simulator.
REHEARSAL_PROFILE = dataclasses.replace(
    SIMULATOR_PROFILE,
    target=DeploymentTarget.REHEARSAL,
    robot_model=REAL_PROFILE.robot_model,
)
_PROFILES = (SIMULATOR_PROFILE, REHEARSAL_PROFILE, REAL_PROFILE)
MOCK_PROFILE = dataclasses.replace(
    SIMULATOR_PROFILE, endpoint="mock", ros_domain=63, mock=True
)


def profile_for(target: DeploymentTarget | str) -> DeploymentProfile:
    target = DeploymentTarget(target)
    return next(profile for profile in _PROFILES if profile.target is target)


def check_allowed(
    profile: DeploymentProfile, *, operator_confirmed: bool, scene_measured: bool
) -> None:
    """Raise unless this profile may be used now. Only the real robot needs both."""
    if profile.target is not DeploymentTarget.REAL:
        return
    if not operator_confirmed:
        raise RuntimeError("the real robot needs explicit operator confirmation")
    if not scene_measured:
        raise RuntimeError(
            "the real robot needs measured surroundings: check the floor, pedestal and "
            "camera mount in robot/models/ and set surroundings_measured in fr5_v5.yaml"
        )
