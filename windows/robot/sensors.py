"""Sensor interpretation and calibration for the Apitor Robot X.

Robot X's notification payload is only partially documented upstream
(``apitor_ble`` decodes ``low_power`` but passes the rest through as raw
bytes -- see its ``sensor.py``). Rather than guess byte offsets for the S1/S2
obstacle sensors and the color sensor, :class:`SensorHub` starts with them
unknown (``None``) and offers a tiny calibration workflow: capture a
baseline frame, trigger the sensor you're calibrating, and diff the two
frames to find which byte moved.
"""
from __future__ import annotations

import logging
from collections.abc import Callable

from core.types import SensorReading

log = logging.getLogger(__name__)

ReadingCallback = Callable[[SensorReading], None]


class SensorHub:
    """Decodes raw sensor frames using a configurable, calibratable byte map."""

    def __init__(self, byte_map: dict[str, int | None] | None = None) -> None:
        self._byte_map: dict[str, int | None] = dict(
            byte_map or {"s1_index": None, "s2_index": None, "color_index": None}
        )
        self._reading_cbs: list[ReadingCallback] = []
        self.latest = SensorReading()
        self._baseline: bytes | None = None

    def on_reading(self, callback: ReadingCallback) -> None:
        self._reading_cbs.append(callback)

    @property
    def byte_map(self) -> dict[str, int | None]:
        return dict(self._byte_map)

    def feed(self, raw: bytes, low_power: bool) -> SensorReading:
        """Decode one raw notification frame and notify listeners."""
        reading = SensorReading(
            raw=raw,
            low_power=low_power,
            s1=self._decode(raw, self._byte_map.get("s1_index")),
            s2=self._decode(raw, self._byte_map.get("s2_index")),
            color=self._decode(raw, self._byte_map.get("color_index")),
        )
        self.latest = reading
        for callback in list(self._reading_cbs):
            callback(reading)
        return reading

    @staticmethod
    def _decode(raw: bytes, index: int | None) -> int | None:
        if index is None or index < 0 or index >= len(raw):
            return None
        return raw[index]

    # -- calibration ----------------------------------------------------- #
    def capture_baseline(self) -> None:
        """Remember the current raw frame as the "nothing happening" baseline."""
        self._baseline = self.latest.raw

    def suggest_changed_index(self) -> int | None:
        """Guess which byte changed since :meth:`capture_baseline`.

        Call :meth:`capture_baseline`, trigger the sensor you're calibrating
        (cover S1, show a color to the color sensor, etc.), then call this.
        Returns the byte index with the largest change, or ``None`` if there's
        no baseline yet, the frame length changed, or nothing changed.
        """
        baseline = self._baseline
        current = self.latest.raw
        if baseline is None or not current or len(baseline) != len(current):
            return None
        diffs = [abs(c - b) for b, c in zip(baseline, current)]
        best_index = max(range(len(diffs)), key=diffs.__getitem__)
        return best_index if diffs[best_index] > 0 else None

    def set_mapping(
        self,
        *,
        s1_index: int | None = None,
        s2_index: int | None = None,
        color_index: int | None = None,
    ) -> None:
        """Persist a calibrated byte index for one or more sensors."""
        if s1_index is not None:
            self._byte_map["s1_index"] = s1_index
        if s2_index is not None:
            self._byte_map["s2_index"] = s2_index
        if color_index is not None:
            self._byte_map["color_index"] = color_index
