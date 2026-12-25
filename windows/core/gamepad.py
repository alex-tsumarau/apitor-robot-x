"""SDL gamepad input and configurable, edge-triggered robot controls."""
from __future__ import annotations

import os
from dataclasses import dataclass

from PySide6.QtCore import QObject, QTimer, Signal
from core.types import SUPPORTING_MOVES

MOVEMENT_ACTIONS = {"forward", "backward", "left", "right"}
SUPPORTING_MOVEMENT_ACTIONS = {action.value for action in SUPPORTING_MOVES}
BUTTON_ACTIONS = MOVEMENT_ACTIONS | SUPPORTING_MOVEMENT_ACTIONS | {
    "stop", "speed_up", "speed_down", "supporting_stop",
    "supporting_speed_up", "supporting_speed_down",
}


def valid_action(action: object, max_speed: int) -> bool:
    if not isinstance(action, str):
        return False
    if action in BUTTON_ACTIONS:
        return True
    if action.startswith(("speed:", "supporting_speed:")):
        try:
            return 0 <= int(action.split(":", 1)[1]) <= max_speed
        except ValueError:
            pass
    return False


@dataclass(frozen=True)
class GamepadDevice:
    instance_id: int
    guid: str
    name: str
    controls: tuple[str, ...]


class SDLGamepadBackend:
    """Poll actual buttons, axes and hats without assuming an EasySMX layout."""

    def __init__(self) -> None:
        self._pygame = None
        self._joysticks: dict[int, object] = {}
        self._neutral: dict[int, list[float]] = {}

    def poll(self) -> tuple[list[GamepadDevice], dict[int, set[str]]]:
        if self._pygame is None:
            os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")
            os.environ.setdefault("SDL_JOYSTICK_ALLOW_BACKGROUND_EVENTS", "1")
            import pygame

            pygame.display.init()
            pygame.joystick.init()
            self._pygame = pygame
        pygame = self._pygame
        pygame.event.get()
        devices = []
        states = {}
        attached = set()
        for index in range(pygame.joystick.get_count()):
            joystick = pygame.joystick.Joystick(index)
            instance_id = joystick.get_instance_id()
            attached.add(instance_id)
            if instance_id not in self._joysticks:
                self._joysticks[instance_id] = joystick
                # Triggers may rest at either extreme rather than at the stick's 0.
                self._neutral[instance_id] = [
                    1.0 if value > 0.8 else -1.0 if value < -0.8 else 0.0
                    for value in (joystick.get_axis(i) for i in range(joystick.get_numaxes()))
                ]
            controls = [f"button:{i}" for i in range(joystick.get_numbuttons())]
            active = {key for i, key in enumerate(controls) if joystick.get_button(i)}
            for i in range(joystick.get_numaxes()):
                negative, positive = f"axis:{i}:-", f"axis:{i}:+"
                controls.extend((negative, positive))
                value = joystick.get_axis(i) - self._neutral[instance_id][i]
                if value < -0.5:
                    active.add(negative)
                elif value > 0.5:
                    active.add(positive)
            for i in range(joystick.get_numhats()):
                controls.extend(f"hat:{i}:{direction}" for direction in ("up", "down", "left", "right"))
                x, y = joystick.get_hat(i)
                if x:
                    active.add(f"hat:{i}:{'right' if x > 0 else 'left'}")
                if y:
                    active.add(f"hat:{i}:{'up' if y > 0 else 'down'}")
            devices.append(GamepadDevice(instance_id, joystick.get_guid(), joystick.get_name(), tuple(controls)))
            states[instance_id] = active
        for instance_id in self._joysticks.keys() - attached:
            self._joysticks.pop(instance_id).quit()
            self._neutral.pop(instance_id, None)
        return devices, states

    def close(self) -> None:
        for joystick in self._joysticks.values():
            joystick.quit()
        self._joysticks.clear()
        self._neutral.clear()
        if self._pygame is not None:
            self._pygame.joystick.quit()
            self._pygame.display.quit()
            self._pygame = None


