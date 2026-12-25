import asyncio
import json

import pytest
from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QApplication

from core.config import AppConfig, load_config
from core.gamepad import GamepadController, GamepadDevice, SDLGamepadBackend
from core.types import Action, MotionCommand, OperatingMode
from ui.dashboard import MainWindow
from ui.gamepad_dialog import GamepadDialog


DEVICE = GamepadDevice(
    7, "easysmx-test", "EasySMX",
    ("button:0", "button:1", "button:2", "button:3", "axis:0:+", "axis:0:-", "axis:5:+", "hat:0:up"),
)


class FakeBackend:
    def __init__(self):
        self.devices = [DEVICE]
        self.active = set()
        self.error = None

    def poll(self):
        if self.error:
            raise RuntimeError(self.error)
        return self.devices, {DEVICE.instance_id: set(self.active)}

    def close(self):
        pass


@pytest.fixture(scope="session")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def controller(app):
    backend = FakeBackend()
    pad = GamepadController(
        {DEVICE.guid: {"button:0": "forward", "button:1": "stop", "button:2": "speed_up",
                       "axis:0:+": "right", "axis:0:-": "left", "hat:0:up": "forward"}},
        12, backend=backend,
    )
    pad.timer.stop()
    pad.set_enabled(True)
    pad.poll()
    yield pad
    pad.close()


def inputs(pad, *controls):
    pad.backend.active = set(controls)
    pad.poll()


def test_button_axis_hat_and_release(controller):
    movements = []
    controller.movement_changed.connect(movements.append)
    inputs(controller, "button:0")
    inputs(controller, "button:0")
    inputs(controller)
    inputs(controller, "axis:0:-")
    inputs(controller, "axis:0:+")
    inputs(controller)
    inputs(controller, "hat:0:up")
    inputs(controller)
    assert movements == ["forward", None, "left", "right", None, "forward", None]


def test_unbound_idle_axis_does_not_block_bound_buttons_or_safety_rearm(controller):
    movements = []
    controller.movement_changed.connect(movements.append)
    controller.interrupt()
    inputs(controller, "axis:5:+")
    inputs(controller, "axis:5:+", "button:0")
    assert movements == ["forward"]
    controller.interrupt()
    inputs(controller, "axis:5:+", "button:0")
    assert movements == ["forward", None]
    inputs(controller, "axis:5:+")
    inputs(controller, "axis:5:+", "button:0")
    assert movements == ["forward", None, "forward"]


def test_sdl_axis_resting_at_positive_extreme_is_neutral():
    from types import SimpleNamespace

    axis = [1.0]
    joystick = SimpleNamespace(
        get_instance_id=lambda: 7, get_guid=lambda: DEVICE.guid, get_name=lambda: DEVICE.name,
        get_numaxes=lambda: 1, get_axis=lambda _index: axis[0],
        get_numbuttons=lambda: 0, get_numhats=lambda: 0,
    )
    backend = SDLGamepadBackend()
    backend._pygame = SimpleNamespace(
        event=SimpleNamespace(get=lambda: []),
        joystick=SimpleNamespace(get_count=lambda: 1, Joystick=lambda _index: joystick),
    )
    _, states = backend.poll()
    assert states[7] == set()
    axis[0] = 0.0
    _, states = backend.poll()
    assert states[7] == {"axis:0:-"}


def test_stop_preempts_movement_and_speed_until_all_released(controller):
    movements, actions = [], []
    controller.movement_changed.connect(movements.append)
    controller.action_requested.connect(actions.append)
    inputs(controller, "button:0")
    inputs(controller, "button:0", "button:1", "button:2")
    inputs(controller, "button:0")
    assert movements == ["forward", None]
    assert actions == ["stop"]
    inputs(controller)
    inputs(controller, "button:0")
    assert movements[-1] == "forward"


def test_speed_is_edge_triggered_and_fixed_speed_is_supported(controller):
    actions = []
    controller.action_requested.connect(actions.append)
    inputs(controller, "button:2")
    inputs(controller, "button:2")
    inputs(controller)
    controller.bind("button:3", "speed:4")
    inputs(controller)
    inputs(controller, "button:3")
    assert actions == ["speed_up", "speed:4"]
    with pytest.raises(ValueError):
        controller.bind("button:3", "speed:99")


