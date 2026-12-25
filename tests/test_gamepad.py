import asyncio
import json

import pytest
from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QApplication

from core.config import AppConfig, load_config
from core.gamepad import GamepadController, GamepadDevice, SDLGamepadBackend
from core.types import Action, MotionCommand, OperatingMode
from core.types import SensorReading
from apitor_ble.protocol import Direction, Motor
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
                               default_speed=4, supporting_speed=4, invert_drive=False),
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
    win.watchdog._cancel_timer("supporting")
    win._stop_supporting_hold(send_stop=False)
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
    assert window.link.motor_log[-2:] == [(int(Motor.M1), 0, 0), (int(Motor.M2), 0, 0)]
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
    assert window.link.motor_log[-2:] == [(int(Motor.M1), 0, 0), (int(Motor.M2), 0, 0)]
    await window.link.disconnect()


@pytest.mark.asyncio
async def test_gamepad_respects_emergency_resume_and_keyboard_stop(window):
    await window.link.connect()
    inputs(window.gamepad)
    inputs(window.gamepad, "button:0")
    await asyncio.sleep(0.02)

    async def queued_arm_move():
        await asyncio.sleep(0.05)
        await window._submit_command(MotionCommand(Action.SUPPORTING_FORWARD, "ai", speed=5))

    window._ai_task = asyncio.create_task(queued_arm_move())
    await asyncio.sleep(0)
    await window.watchdog.emergency_stop()
    await asyncio.sleep(0)
    assert window._held_gamepad_action is None
    assert window._ai_task.cancelled()
    assert window.watchdog.resume()
    count = len(window.link.motor_log)
    inputs(window.gamepad, "button:0")
    await asyncio.sleep(0.08)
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


def test_raw_sensor_packets_do_not_fill_console_but_readouts_still_update(window):
    before = window.dev_console.toPlainText()
    window._on_link_io("RX sensor raw=55aa0000 low_power=False")
    window._on_sensor_reading(SensorReading(s1=12, s2=14, color=3))
    assert window.dev_console.toPlainText() == before
    assert window.left_sensor_value.text() == "12"
    assert window.right_sensor_value.text() == "14"
    window._on_link_io("TX motor motor=8 dir=1 speed=4")
    assert "TX motor motor=8" in window.dev_console.toPlainText()


@pytest.mark.asyncio
async def test_supporting_motor_port_direction_inversion_and_conflict(window):
    from robot.motors import MotorController

    await window.link.connect()
    for action, direction in (
        (Action.SUPPORTING_FORWARD, Direction.D1),
        (Action.SUPPORTING_BACKWARD, Direction.D2),
    ):
        assert await window.watchdog.submit(MotionCommand(action, "test", speed=5))
        assert window.link.motor_log[-1] == (int(Motor.M3), int(direction), 5)
    window.motors.supporting_inverted = True
    assert await window.watchdog.submit(MotionCommand(Action.SUPPORTING_FORWARD, "test", speed=5))
    assert window.link.motor_log[-1] == (int(Motor.M3), int(Direction.D2), 5)
    assert await window.watchdog.submit(MotionCommand(Action.SUPPORTING_STOP, "test", speed=99))
    assert window.link.motor_log[-1] == (int(Motor.M3), 0, 0)
    conflict = MotorController(window.link, "x", {"left_motor": 3, "right_motor": 2})
    with pytest.raises(ValueError, match="drive wheel"):
        conflict.motion_targets(Action.SUPPORTING_FORWARD)
    await window.link.disconnect()


@pytest.mark.asyncio
async def test_drive_and_supporting_rate_limits_are_independent_and_stops_preempt(window):
    await window.link.connect()
    window.watchdog.min_interval_s = 0.5
    assert await window.watchdog.submit(MotionCommand(Action.FORWARD, "test", speed=4))
    assert await window.watchdog.submit(MotionCommand(Action.SUPPORTING_FORWARD, "test", speed=5))
    assert not await window.watchdog.submit(MotionCommand(Action.RIGHT, "test", speed=4))
    assert not await window.watchdog.submit(MotionCommand(Action.SUPPORTING_BACKWARD, "test", speed=5))
    before = len(window.link.motor_log)
    assert await window.watchdog.submit(MotionCommand(Action.SUPPORTING_STOP, "test"))
    assert window.link.motor_log[before:] == [(int(Motor.M3), 0, 0)]
    assert await window.watchdog.submit(MotionCommand(Action.DRIVE_STOP, "test"))
    assert window.link.motor_log[-2:] == [(int(Motor.M1), 0, 0), (int(Motor.M2), 0, 0)]
    assert await window.watchdog.submit(MotionCommand(Action.STOP, "test"))
    assert window.link.motor_log[-1] == (0, 0, 0)
    await window.link.disconnect()


