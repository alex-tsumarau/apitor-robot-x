"""High-level motor control on top of a :class:`robot.bluetooth.RobotLinkBase`.

Translates primitive :class:`~core.types.MotionCommand` objects into real
motor/direction pairs for the configured Apitor product, reusing the exact
same (official-app-derived) per-product wheel profile that ``apitor_ble.easy``
uses -- so "forward" really drives forward once the profile is calibrated for
your build (see ``apitor_ble`` docs: motor numbers/flip options).
"""
from __future__ import annotations

import logging

from apitor_ble import profiles as apitor_profiles
from apitor_ble.protocol import Color

from core.types import Action, MotionCommand
from robot.bluetooth import RobotLinkBase

log = logging.getLogger(__name__)

_COLOR_BY_NAME: dict[str, Color] = {
    "off": Color.OFF,
    "red": Color.RED,
    "orange": Color.ORANGE,
    "yellow": Color.YELLOW,
    "green": Color.GREEN,
    "cyan": Color.CYAN,
    "blue": Color.BLUE,
    "purple": Color.PURPLE,
    "white": Color.WHITE,
}

# Which wheel should turn "forward" for each driving action.
_WHEEL_TABLE: dict[Action, tuple[bool, bool]] = {
    Action.FORWARD: (True, True),
    Action.BACKWARD: (False, False),
    Action.LEFT: (False, True),
    Action.RIGHT: (True, False),
}


class MotorController:
    """Drives a robot link using the official per-product wheel profile."""

    def __init__(
        self,
        link: RobotLinkBase,
        product: str = "x",
        profile_overrides: dict[str, int | bool] | None = None,
    ) -> None:
        self.link = link
        base_profile = apitor_profiles.get_profile(product)
        overrides = profile_overrides or {}
        self.profile = base_profile.with_overrides(
            left_motor=(
                int(overrides["left_motor"])
                if overrides.get("left_motor") is not None
                else None
            ),
            right_motor=(
                int(overrides["right_motor"])
                if overrides.get("right_motor") is not None
                else None
            ),
            flip_left=bool(overrides.get("flip_left", False)),
            flip_right=bool(overrides.get("flip_right", False)),
        )
        log.info(
            "Motor profile: left=M%s %s, right=M%s %s",
            int(self.profile.left_motor),
            self.profile.left_forward.name,
            int(self.profile.right_motor),
            self.profile.right_forward.name,
        )

    async def apply(self, command: MotionCommand) -> None:
        """Send one already safety-checked command to the robot."""
        action = command.action
        if action is Action.STOP:
            await self.link.stop_all_motors()
            return
        if action is Action.WAIT:
            return  # nothing to send; the caller's scheduler handles timing
        if action is Action.COLOR:
            color = _COLOR_BY_NAME.get((command.color or "off").lower(), Color.OFF)
            await self.link.all_leds(color)
            return
        targets = self.motion_targets(action)
        if targets:
            for motor, direction in targets:
                await self.link.run_motor(motor, direction, command.speed)
            return
        raise ValueError(f"Unhandled action: {action!r}")

    def motion_targets(self, action: Action) -> list[tuple[int, object]]:
        """Return motor targets as ``(motor_number, direction)`` for a drive action."""
        if action not in _WHEEL_TABLE:
            return []
        forward_left, forward_right = _WHEEL_TABLE[action]
        left_motor, left_dir, right_motor, right_dir = apitor_profiles.drive_directions(
            self.profile, forward_left, forward_right
        )
        return [
            (int(left_motor), left_dir),
            (int(right_motor), right_dir),
        ]