@pytest.mark.parametrize("change", [
    lambda pad: pad.set_enabled(False),
    lambda pad: pad.set_suspended(True),
    lambda pad: pad.set_motion_allowed(False),
    lambda pad: pad.interrupt(),
])
def test_interrupt_clears_held_movement(controller, change):
    movements = []
    controller.movement_changed.connect(movements.append)
    inputs(controller, "button:0")
    change(controller)
    inputs(controller, "button:0")
    assert movements == ["forward", None]


def test_nonmanual_modes_allow_stop_but_not_driving(controller):
    movements, actions = [], []
    controller.movement_changed.connect(movements.append)
    controller.action_requested.connect(actions.append)
    controller.set_motion_allowed(False)
    inputs(controller)
    inputs(controller, "button:0")
    inputs(controller, "button:1")
    assert movements == []
    assert actions == ["stop"]


def test_disconnect_and_backend_error_stop_and_require_release(controller):
    movements, actions = [], []
    controller.movement_changed.connect(movements.append)
    controller.action_requested.connect(actions.append)
    inputs(controller, "button:0")
    controller.backend.devices = []
    controller.poll()
    assert movements == ["forward", None]
    assert actions == ["stop"]
    controller.backend.devices = [DEVICE]
    inputs(controller, "button:0")
    assert movements == ["forward", None]
    inputs(controller)
    inputs(controller, "button:0")
    controller.backend.error = "receiver unavailable"
    controller.poll()
    assert movements == ["forward", None, "forward", None]
    assert actions == ["stop", "stop"]


def test_device_profiles_do_not_leak_to_another_controller(controller):
    other = GamepadDevice(8, "other-guid", "Other", DEVICE.controls)
    controller.backend.devices.append(other)
    controller.poll()
    controller.select_device(other.instance_id)
    assert controller.profile == {}
    controller.bind("button:0", "left")
    controller.select_device(DEVICE.instance_id)
    assert controller.profile["button:0"] == "forward"
    controller.bind("button:0", None)
    assert "button:0" not in controller.profile
    controller.clear_bindings()
    assert controller.profile == {}


def test_binding_view_select_learn_unbind_and_save(controller, tmp_path):
    config = AppConfig(config_path=tmp_path / "settings" / "config.json")
    def save():
        config.gamepad_bindings = controller.bindings
        config.save()
    controller.bindings_changed.connect(save)
    dialog = GamepadDialog(controller, "en")
    dialog.buttons["button:0"].click()
    dialog.action_combo.setCurrentIndex(dialog.action_combo.findData("backward"))
    assert load_config(config.config_path).gamepad_bindings[DEVICE.guid]["button:0"] == "backward"
    controller.set_suspended(True)
    dialog.learn_button.setChecked(True)
    inputs(controller, "axis:0:+")
    assert dialog._selected_control == "axis:0:+"
    assert dialog.buttons["axis:0:+"].isChecked()
    dialog.action_combo.setCurrentIndex(dialog.action_combo.findData("speed_down"))
    assert controller.profile["axis:0:+"] == "speed_down"
    dialog.action_combo.setCurrentIndex(0)
    assert "axis:0:+" not in controller.profile
    inputs(controller)
    assert not dialog.buttons["axis:0:+"].isChecked()
    dialog.accept()


def test_invalid_saved_bindings_and_nonsecret_persistence(app, tmp_path):
    pad = GamepadController(
        {"good": {"button:0": "forward", "button:1": "execute", "button:2": "speed:99"},
         "bad": ["forward"]}, 12, backend=FakeBackend(),
    )
    pad.timer.stop()
    assert pad.bindings == {"good": {"button:0": "forward"}}
    config = AppConfig(gamepad_bindings=pad.bindings, openai_api_key="test-only",
                       config_path=tmp_path / "config.json")
    config.save()
    assert "openai_api_key" not in json.loads(config.config_path.read_text())
    assert load_config(config.config_path).gamepad_bindings == pad.bindings
    pad.close()


