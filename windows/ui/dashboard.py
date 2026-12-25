"""Main application window for Robot X Studio.

Wires together the robot link, safety watchdog, voice recognizer, AI planner,
and autonomous behaviors behind the dashboard UI described in the design doc:
connection status, live S1/S2/color sensor readouts, an operating-mode
selector, a motor speed slider, and a prominent EMERGENCY STOP button.
"""
from __future__ import annotations

import asyncio
import logging
from dataclasses import replace
from datetime import datetime
from pathlib import Path
import time

from PySide6.QtCore import QEvent, Qt, QTimer
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QPushButton,
    QSlider,
    QStatusBar,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from ai.planner import AIPlanner, AIPlannerUnavailable
from behaviors.color_reaction import ColorReaction
from behaviors.line_following import LineFollowing
from behaviors.obstacle_avoidance import ObstacleAvoidance
from core.config import AppConfig
from core.types import (
    MODE_REQUIRES_INTERNET,
    Action,
    ConnectionState,
    MotionCommand,
    OperatingMode,
    SensorReading,
)
from robot.bluetooth import RobotLink, RobotLinkBase, SimulatedRobotLink
from robot.motors import MotorController
from robot.sensors import SensorHub
from safety.watchdog import SafetyWatchdog
from voice.commands import CommandInterpreter
from voice.recognizer import VoiceRecognizer, load_model

log = logging.getLogger(__name__)

_MODE_LABELS: dict[OperatingMode, str] = {
    OperatingMode.VOICE: "Voice control",
    OperatingMode.AUTONOMOUS: "Autonomous driving",
    OperatingMode.LINE_FOLLOWING: "Line following",
    OperatingMode.COLOR_REACTION: "Color reaction",
    OperatingMode.AI_PROGRAMMING: "AI programming",
    OperatingMode.MANUAL: "Manual",
}

_STATE_LABELS: dict[ConnectionState, str] = {
    ConnectionState.DISCONNECTED: "Disconnected",
    ConnectionState.SCANNING: "Scanning…",
    ConnectionState.CONNECTING: "Connecting…",
    ConnectionState.CONNECTED: "Connected",
    ConnectionState.ERROR: "Error",
}

# Modes where a spoken "stop" should still preempt whatever is running, even
# though full directional voice control only applies in VOICE mode itself.
_VOICE_ACTIVE_MODES = {
    OperatingMode.VOICE,
    OperatingMode.AUTONOMOUS,
    OperatingMode.LINE_FOLLOWING,
    OperatingMode.COLOR_REACTION,
}

# Modes driven by a reactive sensor->command loop rather than voice/manual/AI.
_BEHAVIOR_MODES = {
    OperatingMode.AUTONOMOUS,
    OperatingMode.LINE_FOLLOWING,
    OperatingMode.COLOR_REACTION,
}

_VOICE_OBSTACLE_DISTANCE_CM = 5

_KEYBOARD_ACTIONS: dict[int, Action] = {
    Qt.Key.Key_W: Action.FORWARD,
    Qt.Key.Key_Up: Action.FORWARD,
    Qt.Key.Key_S: Action.BACKWARD,
    Qt.Key.Key_Down: Action.BACKWARD,
    Qt.Key.Key_A: Action.LEFT,
    Qt.Key.Key_Left: Action.LEFT,
    Qt.Key.Key_D: Action.RIGHT,
    Qt.Key.Key_Right: Action.RIGHT,
}

_STOP_KEYS: set[int] = {Qt.Key.Key_Space, Qt.Key.Key_Escape}


