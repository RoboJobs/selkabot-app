"""Explicit robot deployment profiles and simulator-first safety guards."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class DeploymentTarget(Enum):
    SIMULATOR = "simulator"
    REAL = "real"


@dataclass(frozen=True)
class DeploymentProfile:
    target: DeploymentTarget
    endpoint: str
    controller_software: str
    driver_package: str
    driver_branch: str
    robot_model: str


SIMULATOR_PROFILE = DeploymentProfile(
    DeploymentTarget.SIMULATOR,
    "192.168.50.2",
    "V6 simulator / verify per image",
    "fairino_hardware_v3_9_4",
    "feature/fix-incompatible",
    "simulator",
)

REAL_PROFILE = DeploymentProfile(
    DeploymentTarget.REAL,
    "192.168.58.2",
    "3.9.4",
    "fairino_hardware_v3_9_4",
    "feature/fix-incompatible",
    "FR5 V5",
)


def profile_for(target: DeploymentTarget) -> DeploymentProfile:
    """Return a fixed profile; no endpoint fallback is permitted."""

    return SIMULATOR_PROFILE if target is DeploymentTarget.SIMULATOR else REAL_PROFILE


def require_simulator(profile: DeploymentProfile) -> None:
    """Reject a physical endpoint at the mandatory pre-qualification gate."""

    if profile.target is not DeploymentTarget.SIMULATOR:
        raise RuntimeError(
            "simulator gate requires DeploymentTarget.SIMULATOR at "
            f"{SIMULATOR_PROFILE.endpoint}; selected {profile.endpoint}"
        )


def require_explicit_real(
    profile: DeploymentProfile, *, operator_confirmed: bool
) -> None:
    """Require an explicit operator decision before a physical trial."""

    if profile.target is DeploymentTarget.REAL and not operator_confirmed:
        raise RuntimeError("physical execution requires explicit operator confirmation")
