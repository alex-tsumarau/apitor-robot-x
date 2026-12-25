"""Color-reaction behavior: react to a colored object by lighting matching LEDs.

Like line following, this relies on the (unverified, calibratable) color
sensor byte offset in ``robot.sensors.SensorHub``. Until calibrated,
``reading.color`` is ``None`` and this behavior does nothing.
"""
from __future__ import annotations

from core.types import Action, MotionCommand, SensorReading

# Maps a raw color-sensor code to an apitor_ble LED color name. Placeholder
# ordering (matches core.types / apitor_ble.protocol.Color definition order)
# -- recalibrate indices against real hardware via SensorHub if they differ.
_COLOR_CODE_NAMES = ["off", "red", "orange", "yellow", "green", "cyan", "blue", "purple", "white"]


class ColorReaction:
    name = "color_reaction"

    def decide(self, reading: SensorReading) -> MotionCommand | None:
        if reading.color is None:
            return None
        index = reading.color
        if 0 <= index < len(_COLOR_CODE_NAMES):
            color_name = _COLOR_CODE_NAMES[index]
        else:
            color_name = "off"
        return MotionCommand(action=Action.COLOR, source=self.name, color=color_name)