@pytest.mark.asyncio
async def test_supporting_and_drive_deadlines_do_not_cancel_each_other(window):
    await window.link.connect()
    assert await window.watchdog.submit(MotionCommand(Action.FORWARD, "test", speed=4, seconds=0.08))
    assert await window.watchdog.submit(
        MotionCommand(Action.SUPPORTING_FORWARD, "test", speed=5, seconds=0.3)
    )
    await asyncio.sleep(0.14)
    assert (int(Motor.M1), 0, 0) in window.link.motor_log
    assert (int(Motor.M2), 0, 0) in window.link.motor_log
    assert (int(Motor.M3), 0, 0) not in window.link.motor_log
    await asyncio.sleep(0.2)
    assert window.link.motor_log[-1] == (int(Motor.M3), 0, 0)
    await window.link.disconnect()


@pytest.mark.asyncio
async def test_gamepad_drive_and_supporting_motor_run_and_release_independently(window):
    await window.link.connect()
    window.gamepad.bind("button:2", "supporting_forward")
    inputs(window.gamepad, "axis:5:+")
    inputs(window.gamepad, "axis:5:+", "button:0", "button:2")
    await asyncio.sleep(0.02)
    assert window._held_gamepad_action is Action.FORWARD
    assert window._supporting_hold_action is Action.SUPPORTING_FORWARD
    assert window._active_command.action is Action.FORWARD
    assert window._supporting_active_command.action is Action.SUPPORTING_FORWARD
    inputs(window.gamepad, "axis:5:+", "button:0")
    await asyncio.sleep(0.02)
    assert window.link.motor_log[-1] == (int(Motor.M3), 0, 0)
    assert window._held_gamepad_action is Action.FORWARD
    assert window._supporting_hold_action is None
    inputs(window.gamepad, "axis:5:+", "button:0", "button:2")
    await asyncio.sleep(0.02)
    inputs(window.gamepad, "axis:5:+", "button:2")
    await asyncio.sleep(0.02)
    assert window.link.motor_log[-2:] == [(int(Motor.M1), 0, 0), (int(Motor.M2), 0, 0)]
    assert window._supporting_hold_action is Action.SUPPORTING_FORWARD
    await asyncio.sleep(0.13)
    assert window.link.motor_log[-1] == (int(Motor.M3), int(Direction.D1), 4)
    inputs(window.gamepad, "axis:5:+", "button:1", "button:2")
    await asyncio.sleep(0.02)
    assert window.link.motor_log[-1] == (0, 0, 0)
    assert window._supporting_hold_action is None
    assert window._held_gamepad_action is None
    await window.link.disconnect()


def test_supporting_stop_requires_supporting_release_but_keeps_drive(controller):
    controller.bind("button:2", "supporting_forward")
    controller.bind("button:3", "supporting_stop")
    moves, supporting, actions = [], [], []
    controller.movement_changed.connect(moves.append)
    controller.supporting_changed.connect(supporting.append)
    controller.action_requested.connect(actions.append)
    inputs(controller, "axis:5:+")
    inputs(controller, "axis:5:+", "button:0", "button:2")
    inputs(controller, "axis:5:+", "button:0", "button:2", "button:3")
    inputs(controller, "axis:5:+", "button:0", "button:2")
    assert moves == ["forward"]
    assert supporting == ["supporting_forward", None]
    assert actions == ["supporting_stop"]
    inputs(controller, "axis:5:+", "button:0")
    inputs(controller, "axis:5:+", "button:0", "button:2")
    assert supporting[-1] == "supporting_forward"