class GamepadController(QObject):
    devices_changed = Signal(object)
    selected_changed = Signal(object)
    input_changed = Signal(str, bool)
    movement_changed = Signal(object)
    supporting_changed = Signal(object)
    action_requested = Signal(str)
    bindings_changed = Signal()
    error_changed = Signal(str)

    def __init__(self, bindings: dict, max_speed: int, parent=None, *, backend=None) -> None:
        super().__init__(parent)
        self.backend = backend or SDLGamepadBackend()
        self.max_speed = max_speed
        self.bindings = {
            guid: {key: value for key, value in profile.items() if valid_action(value, max_speed)}
            for guid, profile in bindings.items()
            if isinstance(guid, str) and isinstance(profile, dict)
        } if isinstance(bindings, dict) else {}
        self.devices: list[GamepadDevice] = []
        self.selected: GamepadDevice | None = None
        self.enabled = False
        self.suspended = False
        self.motion_allowed = True
        self._active: set[str] = set()
        self._movement: str | None = None
        self._supporting: str | None = None
        self._blocked = True
        self._drive_blocked = False
        self._supporting_blocked = False
        self._error = ""
        self.timer = QTimer(self)
        self.timer.setInterval(50)
        self.timer.timeout.connect(self.poll)
        self.timer.start()

    @property
    def profile(self) -> dict[str, str]:
        return self.bindings.get(self.selected.guid, {}) if self.selected else {}

    @property
    def status(self) -> str:
        if self._error:
            return "error"
        if self.selected is None:
            return "none"
        if not self.enabled:
            return "disabled"
        if self.suspended:
            return "paused"
        if not self.profile:
            return "unbound"
        if not self.motion_allowed:
            return "mode"
        return "release" if self._blocked else "ready"

    def _set_movement(self, action: str | None) -> None:
        if self._movement != action:
            self._movement = action
            self.movement_changed.emit(action)

    def interrupt(self) -> None:
        """Require neutral controls before any new movement after a stop."""
        self._blocked = True
        self.interrupt_drive()
        self.interrupt_supporting()

    def interrupt_drive(self) -> None:
        self._drive_blocked = True
        self._set_movement(None)

    def interrupt_supporting(self) -> None:
        self._supporting_blocked = True
        self._set_supporting(None)

    def _set_supporting(self, action: str | None) -> None:
        if self._supporting != action:
            self._supporting = action
            self.supporting_changed.emit(action)

    def set_enabled(self, enabled: bool) -> None:
        if self.enabled != enabled:
            self.interrupt()
            self.enabled = enabled

    def set_suspended(self, suspended: bool) -> None:
        if self.suspended != suspended:
            self.interrupt()
            self.suspended = suspended

    def set_motion_allowed(self, allowed: bool) -> None:
        if self.motion_allowed != allowed:
            self.interrupt()
            self.motion_allowed = allowed

    def select_device(self, instance_id: int | None) -> None:
        device = next((d for d in self.devices if d.instance_id == instance_id), None)
        if self.selected != device:
            self.interrupt()
            self.selected = device
            self._active.clear()
            self.selected_changed.emit(device)

    def bind(self, control: str, action: str | None) -> None:
        if self.selected is None or control not in self.selected.controls:
            return
        if action is not None and not valid_action(action, self.max_speed):
            raise ValueError(f"Unknown gamepad action: {action}")
        self.interrupt()
        profile = self.bindings.setdefault(self.selected.guid, {})
        if action is None:
            profile.pop(control, None)
        else:
            profile[control] = action
        self.bindings_changed.emit()

    def clear_bindings(self) -> None:
        if self.selected:
            self.interrupt()
            self.bindings.pop(self.selected.guid, None)
            self.bindings_changed.emit()

    def poll(self) -> None:
        try:
            devices, states = self.backend.poll()
            error = ""
        except Exception as exc:  # Input failures must fail closed, not leave a held move running.
            devices, states, error = [], {}, str(exc)
        if error != self._error:
            self._error = error
            self.error_changed.emit(error)
        if devices != self.devices:
            self.devices = devices
            self.devices_changed.emit(devices)
        if self.selected and self.selected not in devices:
            self.select_device(None)
            if self.enabled:
                self.action_requested.emit("stop")
        if self.selected is None and devices:
            self.select_device(devices[0].instance_id)
        active = states.get(self.selected.instance_id, set()) if self.selected else set()
        self.process_inputs(active)

    def process_inputs(self, active: set[str]) -> None:
        pressed = active - self._active
        for control in sorted(self._active - active):
            self.input_changed.emit(control, False)
        for control in sorted(pressed):
            self.input_changed.emit(control, True)
        self._active = set(active)
        if not self.enabled or self.suspended:
            return
        profile = self.profile
        if self._blocked:
            # Unassigned axes can be permanently active on otherwise idle gamepads.
            if not active.intersection(profile):
                self._blocked = False
                self._drive_blocked = False
                self._supporting_blocked = False
            return
        if any(profile.get(control) == "stop" for control in active):
            self.interrupt()
            self.action_requested.emit("stop")
            return
        supporting_stop = any(profile.get(control) == "supporting_stop" for control in active)
        if supporting_stop:
            self.interrupt_supporting()
            if any(profile.get(control) == "supporting_stop" for control in pressed):
                self.action_requested.emit("supporting_stop")
        for control in sorted(pressed):
            action = profile.get(control)
            if action and action not in MOVEMENT_ACTIONS | SUPPORTING_MOVEMENT_ACTIONS | {"supporting_stop"}:
                self.action_requested.emit(action)
        if not any(profile.get(control) in MOVEMENT_ACTIONS for control in active):
            self._drive_blocked = False
        if not any(profile.get(control) in SUPPORTING_MOVEMENT_ACTIONS | {"supporting_stop"} for control in active):
            self._supporting_blocked = False
        self._set_movement(
            self._choose_movement(active, pressed, MOVEMENT_ACTIONS, self._movement)
            if not self._drive_blocked else None
        )
        self._set_supporting(
            self._choose_movement(active, pressed, SUPPORTING_MOVEMENT_ACTIONS, self._supporting)
            if not self._supporting_blocked else None
        )

    def _choose_movement(self, active: set[str], pressed: set[str], actions: set[str],
                         current: str | None) -> str | None:
        if not self.motion_allowed:
            return None
        profile = self.profile
        fresh = next((profile[key] for key in sorted(pressed) if profile.get(key) in actions), None)
        if fresh:
            return fresh
        if current in {profile.get(key) for key in active}:
            return current
        return next((profile[key] for key in sorted(active) if profile.get(key) in actions), None)

    def close(self) -> None:
        self.timer.stop()
        self.interrupt()
        self.backend.close()
