"""Line-following behavior.

Robot X has no dedicated, documented line sensor in the upstream protocol, so
this treats the color-sensor reading as a best-effort proxy for "on the
line" vs "off the line": a sufficiently dark reading is assumed to be the
black line. ``LINE_VALUE`` is a placeholder guess, clearly flagged here --
calibrate it against your own hardware via ``robot.sensors.SensorHub``
before trusting this behavior.
"""
from __future__ import annotations

from core.types import Action, MotionCommand, SensorReading

# Placeholder guess for "reading indicates the black line is under the
# sensor". NOT verified against real hardware -- calibrate before relying on it.
LINE_VALUE = 0
LINE_TOLERANCE = 1


class LineFollowing:
    name = "line_following"

    def __init__(self, speed: int = 5, turn_seconds: float = 0.3) -> None:
        self.speed = speed
        self.turn_seconds = turn_seconds

    def decide(self, reading: SensorReading) -> MotionCommand:
        if reading.color is None:
            # No calibrated line proxy yet: hold still rather than guess.
            return MotionCommand(action=Action.STOP, source=self.name)

        on_line = abs(reading.color - LINE_VALUE) <= LINE_TOLERANCE
        if on_line:
            return MotionCommand(action=Action.FORWARD, source=self.name, speed=self.speed)

        # Off the line: nudge right to search for it again. A real
        # implementation would alternate direction / use S1+S2 as well.
        return MotionCommand(
            action=Action.RIGHT, source=self.name, speed=self.speed, seconds=self.turn_seconds
        )
