"""Manual smoke-test script: exercises the full async pipeline against the
simulated robot link. Not part of the pytest suite (which uses its own
fixtures) -- this is for interactive verification during development.
"""
import asyncio
import sys

from PySide6.QtWidgets import QApplication
from qasync import QEventLoop

from core.config import load_config
from core.types import Action, MotionCommand, OperatingMode, SensorReading
from ui.dashboard import MainWindow


async def run_checks(window: MainWindow) -> None:
    print("Checking the gamepad input backend...")
    window.gamepad.poll()
    assert not window.gamepad._error, window.gamepad._error
    print("Connecting to simulated robot...")
    await window.link.connect()
    await asyncio.sleep(0.1)
    print("Connected:", window.link.is_connected, "state:", window.link.state)
    print("Watchdog halted after connect:", window.watchdog.halted)
    assert window.link.is_connected
    assert not window.watchdog.halted

    print("Submitting FORWARD...")
    ok = await window.watchdog.submit(MotionCommand(action=Action.FORWARD, source="test", speed=5))
    print("submit() ->", ok, "motor_log:", window.link.motor_log)
    assert ok
    assert window.link.motor_log, "expected simulated motor writes"

    if window.motors.supporting_available:
        print("Checking independent Arm control...")
        assert await window._submit_command(
            MotionCommand(Action.SUPPORTING_FORWARD, "test", speed=5)
        )
        motor = int(window.motors.supporting_motor)
        assert window.link.motor_log[-1][0] == motor
        before = len(window.link.motor_log)
        assert await window._submit_command(MotionCommand(Action.SUPPORTING_STOP, "test"))
        assert window.link.motor_log[before:] == [(motor, 0, 0)]

    print("Waiting for a simulated sensor frame...")
    await asyncio.sleep(1.2)
    assert window.sensors.latest.raw, "expected at least one simulated sensor frame"

    print("Triggering EMERGENCY STOP...")
    await window.watchdog.emergency_stop()
    print("emergency:", window.watchdog.emergency, "halted:", window.watchdog.halted)
    assert window.watchdog.emergency
    assert window.watchdog.halted

    print("Confirming a command is rejected while halted...")
    ok2 = await window.watchdog.submit(MotionCommand(action=Action.FORWARD, source="test", speed=5))
    print("submit() while halted ->", ok2)
    assert not ok2

    print("Resuming...")
    resumed = window.watchdog.resume()
    print("resume() ->", resumed, "halted now:", window.watchdog.halted)
    assert resumed
    assert not window.watchdog.halted

    print("Testing forward/backward inversion mapping...")
    window.invert_drive = True
    inverted = window._map_command_for_drive_orientation(
        MotionCommand(action=Action.FORWARD, source="test", speed=5)
    )
    inverted_turn = window._map_command_for_drive_orientation(
        MotionCommand(action=Action.LEFT, source="test", speed=5)
    )
    print("inverted command:", inverted)
    print("inverted turn command:", inverted_turn)
    assert inverted.action is Action.BACKWARD
    assert inverted_turn.action is Action.RIGHT
    window.invert_drive = False

    print("Testing AI planner validation (no network call, offline unit check)...")
    plan = window.planner._validate(
        '[{"action": "forward", "speed": 99, "seconds": 999}, '
        '{"action": "nonsense_action"}, {"action": "stop"}]'
    )
    print("Validated plan:", plan)
    assert len(plan) == 2, "unknown action should be dropped"
    assert plan[0].speed <= window.config.max_speed, "speed must be clamped"
    assert plan[0].seconds <= window.config.max_move_seconds, "duration must be clamped"

    print("Testing voice command interpreter (offline, no mic)...")
    cmd_en = window.interpreter.parse("robot go forward")
    cmd_ru = window.interpreter.parse("вперед")
    cmd_ru_asr_variant = window.interpreter.parse("перед")
    cmd_ru_translit_variant = window.interpreter.parse("pered")
    cmd_de = window.interpreter.parse("vorwärts")
    cmd_stop = window.interpreter.parse("please stop now")
    script = window.interpreter.parse_script("forward 2 sec then right 2 sec")
    compact_script = window.interpreter.parse_script("forward left stop")
    window.config.voice_default_seconds = 2.4
    defaulted = window._apply_voice_default_duration(
        MotionCommand(action=Action.FORWARD, source="voice", speed=6, seconds=None)
    )
    window.turn_friction_coeff = 1.25
    window.config.turn_friction_coeff = 1.25
    turn_defaulted = window._apply_voice_default_duration(
        MotionCommand(action=Action.RIGHT, source="voice", speed=6, seconds=None)
    )
    print(
        "EN:",
        cmd_en,
        "RU:",
        cmd_ru,
        "RU-ASR:",
        cmd_ru_asr_variant,
        "RU-TRANSLIT:",
        cmd_ru_translit_variant,
        "DE:",
        cmd_de,
        "STOP:",
        cmd_stop,
    )
    print("SCRIPT:", script)
    print("COMPACT SCRIPT:", compact_script)
    print("VOICE DEFAULT DURATION:", defaulted)
    print("VOICE TURN DEFAULT DURATION:", turn_defaulted)
    assert cmd_en is not None and cmd_en.action is Action.FORWARD
    assert cmd_ru is not None and cmd_ru.action is Action.FORWARD
    assert cmd_ru_asr_variant is not None and cmd_ru_asr_variant.action is Action.FORWARD
    assert cmd_ru_translit_variant is not None and cmd_ru_translit_variant.action is Action.FORWARD
    assert cmd_de is not None and cmd_de.action is Action.FORWARD
    assert cmd_stop is not None and cmd_stop.action is Action.STOP
    assert len(script) == 2
    assert script[0].action is Action.FORWARD and script[0].seconds == 2.0
    assert script[1].action is Action.RIGHT and script[1].seconds == 2.0
    assert [cmd.action for cmd in compact_script] == [Action.FORWARD, Action.LEFT, Action.STOP]
    assert defaulted.seconds == 2.4
    assert window.config.voice_default_seconds == 2.4
    assert turn_defaulted.seconds == window.config.voice_default_turn_seconds * window.turn_friction_coeff
    assert window.interpreter.is_autonomous_request("Робот, объезжай препятствия")

    print("Testing voice-mode obstacle avoidance decision...")
    avoid_left = window._voice_obstacle_avoidance_command(
        SensorReading(s1=3, s2=9)
    )
    avoid_right = window._voice_obstacle_avoidance_command(
        SensorReading(s1=9, s2=4)
    )
    avoid_both = window._voice_obstacle_avoidance_command(
        SensorReading(s1=2, s2=2)
    )
    avoid_none = window._voice_obstacle_avoidance_command(
        SensorReading(s1=8, s2=9)
    )
    avoid_binary_clear = window._voice_obstacle_avoidance_command(
        SensorReading(s1=1, s2=1)
    )
    avoid_binary_left = window._voice_obstacle_avoidance_command(
        SensorReading(s1=0, s2=1)
    )
    print(
        "VOICE AVOID:",
        avoid_left,
        avoid_right,
        avoid_both,
        avoid_none,
        avoid_binary_clear,
        avoid_binary_left,
    )
    assert avoid_left is not None and avoid_left.action is Action.RIGHT
    assert avoid_right is not None and avoid_right.action is Action.LEFT
    assert avoid_both is not None and avoid_both.action is Action.BACKWARD
    assert avoid_none is None
    assert avoid_binary_clear is None
    assert avoid_binary_left is not None and avoid_binary_left.action is Action.RIGHT

    print("Testing sensor calibration helper...")
    window.sensors.capture_baseline()
    baseline = window.sensors.latest.raw
    changed = bytearray(baseline)
    changed[8] = (changed[8] + 99) % 256  # perturb only the byte we're calibrating
    window.sensors.feed(bytes(changed), low_power=False)
    suggestion = window.sensors.suggest_changed_index()
    print("suggest_changed_index() ->", suggestion)
    assert suggestion == 8

    await window.link.disconnect()
    print("\nALL SMOKE CHECKS PASSED")


def main() -> int:
    config = load_config()
    app = QApplication(sys.argv[:1])
    loop = QEventLoop(app)
    asyncio.set_event_loop(loop)
    window = MainWindow(config, simulate=True, start_mode=OperatingMode.MANUAL)

    exit_code = 0

    async def runner():
        nonlocal exit_code
        try:
            await run_checks(window)
        except Exception as exc:  # noqa: BLE001
            print("SMOKE CHECK FAILED:", repr(exc))
            exit_code = 1
        finally:
            loop.stop()

    with loop:
        asyncio.ensure_future(runner())
        loop.run_forever()
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
