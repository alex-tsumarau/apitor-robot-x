"""Reactive obstacle-avoidance behavior.

Treats the two obstacle-facing sensors (``S1`` left, ``S2`` right) as simple
"clear beyond threshold" distance proxies. Byte semantics for Robot X are
unverified upstream (see robot/sensors.py); until calibrated, ``s1``/``s2``
are ``None`` and this behavior just drives forward slowly rather than
guessing when something is actually blocked.
"""
from __future__ import annotations

from core.types import Action, MotionCommand, SensorReading

# Lower sensor reading = closer obstacle (ultrasonic/IR-style convention).
# This threshold is a placeholder until calibrated against real hardware.
OBSTACLE_THRESHOLD = 2


class ObstacleAvoidance:
    name = "autonomous"

    def __init__(self, speed: int = 6, turn_seconds: float = 0.6) -> None:
        self.speed = speed
        self.turn_seconds = turn_seconds

    def decide(self, reading: SensorReading) -> MotionCommand:
        """Pick the next move given the latest sensor reading."""
        s1, s2 = reading.s1, reading.s2
        if s1 is None and s2 is None:
            # Sensors not calibrated yet: creep forward rather than guess.
            return MotionCommand(action=Action.FORWARD, source=self.name, speed=self.speed)

        left_blocked = self._is_blocked(s1)
        right_blocked = self._is_blocked(s2)

        if left_blocked and right_blocked:
            return MotionCommand(
                action=Action.BACKWARD, source=self.name, speed=self.speed, seconds=self.turn_seconds
            )
        if left_blocked:
            return MotionCommand(
                action=Action.RIGHT, source=self.name, speed=self.speed, seconds=self.turn_seconds
            )
        if right_blocked:
            return MotionCommand(
                action=Action.LEFT, source=self.name, speed=self.speed, seconds=self.turn_seconds
            )
        return MotionCommand(action=Action.FORWARD, source=self.name, speed=self.speed)

    @staticmethod
    def _is_blocked(value: int | None) -> bool:
        if value is None:
            return False
        if value in {0, 1}:
            return value == 0
        return value < OBSTACLE_THRESHOLD