class MainWindow(QMainWindow):
    def __init__(
        self,
        config: AppConfig,
        simulate: bool = False,
        start_mode: OperatingMode = OperatingMode.VOICE,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.config = config
        self.simulate = simulate
        self.mode = start_mode

        self.link: RobotLinkBase = (
            SimulatedRobotLink(config.robot_product)
            if simulate
            else RobotLink(config.robot_product, config.robot_name_filter)
        )
        self.motors = MotorController(
            self.link,
            config.robot_product,
            config.motor_profile,
        )
        self.sensors = SensorHub(config.sensor_byte_map)
        self.watchdog = SafetyWatchdog(
            self.motors,
            self.link,
            max_speed=config.max_speed,
            max_move_seconds=config.max_move_seconds,
            min_interval_s=config.command_min_interval_s,
        )
        self.interpreter = CommandInterpreter(default_speed=config.default_speed)
        self.planner = AIPlanner(
            config.openai_api_key,
            model=config.openai_model,
            max_speed=config.max_speed,
            max_seconds=config.max_move_seconds,
        )
        self.obstacle_behavior = ObstacleAvoidance(speed=config.default_speed)
        self.line_behavior = LineFollowing(speed=config.default_speed)
        self.color_behavior = ColorReaction()

        self.recognizer: VoiceRecognizer | None = None
        self._recognizer_language: str | None = None
        self._ai_task: asyncio.Task | None = None
        self._voice_script_task: asyncio.Task | None = None
        self._held_key_action: Action | None = None
        self._held_key_task: asyncio.Task | None = None
        self._active_command: MotionCommand | None = None
        self._active_started_at: float | None = None
        self._active_duration_s: float | None = None
        self.speed = config.default_speed
        self.invert_drive = bool(config.invert_drive)
        self.avoid_obstacles_all_modes = bool(config.avoid_obstacles_all_modes)
        self.turn_friction_coeff = float(config.turn_friction_coeff)
        self._sensor_unavailable_warned = False

        self.link.on_state_change(self._on_link_state)
        self.link.on_io_event(self._on_link_io)
        self.link.on_raw_sensor(lambda raw, low_power: self.sensors.feed(raw, low_power))
        self.sensors.on_reading(self._on_sensor_reading)
        self.watchdog.on_change(self._refresh_safety_ui)

        self._build_ui()
        app = QApplication.instance()
        if app is not None:
            app.installEventFilter(self)
        self._append_console(
            f"Startup ({'simulation' if self.simulate else 'bluetooth'}) "
            f"mode={_MODE_LABELS[start_mode]}"
        )

        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(100)
        self._poll_timer.timeout.connect(self._poll_recognizer)
        self._poll_timer.start()

        self.set_mode(start_mode)
        self._refresh_safety_ui()
        self._on_link_state(self.link.state, None)

    # ------------------------------------------------------------------ #
    # UI construction
    # ------------------------------------------------------------------ #
    def _build_ui(self) -> None:
        self.setWindowTitle("Robot X Studio")
        self.resize(480, 640)

        central = QWidget(self)
        self.setCentralWidget(central)
        root = QVBoxLayout(central)

        root.addLayout(self._build_header())
        root.addWidget(self._build_sensor_panel())
        root.addWidget(self._build_mode_panel())
        root.addWidget(self._build_speed_panel())
        self.voice_panel = self._build_voice_panel()
        root.addWidget(self.voice_panel)
        self.manual_panel = self._build_manual_panel()
        root.addWidget(self.manual_panel)
        self.ai_panel = self._build_ai_panel()
        root.addWidget(self.ai_panel)
        self.console_panel = self._build_console_panel()
        root.addWidget(self.console_panel)
        root.addLayout(self._build_safety_panel())

        self.setStatusBar(QStatusBar(self))
        self.statusBar().showMessage("Ready.")

    def _build_header(self) -> QVBoxLayout:
        layout = QVBoxLayout()
        top_row = QHBoxLayout()
        title = QLabel("<b>Robot X Studio</b>")
        title.setStyleSheet("font-size: 18px;")
        top_row.addWidget(title)
        top_row.addStretch(1)
        self.status_label = QLabel(_STATE_LABELS[self.link.state])
        top_row.addWidget(self.status_label)
        self.connect_button = QPushButton("Connect")
        self.connect_button.clicked.connect(self._on_connect_clicked)
        top_row.addWidget(self.connect_button)
        layout.addLayout(top_row)

        run_row = QHBoxLayout()
        self.run_action_label = QLabel("🤖 Action: idle")
        self.run_motors_label = QLabel("⚙️ Motors: —")
        self.run_speed_label = QLabel("🚀 Speed: —")
        self.run_duration_label = QLabel("⏱ Duration: —")
        self.run_remaining_label = QLabel("⌛ Left: —")
        for label in (
            self.run_action_label,
            self.run_motors_label,
            self.run_speed_label,
            self.run_duration_label,
            self.run_remaining_label,
        ):
            label.setStyleSheet("font-size: 12px;")
            run_row.addWidget(label)
        run_row.addStretch(1)
        layout.addLayout(run_row)
        self._refresh_running_status()
        return layout

    def _build_sensor_panel(self) -> QGroupBox:
        box = QGroupBox("Sensors")
        layout = QHBoxLayout(box)
        self.left_sensor_title = QLabel("🧭 S1 Left")
        self.left_sensor_dot = QLabel("●")
        self.left_sensor_value = QLabel("—")
        self._set_dot_style(self.left_sensor_dot, "#7f8c8d")
        self.left_sensor_dot.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.left_sensor_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.left_sensor_value.setAlignment(Qt.AlignmentFlag.AlignCenter)
        left_col = QVBoxLayout()
        left_col.addWidget(self.left_sensor_title)
        left_col.addWidget(self.left_sensor_dot)
        left_col.addWidget(self.left_sensor_value)

        self.right_sensor_title = QLabel("🧭 S2 Right")
        self.right_sensor_dot = QLabel("●")
        self.right_sensor_value = QLabel("—")
        self._set_dot_style(self.right_sensor_dot, "#7f8c8d")
        self.right_sensor_dot.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.right_sensor_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.right_sensor_value.setAlignment(Qt.AlignmentFlag.AlignCenter)
        right_col = QVBoxLayout()
        right_col.addWidget(self.right_sensor_title)
        right_col.addWidget(self.right_sensor_dot)
        right_col.addWidget(self.right_sensor_value)

        self.color_sensor_title = QLabel("🎨 Color")
        self.color_sensor_dot = QLabel("●")
        self.color_sensor_value = QLabel("COL —")
        self._set_dot_style(self.color_sensor_dot, "#7f8c8d")
        self.color_sensor_dot.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.color_sensor_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.color_sensor_value.setAlignment(Qt.AlignmentFlag.AlignCenter)
        color_col = QVBoxLayout()
        color_col.addWidget(self.color_sensor_title)
        color_col.addWidget(self.color_sensor_dot)
        color_col.addWidget(self.color_sensor_value)

        layout.addLayout(left_col)
        layout.addLayout(right_col)
        layout.addLayout(color_col)
        return box

    def _build_mode_panel(self) -> QGroupBox:
        box = QGroupBox("Operating mode")
        layout = QVBoxLayout(box)
        row = QHBoxLayout()
        self.mode_combo = QComboBox()
        for mode in OperatingMode:
            self.mode_combo.addItem(_MODE_LABELS[mode], mode)
        self.mode_combo.currentIndexChanged.connect(self._on_mode_combo_changed)
        row.addWidget(self.mode_combo)
        self.mode_hint_label = QLabel("Offline")
        row.addWidget(self.mode_hint_label)
        layout.addLayout(row)
        self.avoid_all_modes_checkbox = QCheckBox("Avoid front obstacles in all modes")
        self.avoid_all_modes_checkbox.setChecked(self.avoid_obstacles_all_modes)
        self.avoid_all_modes_checkbox.toggled.connect(self._on_avoid_obstacles_all_modes_toggled)
        layout.addWidget(self.avoid_all_modes_checkbox)
        return box

    def _build_speed_panel(self) -> QGroupBox:
        box = QGroupBox("Motor speed")
        layout = QVBoxLayout(box)
        top_row = QHBoxLayout()
        self.speed_slider = QSlider(Qt.Orientation.Horizontal)
        self.speed_slider.setMinimum(0)
        self.speed_slider.setMaximum(self.config.max_speed)
        self.speed_slider.setValue(self.speed)
        self.speed_slider.valueChanged.connect(self._on_speed_changed)
        top_row.addWidget(self.speed_slider)
        self.speed_label = QLabel(f"{self.speed} / {self.config.max_speed}")
        top_row.addWidget(self.speed_label)
        self.invert_button = QPushButton()
        self.invert_button.setCheckable(True)
        self.invert_button.setChecked(self.invert_drive)
        self.invert_button.toggled.connect(self._on_invert_toggled)
        self._sync_invert_button_label()
        top_row.addWidget(self.invert_button)
        layout.addLayout(top_row)

        friction_row = QHBoxLayout()
        friction_row.addWidget(QLabel("Turn friction coeff"))
        self.turn_friction_spin = QDoubleSpinBox()
        self.turn_friction_spin.setDecimals(2)
        self.turn_friction_spin.setRange(0.5, 2.5)
        self.turn_friction_spin.setSingleStep(0.05)
        self.turn_friction_spin.setValue(self.turn_friction_coeff)
        self.turn_friction_spin.valueChanged.connect(self._on_turn_friction_changed)
        friction_row.addWidget(self.turn_friction_spin)
        self.turn_effective_label = QLabel(
            f"~{self.config.voice_default_turn_seconds * self.turn_friction_coeff:.2f}s turn"
        )
        friction_row.addWidget(self.turn_effective_label)
        friction_row.addStretch(1)
        layout.addLayout(friction_row)

        self.motor_map_label = QLabel()
        self.motor_map_label.setWordWrap(True)
        self._refresh_motor_map_label()
        layout.addWidget(self.motor_map_label)
        return box

    def _build_voice_panel(self) -> QGroupBox:
        box = QGroupBox("Voice control")
        layout = QVBoxLayout(box)
        row = QHBoxLayout()
        row.addWidget(QLabel("Language:"))
        self.lang_combo = QComboBox()
        for lang in self.config.available_languages:
            self.lang_combo.addItem(lang.upper(), lang)
        idx = self.lang_combo.findData(self.config.language)
        if idx >= 0:
            self.lang_combo.setCurrentIndex(idx)
        self.lang_combo.currentIndexChanged.connect(self._on_language_changed)
        row.addWidget(self.lang_combo)
        self.listening_label = QLabel("Not listening")
        row.addWidget(self.listening_label)
        layout.addLayout(row)
        timing_row = QHBoxLayout()
        timing_row.addWidget(QLabel("Default move duration (s):"))
        self.voice_default_seconds_spin = QDoubleSpinBox()
        self.voice_default_seconds_spin.setDecimals(1)
        self.voice_default_seconds_spin.setRange(0.1, 10.0)
        self.voice_default_seconds_spin.setSingleStep(0.1)
        self.voice_default_seconds_spin.setValue(float(self.config.voice_default_seconds))
        self.voice_default_seconds_spin.valueChanged.connect(self._on_voice_default_seconds_changed)
        timing_row.addWidget(self.voice_default_seconds_spin)
        timing_row.addStretch(1)
        layout.addLayout(timing_row)
        self.recognized_label = QLabel("«…»")
        self.recognized_label.setWordWrap(True)
        layout.addWidget(self.recognized_label)
        return box

    def _build_manual_panel(self) -> QGroupBox:
        box = QGroupBox("Manual control")
        grid = QGridLayout(box)
        forward = QPushButton("▲ Forward")
        backward = QPushButton("▼ Backward")
        left = QPushButton("◀ Left")
        right = QPushButton("▶ Right")
        stop = QPushButton("STOP")
        forward.clicked.connect(lambda: self._submit_manual(Action.FORWARD))
        backward.clicked.connect(lambda: self._submit_manual(Action.BACKWARD))
        left.clicked.connect(lambda: self._submit_manual(Action.LEFT))
        right.clicked.connect(lambda: self._submit_manual(Action.RIGHT))
        stop.clicked.connect(lambda: self._submit_manual(Action.STOP))
        grid.addWidget(forward, 0, 1)
        grid.addWidget(left, 1, 0)
        grid.addWidget(stop, 1, 1)
        grid.addWidget(right, 1, 2)
        grid.addWidget(backward, 2, 1)
        keyboard_hint = QLabel("Keyboard: ↑ ↓ ← → or W A S D (hold to move), Space/Esc = STOP")
        keyboard_hint.setWordWrap(True)
        grid.addWidget(keyboard_hint, 3, 0, 1, 3)
        return box

    def _build_ai_panel(self) -> QGroupBox:
        box = QGroupBox("AI programming (requires internet)")
        layout = QVBoxLayout(box)
        self.ai_instruction = QLineEdit()
        self.ai_instruction.setPlaceholderText(
            "e.g. 'drive forward for two seconds, then turn right'"
        )
        layout.addWidget(self.ai_instruction)
        row = QHBoxLayout()
        self.ai_run_button = QPushButton("Run")
        self.ai_run_button.clicked.connect(self._on_ai_run_clicked)
        row.addWidget(self.ai_run_button)
        self.ai_status_label = QLabel("")
        row.addWidget(self.ai_status_label)
        layout.addLayout(row)
        return box

    def _build_safety_panel(self) -> QHBoxLayout:
        layout = QHBoxLayout()
        self.resume_button = QPushButton("Resume")
        self.resume_button.clicked.connect(self._on_resume_clicked)
        layout.addWidget(self.resume_button)
        self.emergency_button = QPushButton("EMERGENCY STOP")
        self.emergency_button.setStyleSheet(
            "background-color: #c0392b; color: white; font-weight: bold; padding: 12px;"
        )
        self.emergency_button.clicked.connect(self._on_emergency_clicked)
        layout.addWidget(self.emergency_button, stretch=1)
        return layout

    def _build_console_panel(self) -> QGroupBox:
        box = QGroupBox("Developer console")
        layout = QVBoxLayout(box)
        self.dev_console = QTextEdit()
        self.dev_console.setReadOnly(True)
        self.dev_console.setMinimumHeight(90)
        self.dev_console.setMaximumHeight(120)
        self.dev_console.setPlaceholderText("Connection, TX/RX, and command events will appear here.")
        self.dev_console.document().setMaximumBlockCount(400)
        layout.addWidget(self.dev_console)
        row = QHBoxLayout()
        row.addStretch(1)
        clear_button = QPushButton("Clear")
        clear_button.clicked.connect(self.dev_console.clear)
        row.addWidget(clear_button)
        layout.addLayout(row)
        return box

    # ------------------------------------------------------------------ #
    # Mode switching
    # ------------------------------------------------------------------ #
    def set_mode(self, mode: OperatingMode) -> None:
        self.mode = mode
        idx = self.mode_combo.findData(mode)
        if idx >= 0 and self.mode_combo.currentIndex() != idx:
            self.mode_combo.blockSignals(True)
            self.mode_combo.setCurrentIndex(idx)
            self.mode_combo.blockSignals(False)

        needs_internet = MODE_REQUIRES_INTERNET[mode]
        self.mode_hint_label.setText("Requires internet" if needs_internet else "Offline")
        self.manual_panel.setVisible(mode == OperatingMode.MANUAL)
        self.voice_panel.setVisible(mode != OperatingMode.MANUAL)
        self.ai_panel.setVisible(mode == OperatingMode.AI_PROGRAMMING)
        if mode != OperatingMode.MANUAL:
            self._stop_keyboard_hold(send_stop=True)

        if mode in _VOICE_ACTIVE_MODES:
            asyncio.ensure_future(self._ensure_recognizer_running())
        else:
            self._stop_recognizer()

        self.statusBar().showMessage(f"Mode: {_MODE_LABELS[mode]}")

    def _on_mode_combo_changed(self, _index: int) -> None:
        mode = self.mode_combo.currentData()
        if mode is not None and mode != self.mode:
            self.set_mode(mode)

    # ------------------------------------------------------------------ #
    # Connection handling
    # ------------------------------------------------------------------ #
    def _on_connect_clicked(self) -> None:
        if self.link.is_connected:
            asyncio.ensure_future(self._disconnect())
        else:
            asyncio.ensure_future(self._connect())

    async def _connect(self) -> None:
        try:
            await self.link.connect(timeout=self.config.scan_timeout_s)
        except Exception as exc:  # noqa: BLE001 - surfaced via status label already
            log.exception("Connection failed")
            self.statusBar().showMessage(f"Connection failed: {exc}")

    async def _disconnect(self) -> None:
        await self.link.disconnect()

    def _on_link_state(self, state: ConnectionState, detail: str | None) -> None:
        self.status_label.setText(_STATE_LABELS[state] + (f" ({detail})" if detail else ""))
        self.connect_button.setText("Disconnect" if state == ConnectionState.CONNECTED else "Connect")
        self.connect_button.setEnabled(state not in (ConnectionState.SCANNING, ConnectionState.CONNECTING))
        if state is ConnectionState.CONNECTED:
            self._append_console(
                "State: CONNECTED "
                f"device={self.link.device_name or 'unknown'} "
                f"address={self.link.device_address or 'unknown'}"
            )
        elif state is ConnectionState.DISCONNECTED:
            self._append_console("State: DISCONNECTED")
        elif state is ConnectionState.ERROR:
            self._append_console(f"State: ERROR detail={detail or 'unknown'}")
        else:
            self._append_console(f"State: {state.value.upper()}")
        self._refresh_safety_ui()

    # ------------------------------------------------------------------ #
    # Sensors
    # ------------------------------------------------------------------ #
    def _on_sensor_reading(self, reading: SensorReading) -> None:
        self.left_sensor_value.setText(str(reading.s1) if reading.s1 is not None else "—")
        self.right_sensor_value.setText(str(reading.s2) if reading.s2 is not None else "—")
        self.color_sensor_value.setText(
            f"COL {reading.color}" if reading.color is not None else "COL —"
        )
        self._set_dot_style(self.left_sensor_dot, self._distance_to_color(reading.s1))
        self._set_dot_style(self.right_sensor_dot, self._distance_to_color(reading.s2))
        self._set_dot_style(self.color_sensor_dot, self._color_index_to_color(reading.color))

        if self.watchdog.halted:
            return

        sensors_unavailable = reading.s1 is None and reading.s2 is None
        obstacle_guard_active = self.avoid_obstacles_all_modes or self.mode in {
            OperatingMode.VOICE,
            OperatingMode.AUTONOMOUS,
        }
        if obstacle_guard_active and sensors_unavailable:
            if not self._sensor_unavailable_warned:
                self._sensor_unavailable_warned = True
                self._append_console(
                    "Safety: obstacle sensors unavailable (S1/S2 unmapped) -> issuing STOP"
                )
                self._submit_command_task(MotionCommand(action=Action.STOP, source="safety_sensor"))
            return
        if self._sensor_unavailable_warned and not sensors_unavailable:
            self._sensor_unavailable_warned = False
            self._append_console("Obstacle sensors restored.")

        if self.avoid_obstacles_all_modes:
            command = self._voice_obstacle_avoidance_command(reading)
            if command is not None:
                self._append_console(
                    "CMD avoid-all "
                    f"action={command.action.value} "
                    f"threshold={_VOICE_OBSTACLE_DISTANCE_CM}cm "
                    f"s1={reading.s1} s2={reading.s2}"
                )
                self._submit_command_task(command)
                return

        command: MotionCommand | None = None
        if self.mode == OperatingMode.VOICE:
            command = self._voice_obstacle_avoidance_command(reading)
            if command is not None:
                self._append_console(
                    "CMD voice-avoid "
                    f"action={command.action.value} "
                    f"threshold={_VOICE_OBSTACLE_DISTANCE_CM}cm "
                    f"s1={reading.s1} s2={reading.s2}"
                )
        elif self.mode == OperatingMode.AUTONOMOUS:
            command = self.obstacle_behavior.decide(reading)
        elif self.mode == OperatingMode.LINE_FOLLOWING:
            command = self.line_behavior.decide(reading)
        elif self.mode == OperatingMode.COLOR_REACTION:
            command = self.color_behavior.decide(reading)
        if command is not None:
            self._submit_command_task(command)

    @staticmethod
    def _set_dot_style(label: QLabel, color: str) -> None:
        label.setStyleSheet(f"font-size: 24px; color: {color};")

    @staticmethod
    def _distance_to_color(value: int | None) -> str:
        if value is None:
            return "#7f8c8d"
        if value in {0, 1}:
            return "#c0392b" if value == 0 else "#27ae60"
        if value <= _VOICE_OBSTACLE_DISTANCE_CM:
            return "#c0392b"
        if value <= 10:
            return "#f39c12"
        return "#27ae60"

    @staticmethod
    def _color_index_to_color(value: int | None) -> str:
        color_map = {
            1: "#e74c3c",
            2: "#f39c12",
            3: "#f1c40f",
            4: "#2ecc71",
            5: "#3498db",
            6: "#8e44ad",
            7: "#ffffff",
        }
        return color_map.get(value, "#7f8c8d")

    # ------------------------------------------------------------------ #
    # Speed
    # ------------------------------------------------------------------ #
    def _on_speed_changed(self, value: int) -> None:
        self.speed = value
        self.speed_label.setText(f"{value} / {self.config.max_speed}")
        self.interpreter.default_speed = value
        self.obstacle_behavior.speed = value
        self.line_behavior.speed = value

    def _on_invert_toggled(self, checked: bool) -> None:
        self.invert_drive = checked
        self._sync_invert_button_label()
        self.config.invert_drive = checked
        self._append_console(f"Drive direction inversion={'ON' if checked else 'OFF'}")
        try:
            self.config.save()
        except Exception as exc:  # noqa: BLE001
            log.warning("Failed to persist config: %s", exc)

    def _on_voice_default_seconds_changed(self, value: float) -> None:
        self.config.voice_default_seconds = float(value)
        self._append_console(f"Voice default move duration={self.config.voice_default_seconds:.1f}s")
        try:
            self.config.save()
        except Exception as exc:  # noqa: BLE001
            log.warning("Failed to persist config: %s", exc)

    def _on_avoid_obstacles_all_modes_toggled(self, checked: bool) -> None:
        self.avoid_obstacles_all_modes = checked
        self.config.avoid_obstacles_all_modes = checked
        self._append_console(
            f"Avoid front obstacles in all modes={'ON' if checked else 'OFF'}"
        )
        try:
            self.config.save()
        except Exception as exc:  # noqa: BLE001
            log.warning("Failed to persist config: %s", exc)

    def _sync_invert_button_label(self) -> None:
        self.invert_button.setText("Invert Drive: ON" if self.invert_drive else "Invert Drive: OFF")

    def _refresh_motor_map_label(self) -> None:
        left_motor = int(self.motors.profile.left_motor)
        right_motor = int(self.motors.profile.right_motor)
        self.motor_map_label.setText(
            f"⚙️ Motor map: M{left_motor} = left wheel, M{right_motor} = right wheel"
        )

    def _on_turn_friction_changed(self, value: float) -> None:
        self.turn_friction_coeff = float(value)
        self.config.turn_friction_coeff = self.turn_friction_coeff
        self.turn_effective_label.setText(
            f"~{self.config.voice_default_turn_seconds * self.turn_friction_coeff:.2f}s turn"
        )
        self._append_console(f"Turn friction coeff={self.turn_friction_coeff:.2f}")
        try:
            self.config.save()
        except Exception as exc:  # noqa: BLE001
            log.warning("Failed to persist config: %s", exc)

    def _map_command_for_drive_orientation(self, command: MotionCommand) -> MotionCommand:
        if not self.invert_drive:
            return command
        if command.action is Action.FORWARD:
            return replace(command, action=Action.BACKWARD)
        if command.action is Action.BACKWARD:
            return replace(command, action=Action.FORWARD)
        if command.action is Action.LEFT:
            return replace(command, action=Action.RIGHT)
        if command.action is Action.RIGHT:
            return replace(command, action=Action.LEFT)
        return command

    async def _submit_command(self, command: MotionCommand) -> bool:
        mapped = self._map_command_for_drive_orientation(command)
        if mapped.action is not command.action:
            self._append_console(
                f"CMD remap source={command.source} {command.action.value}->{mapped.action.value}"
            )
        sent = await self.watchdog.submit(mapped)
        self._track_running_command(mapped, sent=sent)
        return sent

    def _submit_command_task(self, command: MotionCommand) -> None:
        asyncio.ensure_future(self._submit_command(command))

    def _track_running_command(self, command: MotionCommand, *, sent: bool) -> None:
        if not sent:
            return
        if command.action is Action.STOP:
            self._active_command = None
            self._active_started_at = None
            self._active_duration_s = None
            self._refresh_running_status()
            return

        self._active_command = command
        self._active_started_at = time.monotonic()
        if command.action is Action.WAIT:
            self._active_duration_s = command.seconds
        elif command.action in {Action.FORWARD, Action.BACKWARD, Action.LEFT, Action.RIGHT}:
            self._active_duration_s = (
                command.seconds if command.seconds is not None else self.config.max_move_seconds
            )
        else:
            self._active_duration_s = None
        self._refresh_running_status()

    def _format_motor_targets(self, action: Action) -> str:
        targets = self.motors.motion_targets(action)
        if not targets:
            return "—"
        parts: list[str] = []
        for motor, direction in targets:
            name = getattr(direction, "name", str(direction)).lower()
            arrow = "⬆" if "forward" in name else "⬇" if "backward" in name else name
            parts.append(f"M{motor} {arrow}")
        return ", ".join(parts)

    def _refresh_running_status(self) -> None:
        command = self._active_command
        if command is None:
            self.run_action_label.setText("🤖 Action: idle")
            self.run_motors_label.setText("⚙️ Motors: —")
            self.run_speed_label.setText("🚀 Speed: —")
            self.run_duration_label.setText("⏱ Duration: —")
            self.run_remaining_label.setText("⌛ Left: —")
            return

        self.run_action_label.setText(f"🤖 Action: {command.action.value}")
        self.run_motors_label.setText(f"⚙️ Motors: {self._format_motor_targets(command.action)}")
        self.run_speed_label.setText(f"🚀 Speed: {command.speed}")

        duration = self._active_duration_s
        if duration is None:
            self.run_duration_label.setText("⏱ Duration: ∞")
            self.run_remaining_label.setText("⌛ Left: ∞")
            return

        self.run_duration_label.setText(f"⏱ Duration: {duration:.2f}s")
        started = self._active_started_at or time.monotonic()
        remaining = max(0.0, duration - (time.monotonic() - started))
        self.run_remaining_label.setText(f"⌛ Left: {remaining:.2f}s")

        if remaining <= 0.0 and command.action in {Action.FORWARD, Action.BACKWARD, Action.LEFT, Action.RIGHT}:
            self._active_command = None
            self._active_started_at = None
            self._active_duration_s = None
            self.run_action_label.setText("🤖 Action: idle")
            self.run_motors_label.setText("⚙️ Motors: —")
            self.run_speed_label.setText("🚀 Speed: —")
            self.run_duration_label.setText("⏱ Duration: —")
            self.run_remaining_label.setText("⌛ Left: —")

    # ------------------------------------------------------------------ #
    # Manual mode
    # ------------------------------------------------------------------ #
    def _submit_manual(self, action: Action) -> None:
        self._append_console(f"CMD manual action={action.value} speed={self.speed}")
        command = MotionCommand(action=action, source="manual", speed=self.speed)
        self._submit_command_task(command)

    def _start_keyboard_hold(self, action: Action) -> None:
        if self._held_key_action is action and self._held_key_task is not None and not self._held_key_task.done():
            return
        self._stop_keyboard_hold(send_stop=False)
        self._held_key_action = action
        self._submit_command_task(MotionCommand(action=action, source="keyboard", speed=self.speed))
        self._held_key_task = asyncio.ensure_future(self._keyboard_hold_loop(action))

    def _stop_keyboard_hold(self, *, send_stop: bool) -> None:
        self._held_key_action = None
        if self._held_key_task is not None and not self._held_key_task.done():
            self._held_key_task.cancel()
        self._held_key_task = None
        if send_stop:
            self._submit_command_task(
                MotionCommand(action=Action.STOP, source="keyboard", speed=self.speed)
            )

    async def _keyboard_hold_loop(self, action: Action) -> None:
        try:
            while self._held_key_action is action:
                await asyncio.sleep(0.55)
                if self._held_key_action is not action:
                    break
                await self._submit_command(
                    MotionCommand(action=action, source="keyboard", speed=self.speed)
                )
        except asyncio.CancelledError:
            pass

    # ------------------------------------------------------------------ #
    # Voice
    # ------------------------------------------------------------------ #
    def _on_language_changed(self, _index: int) -> None:
        self.config.language = self.lang_combo.currentData()
        if self.mode in _VOICE_ACTIVE_MODES:
            asyncio.ensure_future(self._ensure_recognizer_running())

    async def _ensure_recognizer_running(self) -> None:
        language = self.config.language
        if self.recognizer is not None and self._recognizer_language == language:
            self.recognizer.start()
            return
        self.listening_label.setText("Loading model…")
        try:
            model_dir = self.config.vosk_model_path(language)
            if not model_dir.exists():
                raise FileNotFoundError(
                    f"Vosk model folder not found: {model_dir}. "
                    "Download and unpack the model into this path."
                )
            if not any((model_dir / name).exists() for name in ("am", "graph", "conf")):
                raise FileNotFoundError(
                    f"Vosk model looks incomplete: {model_dir}. "
                    "Expected at least one of: am/, graph/, conf/."
                )
            model_path = str(Path(model_dir))
            model = await asyncio.to_thread(load_model, model_path)
        except Exception as exc:  # noqa: BLE001 - shown to the user, app keeps running
            log.exception("Failed to load Vosk model for %s", language)
            self.listening_label.setText(f"Voice error: {exc}")
            return

        if self.recognizer is not None:
            self.recognizer.stop()
        self.recognizer = VoiceRecognizer(model, self.config.sample_rate, parent=self)
        self.recognizer.partial_result.connect(self._on_voice_partial)
        self.recognizer.final_result.connect(self._on_voice_final)
        self.recognizer.error.connect(self._on_voice_error)
        self.recognizer.listening_changed.connect(self._on_listening_changed)
        self._recognizer_language = language
        self.recognizer.start()

    def _stop_recognizer(self) -> None:
        if self.recognizer is not None:
            self.recognizer.stop()

    def _poll_recognizer(self) -> None:
        if self.recognizer is not None:
            self.recognizer.poll()
        self._refresh_running_status()

    def _on_voice_partial(self, text: str) -> None:
        self.recognized_label.setText(f"«{text}…»")

    def _on_voice_final(self, text: str) -> None:
        self.recognized_label.setText(f"«{text}»")
        self._append_console(f'VOICE "{text}"')
        script = self.interpreter.parse_script(text, source="voice")
        command = script[0] if len(script) == 1 else None
        if self.mode == OperatingMode.VOICE:
            if self.interpreter.is_autonomous_request(text):
                self._append_console("CMD voice mode-switch=autonomous")
                self.set_mode(OperatingMode.AUTONOMOUS)
                return
            if len(script) > 1:
                self._append_console(f"CMD voice-script steps={len(script)}")
                if self._voice_script_task is not None and not self._voice_script_task.done():
                    self._voice_script_task.cancel()
                self._voice_script_task = asyncio.ensure_future(self._run_voice_script(script))
                return
            if command is not None:
                command = self._apply_voice_default_duration(command)
                self._append_console(
                    f"CMD voice action={command.action.value} speed={command.speed} "
                    f"seconds={command.seconds}"
                )
                self._submit_command_task(command)
        elif command is not None and command.action is Action.STOP:
            # Hands-free safety net: a spoken "stop" preempts autonomous/
            # line-following/color-reaction behaviors even outside Voice mode.
            self._append_console("CMD voice action=stop (preempt)")
            self._submit_command_task(command)

    async def _run_voice_script(self, commands: list[MotionCommand]) -> None:
        for index, command in enumerate(commands, start=1):
            command = self._apply_voice_default_duration(command)
            if self.watchdog.halted:
                self._append_console("CMD voice-script halted by safety watchdog")
                return
            self._append_console(
                f"CMD voice-script step={index}/{len(commands)} action={command.action.value} "
                f"speed={command.speed} seconds={command.seconds}"
            )
            await self._submit_command(command)
            if command.action is Action.STOP:
                return
            if command.action is Action.WAIT:
                await asyncio.sleep(
                    command.seconds
                    if command.seconds is not None
                    else self.config.voice_default_seconds
                )
                continue
            await asyncio.sleep(
                command.seconds if command.seconds is not None else self.config.voice_default_seconds
            )

    def _apply_voice_default_duration(self, command: MotionCommand) -> MotionCommand:
        if command.source != "voice":
            return command
        if command.seconds is not None:
            return command
        if command.action in {Action.LEFT, Action.RIGHT}:
            return replace(
                command,
                seconds=self.config.voice_default_turn_seconds * self.turn_friction_coeff,
            )
        if command.action in {Action.FORWARD, Action.BACKWARD, Action.WAIT}:
            return replace(command, seconds=self.config.voice_default_seconds)
        return command

    def _voice_obstacle_avoidance_command(self, reading: SensorReading) -> MotionCommand | None:
        s1, s2 = reading.s1, reading.s2
        if s1 is None and s2 is None:
            return None

        left_blocked = self._is_voice_sensor_blocked(s1)
        right_blocked = self._is_voice_sensor_blocked(s2)
        if not (left_blocked or right_blocked):
            return None

        if left_blocked and right_blocked:
            action = Action.BACKWARD
        elif left_blocked:
            action = Action.RIGHT
        else:
            action = Action.LEFT

        return MotionCommand(
            action=action,
            source="voice_avoid",
            speed=self.speed,
            seconds=self.config.voice_default_turn_seconds * self.turn_friction_coeff,
        )

    @staticmethod
    def _is_voice_sensor_blocked(value: int | None) -> bool:
        if value is None:
            return False
        if value in {0, 1}:
            return value == 0
        return value <= _VOICE_OBSTACLE_DISTANCE_CM

    def _on_voice_error(self, message: str) -> None:
        self.listening_label.setText(f"Voice error: {message}")

    def _on_listening_changed(self, listening: bool) -> None:
        self.listening_label.setText("Listening…" if listening else "Not listening")

    # ------------------------------------------------------------------ #
    # AI programming
    # ------------------------------------------------------------------ #
    def _on_ai_run_clicked(self) -> None:
        instruction = self.ai_instruction.text().strip()
        if not instruction:
            return
        if self._ai_task is not None and not self._ai_task.done():
            return
        self._ai_task = asyncio.ensure_future(self._run_ai_plan(instruction))

    async def _run_ai_plan(self, instruction: str) -> None:
        self.ai_status_label.setText("Thinking…")
        self.ai_run_button.setEnabled(False)
        try:
            plan = await self.planner.plan(instruction)
        except AIPlannerUnavailable as exc:
            self.ai_status_label.setText(str(exc))
            return
        except Exception as exc:  # noqa: BLE001 - network/API errors shown, not fatal
            log.exception("AI planning failed")
            self.ai_status_label.setText(f"Error: {exc}")
            return
        finally:
            self.ai_run_button.setEnabled(True)

        if not plan:
            self.ai_status_label.setText("No valid actions were produced.")
            return

        self.ai_status_label.setText(f"Running {len(plan)} step(s)…")
        for index, command in enumerate(plan, start=1):
            if self.watchdog.halted:
                self.ai_status_label.setText("Stopped (safety watchdog halted).")
                return
            self._append_console(
                f"CMD ai step={index}/{len(plan)} action={command.action.value} "
                f"speed={command.speed} seconds={command.seconds}"
            )
            await self._submit_command(command)
            self.ai_status_label.setText(f"Step {index}/{len(plan)}: {command.action.value}")
            if command.seconds:
                await asyncio.sleep(command.seconds)
        self.ai_status_label.setText("Done.")

    # ------------------------------------------------------------------ #
    # Safety
    # ------------------------------------------------------------------ #
    def _on_emergency_clicked(self) -> None:
        self._append_console("CMD emergency-stop")
        asyncio.ensure_future(self.watchdog.emergency_stop())

    def _on_resume_clicked(self) -> None:
        if not self.watchdog.resume():
            self.statusBar().showMessage("Cannot resume: robot is not connected.")
            self._append_console("CMD resume failed (not connected)")
        else:
            self._append_console("CMD resume ok")

    def _refresh_safety_ui(self) -> None:
        if self.watchdog.emergency:
            self.statusBar().showMessage("EMERGENCY STOP engaged. Press Resume to continue.")
        elif self.watchdog.needs_resume:
            self.statusBar().showMessage("Link was lost. Reconnect, then press Resume.")
        self.resume_button.setEnabled(self.watchdog.halted and self.link.is_connected)

    def _on_link_io(self, message: str) -> None:
        self._append_console(message)

    def _append_console(self, message: str) -> None:
        timestamp = datetime.now().strftime("%H:%M:%S")
        self.dev_console.append(f"[{timestamp}] {message}")

    # ------------------------------------------------------------------ #
    # Keyboard shortcuts
    # ------------------------------------------------------------------ #
    def _handle_control_key_press(self, event: QKeyEvent) -> bool:
        if event.isAutoRepeat():
            event.accept()
            return True

        key = event.key()
        if key in _STOP_KEYS:
            self._submit_command_task(
                MotionCommand(action=Action.STOP, source="keyboard", speed=self.speed)
            )
            event.accept()
            return True

        if self.mode == OperatingMode.MANUAL:
            action = _KEYBOARD_ACTIONS.get(key)
            if action is not None:
                self._start_keyboard_hold(action)
                event.accept()
                return True

        return False

    def _handle_control_key_release(self, event: QKeyEvent) -> bool:
        if event.isAutoRepeat():
            event.accept()
            return True

        if self.mode == OperatingMode.MANUAL:
            action = _KEYBOARD_ACTIONS.get(event.key())
            if action is not None and self._held_key_action is action:
                self._stop_keyboard_hold(send_stop=True)
                event.accept()
                return True

        return False

    def eventFilter(self, watched: object, event: QEvent) -> bool:  # noqa: N802 - Qt override signature
        # Capture driving keys before focused widgets (spinboxes/inputs) consume
        # them for value navigation in MANUAL mode.
        if event.type() == QEvent.Type.KeyPress and isinstance(event, QKeyEvent):
            if self._handle_control_key_press(event):
                return True
        elif event.type() == QEvent.Type.KeyRelease and isinstance(event, QKeyEvent):
            if self._handle_control_key_release(event):
                return True
        return super().eventFilter(watched, event)

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802 - Qt override signature
        if self._handle_control_key_press(event):
            return
        super().keyPressEvent(event)

    def keyReleaseEvent(self, event: QKeyEvent) -> None:  # noqa: N802 - Qt override signature
        if self._handle_control_key_release(event):
            return
        super().keyReleaseEvent(event)

    # ------------------------------------------------------------------ #
    # Shutdown
    # ------------------------------------------------------------------ #
    def closeEvent(self, event) -> None:  # noqa: N802 - Qt override signature
        self._stop_keyboard_hold(send_stop=False)
        self._stop_recognizer()
        app = QApplication.instance()
        if app is not None:
            app.removeEventFilter(self)
        if self.link.is_connected:
            asyncio.ensure_future(self.link.disconnect())
        super().closeEvent(event)
