"""Central safety gatekeeper. Every motion command passes through here.

Design (see README "Safety design" section for the rationale):

* A plain ``stop`` action (from voice, AI, or a behavior) always stops the
  motors immediately -- it never has to wait in line behind anything else.
* The dedicated **EMERGENCY STOP** control calls :meth:`emergency_stop`,
  which stops the motors *and* latches the watchdog shut until the user
  explicitly calls :meth:`resume`. Nothing but that explicit call can clear it.
* Speed and move duration are always clamped to configured maxima, and a move
  with no explicit duration is auto-stopped after ``max_move_seconds`` so a
  dropped command can't leave the robot running forever.
* A BLE disconnect is treated as an emergency too: we can't guarantee the
  physical robot stops itself (unverified on real hardware), so new motion is
  blocked until the user reconnects *and* explicitly resumes.
"""
from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable
from dataclasses import replace

from core.types import Action, ConnectionState, MotionCommand
from robot.bluetooth import RobotLinkBase
from robot.motors import MotorController

log = logging.getLogger(__name__)

ChangeCallback = Callable[[], None]


class SafetyWatchdog:
    def __init__(
        self,
        motors: MotorController,
        link: RobotLinkBase,
        *,
        max_speed: int = 12,
        max_move_seconds: float = 4.0,
        min_interval_s: float = 0.0,
    ) -> None:
        self.motors = motors
        self.link = link
        self.max_speed = max_speed
        self.max_move_seconds = max_move_seconds
        self.min_interval_s = min_interval_s

        self._emergency = False
        self._needs_resume = False
        self._timer_task: asyncio.Task | None = None
        self._last_sent = 0.0
        self._listeners: list[ChangeCallback] = []

        link.on_state_change(self._on_link_state)

    # -- state ------------------------------------------------------------ #
    @property
    def emergency(self) -> bool:
        """True only while the EMERGENCY STOP control is latched."""
        return self._emergency

    @property
    def needs_resume(self) -> bool:
        """True if a disconnect (or EMERGENCY STOP) is waiting on :meth:`resume`."""
        return self._needs_resume

    @property
    def halted(self) -> bool:
        """True if any motion command would currently be rejected."""
        return self._emergency or self._needs_resume or not self.link.is_connected

    def on_change(self, callback: ChangeCallback) -> None:
        """Register a callback invoked whenever halted/emergency state changes."""
        self._listeners.append(callback)

    def _notify(self) -> None:
        for callback in list(self._listeners):
            callback()

    def _on_link_state(self, state: ConnectionState, _detail: str | None) -> None:
        if state in (ConnectionState.DISCONNECTED, ConnectionState.ERROR):
            self._needs_resume = True
            self._cancel_timer()
            log.warning(
                "Robot link is %s. Treating this as an emergency: motion is "
                "blocked until you reconnect and press Resume. This app cannot "
                "guarantee the robot stops itself on a BLE disconnect "
                "(unverified on real hardware) -- power-cycle it if unsure.",
                state.value,
            )
        self._notify()

    # -- the big red button ------------------------------------------------ #
    async def emergency_stop(self) -> None:
        """Stop immediately and latch shut until :meth:`resume` is called."""
        self._emergency = True
        self._cancel_timer()
        self._notify()
        try:
            await self.link.stop_all_motors()
        except Exception:  # noqa: BLE001 - never let the UI crash on this path
            log.exception("stop_all_motors failed during emergency stop")

    def resume(self) -> bool:
        """Clear a latched emergency/disconnect state. Requires being connected."""
        if not self.link.is_connected:
            log.warning("Cannot resume: robot is not connected.")
            return False
        self._emergency = False
        self._needs_resume = False
        self._notify()
        return True

    # -- the one choke point every command source must use ---------------- #
    async def submit(self, command: MotionCommand) -> bool:
        """Validate, clamp, and (if allowed) send one command. Returns True if sent."""
        if command.action is Action.STOP:
            self._cancel_timer()
            try:
                await self.link.stop_all_motors()
            except Exception:  # noqa: BLE001
                log.exception("stop_all_motors failed")
            return True

        if self.halted:
            log.debug("Dropped %s from %s: watchdog halted.", command.action, command.source)
            return False

        now = time.monotonic()
        if self.min_interval_s and (now - self._last_sent) < self.min_interval_s:
            log.debug("Dropped %s from %s: rate-limited.", command.action, command.source)
            return False

        clamped = self._clamp(command)
        self._last_sent = now
        await self.motors.apply(clamped)
        self._cancel_timer()

        if clamped.action is not Action.WAIT:
            duration = clamped.seconds if clamped.seconds is not None else self.max_move_seconds
            self._timer_task = asyncio.ensure_future(self._stop_after(duration))
        return True

    def _clamp(self, command: MotionCommand) -> MotionCommand:
        speed = max(0, min(self.max_speed, command.speed))
        seconds = command.seconds
        if seconds is not None:
            seconds = max(0.0, min(self.max_move_seconds, seconds))
        if speed != command.speed or seconds != command.seconds:
            return replace(command, speed=speed, seconds=seconds)
        return command

    def _cancel_timer(self) -> None:
        if self._timer_task is not None and not self._timer_task.done():
            self._timer_task.cancel()
        self._timer_task = None

    async def _stop_after(self, seconds: float) -> None:
        try:
            await asyncio.sleep(seconds)
            await self.link.stop_all_motors()
        except asyncio.CancelledError:
            pass
