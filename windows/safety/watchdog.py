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
* Drive and supporting motor have independent rate limits and stop timers.
  Scoped stops affect only their channel; global and emergency stops affect both.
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

from core.types import SUPPORTING_ACTIONS, Action, ConnectionState, MotionCommand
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
        self._supporting_timer_task: asyncio.Task | None = None
        self._last_sent = 0.0
        self._last_supporting_sent = 0.0
        self._inflight: dict[str, set[asyncio.Task]] = {"drive": set(), "supporting": set()}
        self._versions = {"drive": 0, "supporting": 0}
        self._stopping = {"drive": 0, "supporting": 0}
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
            for channel in self._versions:
                self._versions[channel] += 1
                self._cancel_timer(channel)
                self._cancel_inflight(channel)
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
        self._notify()
        await self.submit(MotionCommand(Action.STOP, "emergency"))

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
        if command.action in SUPPORTING_ACTIONS and not self.motors.supporting_available:
            log.debug("Dropped %s: arm port is assigned to a drive wheel.", command.action)
            return False
        if command.action in {Action.STOP, Action.DRIVE_STOP, Action.SUPPORTING_STOP}:
            return await self._stop(command)

        channel = "supporting" if command.action in SUPPORTING_ACTIONS else "drive"
        if self.halted or self._stopping[channel]:
            log.debug("Dropped %s from %s: watchdog halted.", command.action, command.source)
            return False

        now = time.monotonic()
        last_sent = self._last_supporting_sent if channel == "supporting" else self._last_sent
        if self.min_interval_s and (now - last_sent) < self.min_interval_s:
            log.debug("Dropped %s from %s: rate-limited.", command.action, command.source)
            return False

        clamped = self._clamp(command)
        if channel == "supporting":
            self._last_supporting_sent = now
        else:
            self._last_sent = now
        task = asyncio.current_task()
        version = self._versions[channel]
        if task is not None:
            self._inflight[channel].add(task)
        try:
            await self.motors.apply(clamped)
            if version != self._versions[channel]:
                stop = Action.SUPPORTING_STOP if channel == "supporting" else Action.DRIVE_STOP
                await self._stop(MotionCommand(stop, "safety"))
                return False
            self._cancel_timer(channel)
            if clamped.action is not Action.WAIT:
                duration = clamped.seconds if clamped.seconds is not None else self.max_move_seconds
                timer = asyncio.ensure_future(self._stop_after(duration, channel))
                if channel == "supporting":
                    self._supporting_timer_task = timer
                else:
                    self._timer_task = timer
            return True
        finally:
            if task is not None:
                self._inflight[channel].discard(task)

    async def _stop(self, command: MotionCommand) -> bool:
        channels = ("drive", "supporting") if command.action is Action.STOP else (
            "supporting" if command.action is Action.SUPPORTING_STOP else "drive",
        )
        for channel in channels:
            self._versions[channel] += 1
            self._stopping[channel] += 1
            self._cancel_timer(channel)
            self._cancel_inflight(channel)
        try:
            if command.action is Action.STOP:
                await self.link.stop_all_motors()
            elif self.link.is_connected:
                await self.motors.apply(replace(command, speed=0))
        except Exception:  # noqa: BLE001 - stopping is best-effort even after a link failure
            log.exception("%s failed", command.action.value)
            if command.action is not Action.STOP:
                self._emergency = True
                await self._stop(MotionCommand(Action.STOP, "stop_failure"))
        finally:
            for channel in channels:
                self._stopping[channel] -= 1
            self._notify()
        return True

    def _cancel_inflight(self, channel: str) -> None:
        try:
            current = asyncio.current_task()
        except RuntimeError:
            current = None
        for task in tuple(self._inflight[channel]):
            if task is not current:
                task.cancel()

    def _clamp(self, command: MotionCommand) -> MotionCommand:
        speed = max(0, min(self.max_speed, command.speed))
        seconds = command.seconds
        if seconds is not None:
            seconds = max(0.0, min(self.max_move_seconds, seconds))
        if speed != command.speed or seconds != command.seconds:
            return replace(command, speed=speed, seconds=seconds)
        return command

    def _cancel_timer(self, channel: str = "drive") -> None:
        timer = self._supporting_timer_task if channel == "supporting" else self._timer_task
        if timer is not None and not timer.done():
            try:
                current = asyncio.current_task()
            except RuntimeError:
                current = None
            if timer is not current:
                timer.cancel()
        if channel == "supporting":
            self._supporting_timer_task = None
        else:
            self._timer_task = None

    async def _stop_after(self, seconds: float, channel: str = "drive") -> None:
        try:
            await asyncio.sleep(seconds)
            stop = Action.SUPPORTING_STOP if channel == "supporting" else Action.DRIVE_STOP
            await self._stop(MotionCommand(stop, "watchdog"))
        except asyncio.CancelledError:
            pass