@pytest.mark.asyncio
async def test_supporting_ui_hold_release_reverse_speed_and_focus_loss(window):
    await window.link.connect()
    window.supporting_speed_slider.setValue(5)
    assert load_config(window.config.config_path).supporting_speed == 5
    assert "Arm (M3)" == window.supporting_panel.title()
    await window._submit_command(MotionCommand(Action.FORWARD, "manual", speed=4))
    window.supporting_forward_button.pressed.emit()
    await asyncio.sleep(0.02)
    assert window.link.motor_log[-1] == (int(Motor.M3), int(Direction.D1), 5)
    window.supporting_forward_button.released.emit()
    await asyncio.sleep(0.02)
    assert window.link.motor_log[-1] == (int(Motor.M3), 0, 0)
    assert window._active_command.action is Action.FORWARD
    window.supporting_reverse_checkbox.setChecked(True)
    await asyncio.sleep(0.02)
    assert load_config(window.config.config_path).motor_profile["flip_supporting"]
    window.supporting_forward_button.pressed.emit()
    await asyncio.sleep(0.02)
    assert window.link.motor_log[-1] == (int(Motor.M3), int(Direction.D2), 5)
    window.eventFilter(window, QEvent(QEvent.Type.ApplicationDeactivate))
    await asyncio.sleep(0.02)
    assert window.link.motor_log[-1] == (0, 0, 0)
    assert window._supporting_hold_action is None
    count = len(window.link.motor_log)
    await asyncio.sleep(0.13)
    assert len(window.link.motor_log) == count
    await window.link.disconnect()


@pytest.mark.asyncio
@pytest.mark.parametrize("emergency", [False, True])
async def test_global_stop_cancels_inflight_supporting_write_without_resurrection(window, emergency):
    await window.link.connect()
    original = window.link.run_motor
    async def delayed(motor, direction, speed):
        if speed:
            await asyncio.sleep(0.15)
        await original(motor, direction, speed)
    window.link.run_motor = delayed
    task = asyncio.create_task(
        window.watchdog.submit(MotionCommand(Action.SUPPORTING_FORWARD, "test", speed=5))
    )
    await asyncio.sleep(0.01)
    if emergency:
        await window.watchdog.emergency_stop()
    else:
        await window.watchdog.submit(MotionCommand(Action.STOP, "test"))
    await asyncio.gather(task, return_exceptions=True)
    await asyncio.sleep(0.18)
    assert window.link.motor_log == [(0, 0, 0)]
    assert task.cancelled()
    if emergency:
        assert not await window.watchdog.submit(MotionCommand(Action.SUPPORTING_FORWARD, "test"))
        assert not await window.watchdog.submit(MotionCommand(Action.FORWARD, "test"))
        assert window.watchdog.resume()
    await window.link.disconnect()


@pytest.mark.asyncio
async def test_supporting_stop_does_not_cancel_inflight_drive_write(window):
    await window.link.connect()
    original = window.link.run_motor
    async def delayed(motor, direction, speed):
        if speed:
            await asyncio.sleep(0.03)
        await original(motor, direction, speed)
    window.link.run_motor = delayed
    task = asyncio.create_task(window.watchdog.submit(MotionCommand(Action.FORWARD, "test", speed=4)))
    await asyncio.sleep(0.01)
    assert await window.watchdog.submit(MotionCommand(Action.SUPPORTING_STOP, "test"))
    assert await task
    assert window.link.motor_log == [
        (int(Motor.M3), 0, 0), (int(Motor.M1), int(Direction.D2), 4),
        (int(Motor.M2), int(Direction.D1), 4),
    ]
    await window.link.disconnect()


@pytest.mark.asyncio
async def test_supporting_gamepad_speed_does_not_change_drive_speed(window):
    await window.link.connect()
    window.gamepad.bind("button:2", "supporting_speed_up")
    window.gamepad.bind("button:3", "supporting_speed:0")
    inputs(window.gamepad, "axis:5:+")
    window.supporting_speed_slider.setValue(12)
    inputs(window.gamepad, "axis:5:+", "button:2")
    assert window.supporting_speed == 12
    inputs(window.gamepad, "axis:5:+")
    inputs(window.gamepad, "axis:5:+", "button:3")
    assert window.supporting_speed == 0
    assert window.speed == 4
    assert "Speed is 0" in window.supporting_status_label.text()
    assert load_config(window.config.config_path).supporting_speed == 0
    await window.link.disconnect()


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", [OperatingMode.VOICE, OperatingMode.AUTONOMOUS])
async def test_mode_change_stops_both_channels_and_requires_release(window, monkeypatch, mode):
    from unittest.mock import AsyncMock

    monkeypatch.setattr(window, "_ensure_recognizer_running", AsyncMock())
    await window.link.connect()
    window.gamepad.bind("button:2", "supporting_forward")
    inputs(window.gamepad)
    inputs(window.gamepad, "button:0", "button:2")
    await asyncio.sleep(0.02)
    assert window._held_gamepad_action is Action.FORWARD
    assert window._supporting_hold_action is Action.SUPPORTING_FORWARD
    window.set_mode(mode)
    await asyncio.sleep(0.02)
    assert window.link.motor_log[-1] == (0, 0, 0)
    assert window._held_gamepad_action is None
    assert window._supporting_hold_action is None
    count = len(window.link.motor_log)
    inputs(window.gamepad, "button:0", "button:2")
    await asyncio.sleep(0.13)
    assert len(window.link.motor_log) == count
    await window.link.disconnect()