def test_packaged_config_loads_shipped_defaults_but_saves_to_user_directory(tmp_path, monkeypatch):
    import core.config as config_module

    bundled = tmp_path / "bundle" / "config.json"
    bundled.parent.mkdir()
    bundled.write_text('{"default_speed": 3, "invert_drive": true}')
    user_config = tmp_path / "user" / "config.json"
    monkeypatch.setattr(config_module.sys, "frozen", True, raising=False)
    monkeypatch.setattr(config_module, "_BUNDLED_CONFIG_PATH", bundled)
    monkeypatch.setattr(config_module, "DEFAULT_CONFIG_PATH", user_config)
    config = config_module.load_config()
    assert config.default_speed == 3
    assert config.invert_drive
    assert config.config_path == user_config
    config.gamepad_bindings = {DEVICE.guid: {"button:0": "right"}}
    config.save()
    assert config_module.load_config().gamepad_bindings == config.gamepad_bindings
    assert "gamepad_bindings" not in json.loads(bundled.read_text())


@pytest.fixture
def window(app, tmp_path):
    win = MainWindow(AppConfig(config_path=tmp_path / "config.json", command_min_interval_s=0,
                               default_speed=4, invert_drive=False),
                     simulate=True, start_mode=OperatingMode.MANUAL)
    win.gamepad.timer.stop()
    win.gamepad.backend = FakeBackend()
    win.gamepad.bindings = {DEVICE.guid: {"button:0": "forward", "button:1": "stop",
                                        "button:2": "speed_up", "button:3": "speed:0"}}
    win.gamepad_enabled_checkbox.setChecked(True)
    win.gamepad.poll()
    yield win
    win.gamepad.timer.stop()
    win._poll_timer.stop()
    win.watchdog._cancel_timer()
    if win._held_gamepad_task:
        win._held_gamepad_task.cancel()
    app.removeEventFilter(win)
    win.deleteLater()


@pytest.mark.asyncio
async def test_gamepad_drives_watchdog_and_release_stops_without_resurrection(window):
    await window.link.connect()
    inputs(window.gamepad)
    inputs(window.gamepad, "button:0")
    await asyncio.sleep(0.02)
    assert window.link.motor_log[-1][2] == 4
    assert window._active_command.source == "gamepad"
    await asyncio.sleep(0.13)
    assert len(window.link.motor_log) >= 4
    inputs(window.gamepad)
    await asyncio.sleep(0.02)
    assert window.link.motor_log[-1] == (0, 0, 0)
    count = len(window.link.motor_log)
    await asyncio.sleep(0.15)
    assert len(window.link.motor_log) == count
    await window.link.disconnect()


@pytest.mark.asyncio
@pytest.mark.parametrize("action", [Action.FORWARD, Action.BACKWARD, Action.LEFT, Action.RIGHT])
async def test_all_directions_reach_motors_with_unbound_idle_axis(window, action):
    await window.link.connect()
    window.gamepad.bind("button:0", action.value)
    inputs(window.gamepad, "axis:5:+")
    inputs(window.gamepad, "axis:5:+", "button:0")
    await asyncio.sleep(0.02)
    assert window._active_command is not None
    assert window._active_command.action is action
    assert any(entry[2] == 4 for entry in window.link.motor_log)
    inputs(window.gamepad, "axis:5:+")
    await asyncio.sleep(0.02)
    assert window.link.motor_log[-1] == (0, 0, 0)
    await window.link.disconnect()


@pytest.mark.asyncio
async def test_gamepad_respects_emergency_resume_and_keyboard_stop(window):
    await window.link.connect()
    inputs(window.gamepad)
    inputs(window.gamepad, "button:0")
    await asyncio.sleep(0.02)
    await window.watchdog.emergency_stop()
    assert window._held_gamepad_action is None
    assert window.watchdog.resume()
    count = len(window.link.motor_log)
    inputs(window.gamepad, "button:0")
    await asyncio.sleep(0.02)
    assert all(item == (0, 0, 0) for item in window.link.motor_log[count:])
    inputs(window.gamepad)
    inputs(window.gamepad, "button:0")
    await asyncio.sleep(0.02)
    await window._submit_command(MotionCommand(Action.STOP, "keyboard"))
    count = len(window.link.motor_log)
    inputs(window.gamepad, "button:0")
    await asyncio.sleep(0.15)
    assert all(item == (0, 0, 0) for item in window.link.motor_log[count:])
    await window.link.disconnect()


