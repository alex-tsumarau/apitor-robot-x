"""Core data types shared by every layer of Robot X Studio.

Keeping these in one small, dependency-free module means the voice, robot,
safety, and behavior packages can all agree on the same vocabulary without
importing each other.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from enum import Enum


class Action(str, Enum):
    """A primitive thing the robot can be told to do.

    This is the *only* vocabulary that ever reaches the robot: voice commands,
    manual buttons, autonomous behaviors, and AI-generated plans all produce
    these same values (see safety/watchdog.py), never raw protocol bytes.
    """

    FORWARD = "forward"
    BACKWARD = "backward"
    LEFT = "left"
    RIGHT = "right"
    STOP = "stop"
    DRIVE_STOP = "drive_stop"
    SUPPORTING_FORWARD = "supporting_forward"
    SUPPORTING_BACKWARD = "supporting_backward"
    SUPPORTING_STOP = "supporting_stop"
    WAIT = "wait"
    COLOR = "color"


SUPPORTING_MOVES = frozenset({Action.SUPPORTING_FORWARD, Action.SUPPORTING_BACKWARD})
SUPPORTING_ACTIONS = SUPPORTING_MOVES | {Action.SUPPORTING_STOP}


class OperatingMode(str, Enum):
    VOICE = "voice"
    AUTONOMOUS = "autonomous"
    LINE_FOLLOWING = "line_following"
    COLOR_REACTION = "color_reaction"
    AI_PROGRAMMING = "ai_programming"
    MANUAL = "manual"


# Which modes need internet access (only the AI planner calls out to OpenAI).
MODE_REQUIRES_INTERNET: dict[OperatingMode, bool] = {
    OperatingMode.VOICE: False,
    OperatingMode.AUTONOMOUS: False,
    OperatingMode.LINE_FOLLOWING: False,
    OperatingMode.COLOR_REACTION: False,
    OperatingMode.AI_PROGRAMMING: True,
    OperatingMode.MANUAL: False,
}


class ConnectionState(str, Enum):
    DISCONNECTED = "disconnected"
    SCANNING = "scanning"
    CONNECTING = "connecting"
    CONNECTED = "connected"
    ERROR = "error"


@dataclass(frozen=True)
class MotionCommand:
    """A single, fully-specified motion request.

    Every layer of the app (voice, manual UI, behaviors, AI planner) builds
    one of these and submits it to the :class:`safety.watchdog.SafetyWatchdog`;
    nothing talks to :mod:`robot.motors` or the BLE link directly.
    """

    action: Action
    source: str  # "voice" | "manual" | "autonomous" | "line_following" | "ai" | ...
    speed: int = 6
    seconds: float | None = None  # None = "use the watchdog's default move duration"
    color: str | None = None
    created_at: float = field(default_factory=time.monotonic)


@dataclass
class SensorReading:
    """Latest, best-effort decoded sensor state.

    ``s1``/``s2``/``color`` are ``None`` until the byte offsets for this
    particular robot unit have been calibrated (see robot/sensors.py) -- Robot
    X's sensor payload is not documented upstream, so we never guess.
    """

    raw: bytes = b""
    low_power: bool = False
    s1: int | None = None
    s2: int | None = None
    color: int | None = None
    updated_at: float = field(default_factory=time.monotonic)