@pytest.mark.asyncio
async def test_close_stops_both_channels_before_disconnect(window, monkeypatch):
    await window.link.connect()
    window.gamepad.bind("button:2", "supporting_forward")
    inputs(window.gamepad)
    inputs(window.gamepad, "button:0", "button:2")
    await asyncio.sleep(0.02)
    stopped_before_disconnect = []
    original_disconnect = window.link.disconnect

    async def disconnect():
        stopped_before_disconnect.append(window.link.motor_log[-1] == (0, 0, 0))
        await original_disconnect()

    monkeypatch.setattr(window.link, "disconnect", disconnect)
    window.close()
    await asyncio.sleep(0.02)
    assert stopped_before_disconnect == [True]
    assert not window.link.is_connected
    assert window._held_gamepad_action is None
    assert window._supporting_hold_action is None
    count = len(window.link.motor_log)
    await asyncio.sleep(0.13)
    assert len(window.link.motor_log) == count


@pytest.mark.asyncio
async def test_arm_settings_offline_do_not_latch_emergency(window, monkeypatch):
    from unittest.mock import AsyncMock

    run_motor = AsyncMock(side_effect=RuntimeError("Not connected."))
    monkeypatch.setattr(window.link, "run_motor", run_motor)
    window.supporting_speed_slider.setValue(5)
    window.supporting_reverse_checkbox.setChecked(True)
    await asyncio.sleep(0.02)
    assert not window.watchdog.emergency
    run_motor.assert_not_awaited()
    saved = load_config(window.config.config_path)
    assert saved.supporting_speed == 5
    assert saved.motor_profile["flip_supporting"]
    await window.link.connect()
    assert not window.watchdog.halted
    await window.link.disconnect()


@pytest.mark.asyncio
async def test_unavailable_arm_controls_cannot_stop_driving(window):
    from robot.motors import MotorController

    window.motors = MotorController(window.link, "x", {"supporting_motor": 1})
    window.watchdog.motors = window.motors
    await window.link.connect()
    assert await window._submit_command(MotionCommand(Action.FORWARD, "manual", speed=4))
    before = len(window.link.motor_log)
    assert not await window.watchdog.submit(MotionCommand(Action.SUPPORTING_STOP, "test"))
    window._on_gamepad_action("supporting_stop")
    await asyncio.sleep(0.02)
    assert len(window.link.motor_log) == before
    assert not window.watchdog.emergency
    assert window._active_command.action is Action.FORWARD
    assert not window.supporting_forward_button.isEnabled()
    assert not window.supporting_backward_button.isEnabled()
    assert not window.supporting_stop_button.isEnabled()
    assert not window.supporting_speed_slider.isEnabled()
    await window.link.disconnect()


@pytest.mark.asyncio
async def test_arm_gamepad_remains_ready_with_zero_drive_speed(window):
    await window.link.connect()
    window.speed_slider.setValue(0)
    window.gamepad.bind("button:2", "supporting_forward")
    inputs(window.gamepad)
    window._refresh_gamepad_status()
    assert "Ready" in window.gamepad_status_label.text()
    inputs(window.gamepad, "button:2")
    await asyncio.sleep(0.02)
    assert window.link.motor_log[-1] == (int(Motor.M3), int(Direction.D1), 4)
    assert not any(motor in {int(Motor.M1), int(Motor.M2)} for motor, _, _ in window.link.motor_log)
    inputs(window.gamepad)
    await asyncio.sleep(0.02)
    assert window.link.motor_log[-1] == (int(Motor.M3), 0, 0)
    await window.link.disconnect()