@pytest.mark.asyncio
async def test_mapping_and_focus_loss_pause_control_and_speed_is_clamped(window):
    await window.link.connect()
    inputs(window.gamepad)
    inputs(window.gamepad, "button:0")
    await asyncio.sleep(0.02)
    window._open_gamepad_bindings()
    await asyncio.sleep(0.02)
    assert window.gamepad.suspended
    assert window.link.motor_log[-1] == (0, 0, 0)
    window._gamepad_dialog.accept()
    inputs(window.gamepad, "button:0")
    await asyncio.sleep(0.02)
    assert window._held_gamepad_action is None
    inputs(window.gamepad)
    inputs(window.gamepad, "button:0")
    await asyncio.sleep(0.02)
    window.eventFilter(window, QEvent(QEvent.Type.ApplicationDeactivate))
    await asyncio.sleep(0.02)
    assert window._held_gamepad_action is None
    assert window.link.motor_log[-1] == (0, 0, 0)
    window.eventFilter(window, QEvent(QEvent.Type.ApplicationActivate))
    inputs(window.gamepad)
    window.speed_slider.setValue(12)
    inputs(window.gamepad, "button:2")
    assert window.speed == 12
    inputs(window.gamepad)
    inputs(window.gamepad, "button:3")
    assert window.speed == 0
    await window.link.disconnect()


@pytest.mark.asyncio
async def test_binding_view_enable_and_runtime_status_explain_blocked_controls(window):
    window.gamepad_enabled_checkbox.setChecked(False)
    assert "Disabled" in window.gamepad_status_label.text()
    window._open_gamepad_bindings()
    window._gamepad_dialog.enabled_checkbox.setChecked(True)
    assert window.gamepad_enabled_checkbox.isChecked()
    assert load_config(window.config.config_path).gamepad_enabled
    assert window.gamepad.suspended
    window._gamepad_dialog.accept()
    assert "Connect robot" in window.gamepad_status_label.text()
    await window.link.connect()
    inputs(window.gamepad, "axis:5:+")
    window._poll_recognizer()
    assert "Ready" in window.gamepad_status_label.text()
    window.speed_slider.setValue(0)
    assert "Speed is 0" in window.gamepad_status_label.text()
    window.speed_slider.setValue(4)
    inputs(window.gamepad, "axis:5:+", "button:0")
    await asyncio.sleep(0.02)
    console = window.dev_console.toPlainText()
    assert "GAMEPAD input=button:0 action=forward status=Ready" in console
    assert "CMD gamepad action=forward speed=4" in console
    await window.watchdog.emergency_stop()
    assert "Emergency stop" in window.gamepad_status_label.text()
    await window.link.disconnect()


@pytest.mark.asyncio
async def test_motor_command_failure_stops_hold_and_remains_visible(window):
    from unittest.mock import AsyncMock

    await window.link.connect()
    inputs(window.gamepad)
    window.motors.apply = AsyncMock(side_effect=RuntimeError("BLE write failed"))
    inputs(window.gamepad, "button:0")
    await asyncio.sleep(0.02)
    window._poll_recognizer()
    assert window._held_gamepad_action is None
    assert "BLE write failed" in window.gamepad_status_label.text()
    assert window.link.motor_log[-1] == (0, 0, 0)
    await window.link.disconnect()


def test_sdl_backend_starts_without_a_receiver(app, monkeypatch):
    monkeypatch.setenv("SDL_VIDEODRIVER", "dummy")
    backend = SDLGamepadBackend()
    try:
        devices, states = backend.poll()
        assert isinstance(devices, list)
        assert isinstance(states, dict)
    finally:
        backend.close()
