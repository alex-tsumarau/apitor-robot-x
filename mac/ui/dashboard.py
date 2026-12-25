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
    QScrollArea,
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
from core.gamepad import GamepadController
from core.types import (
    MODE_REQUIRES_INTERNET,
    SUPPORTING_ACTIONS,
    SUPPORTING_MOVES,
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
from ui.gamepad_dialog import GamepadDialog

log = logging.getLogger(__name__)

_MODE_LABELS_I18N: dict[str, dict[OperatingMode, str]] = {
    "en": {
        OperatingMode.VOICE: "Voice control",
        OperatingMode.AUTONOMOUS: "Autonomous driving",
        OperatingMode.LINE_FOLLOWING: "Line following",
        OperatingMode.COLOR_REACTION: "Color reaction",
        OperatingMode.AI_PROGRAMMING: "AI programming",
        OperatingMode.MANUAL: "Manual",
    },
    "de": {
        OperatingMode.VOICE: "Sprachsteuerung",
        OperatingMode.AUTONOMOUS: "Autonomes Fahren",
        OperatingMode.LINE_FOLLOWING: "Linienverfolgung",
        OperatingMode.COLOR_REACTION: "Farbreaktion",
        OperatingMode.AI_PROGRAMMING: "AI-Programmierung",
        OperatingMode.MANUAL: "Manuell",
    },
    "ru": {
        OperatingMode.VOICE: "Голосовое управление",
        OperatingMode.AUTONOMOUS: "Автономное движение",
        OperatingMode.LINE_FOLLOWING: "Следование по линии",
        OperatingMode.COLOR_REACTION: "Реакция на цвет",
        OperatingMode.AI_PROGRAMMING: "AI-программирование",
        OperatingMode.MANUAL: "Ручной режим",
    },
}

_STATE_LABELS_I18N: dict[str, dict[ConnectionState, str]] = {
    "en": {
        ConnectionState.DISCONNECTED: "Disconnected",
        ConnectionState.SCANNING: "Scanning…",
        ConnectionState.CONNECTING: "Connecting…",
        ConnectionState.CONNECTED: "Connected",
        ConnectionState.ERROR: "Error",
    },
    "de": {
        ConnectionState.DISCONNECTED: "Getrennt",
        ConnectionState.SCANNING: "Suche…",
        ConnectionState.CONNECTING: "Verbinde…",
        ConnectionState.CONNECTED: "Verbunden",
        ConnectionState.ERROR: "Fehler",
    },
    "ru": {
        ConnectionState.DISCONNECTED: "Отключено",
        ConnectionState.SCANNING: "Сканирование…",
        ConnectionState.CONNECTING: "Подключение…",
        ConnectionState.CONNECTED: "Подключено",
        ConnectionState.ERROR: "Ошибка",
    },
}

_UI_LABELS: dict[str, dict[str, str]] = {
    "en": {
        "window_title": "Robot X Studio",
        "title": "Robot X Studio",
        "ui_lang": "UI",
        "connect": "Connect",
        "disconnect": "Disconnect",
        "run_action_idle": "🤖 Action: idle",
        "run_action": "🤖 Action",
        "run_motors": "⚙️ Motors",
        "run_speed": "🚀 Speed",
        "run_duration": "⏱ Duration",
        "run_remaining": "⌛ Left",
        "sensors": "Sensors",
        "sensor_left": "🧭 S1 Left",
        "sensor_right": "🧭 S2 Right",
        "sensor_color": "🎨 Color",
        "sensor_s1_short": "🧭 S1",
        "sensor_s2_short": "🧭 S2",
        "sensor_col_short": "🎨 COL",
        "mode": "Operating mode",
        "mode_offline": "Offline",
        "mode_online": "Requires internet",
        "avoid_front": "Avoid front obstacles in all modes",
        "motor_speed": "Motor speed",
        "turn_friction": "Turn friction coeff",
        "invert_on": "Invert Drive: ON",
        "invert_off": "Invert Drive: OFF",
        "voice": "Voice control",
        "voice_lang": "Language:",
        "voice_not_listening": "Not listening",
        "voice_listening": "Listening…",
        "voice_default_duration": "Default move duration (s):",
        "manual": "Manual control",
        "manual_forward": "▲ Forward",
        "manual_backward": "▼ Backward",
        "manual_left": "◀ Left",
        "manual_right": "▶ Right",
        "manual_stop": "STOP",
        "manual_hint": "Keyboard: ↑ ↓ ← → or W A S D (hold to move), Space/Esc = STOP",
        "ai": "AI programming (requires internet)",
        "ai_placeholder": "e.g. 'drive forward for two seconds, then turn right'",
        "ai_run": "Run",
        "resume": "Resume",
        "emergency": "EMERGENCY STOP",
        "console": "Developer console",
        "console_clear": "Clear",
        "console_show": "Console ▸",
        "console_hide": "Console ▾",
        "mode_status": "Mode",
        "gamepad": "Gamepad bindings",
        "gamepad_enable": "Enable gamepad",
        "gamepad_none": "No gamepad",
        "gamepad_disabled": "Disabled: enable gamepad",
        "gamepad_paused": "Paused: close bindings / activate app",
        "gamepad_unbound": "No bindings",
        "gamepad_mode": "Select Manual or Voice",
        "gamepad_release": "Release assigned controls",
        "gamepad_connect": "Connect robot",
        "gamepad_emergency": "Emergency stop: press Resume",
        "gamepad_resume": "Press Resume",
        "gamepad_zero": "Speed is 0",
        "gamepad_ready": "Ready",
        "gamepad_error": "Input error",
        "supporting_motor": "Arm",
        "supporting_forward": "Forward",
        "supporting_backward": "Backward",
        "supporting_stop": "Stop arm",
        "supporting_reverse": "Reverse direction",
        "supporting_stopped": "Stopped",
        "supporting_hint": "Hold a direction button to run; release stops only this motor.",
        "supporting_unavailable": "Port is used by a drive wheel; change motor_profile.supporting_motor",
    },
    "de": {
        "window_title": "Robot X Studio",
        "title": "Robot X Studio",
        "ui_lang": "UI",
        "connect": "Verbinden",
        "disconnect": "Trennen",
        "run_action_idle": "🤖 Aktion: inaktiv",
        "run_action": "🤖 Aktion",
        "run_motors": "⚙️ Motoren",
        "run_speed": "🚀 Tempo",
        "run_duration": "⏱ Dauer",
        "run_remaining": "⌛ Rest",
        "sensors": "Sensoren",
        "sensor_left": "🧭 S1 Links",
        "sensor_right": "🧭 S2 Rechts",
        "sensor_color": "🎨 Farbe",
        "sensor_s1_short": "🧭 S1",
        "sensor_s2_short": "🧭 S2",
        "sensor_col_short": "🎨 FARBE",
        "mode": "Betriebsmodus",
        "mode_offline": "Offline",
        "mode_online": "Internet erforderlich",
        "avoid_front": "Front-Hindernisse in allen Modi vermeiden",
        "motor_speed": "Motorgeschwindigkeit",
        "turn_friction": "Drehreibungsfaktor",
        "invert_on": "Antrieb invertieren: EIN",
        "invert_off": "Antrieb invertieren: AUS",
        "voice": "Sprachsteuerung",
        "voice_lang": "Sprache:",
        "voice_not_listening": "Nicht zuhören",
        "voice_listening": "Höre zu…",
        "voice_default_duration": "Standard-Fahrdauer (s):",
        "manual": "Manuelle Steuerung",
        "manual_forward": "▲ Vorwärts",
        "manual_backward": "▼ Rückwärts",
        "manual_left": "◀ Links",
        "manual_right": "▶ Rechts",
        "manual_stop": "STOPP",
        "manual_hint": "Tastatur: ↑ ↓ ← → oder W A S D (halten), Leertaste/Esc = STOPP",
        "ai": "AI-Programmierung (Internet erforderlich)",
        "ai_placeholder": "z. B. 'fahre zwei Sekunden vorwärts und dann rechts'",
        "ai_run": "Start",
        "resume": "Fortsetzen",
        "emergency": "NOT-STOPP",
        "console": "Entwicklerkonsole",
        "console_clear": "Leeren",
        "console_show": "Konsole ▸",
        "console_hide": "Konsole ▾",
        "mode_status": "Modus",
        "gamepad": "Gamepad-Belegung",
        "gamepad_enable": "Gamepad aktivieren",
        "gamepad_none": "Kein Gamepad",
        "gamepad_disabled": "Deaktiviert: Gamepad aktivieren",
        "gamepad_paused": "Pausiert: Belegung schließen / App aktivieren",
        "gamepad_unbound": "Keine Belegung",
        "gamepad_mode": "Manuell oder Sprachsteuerung wählen",
        "gamepad_release": "Belegte Eingänge loslassen",
        "gamepad_connect": "Roboter verbinden",
        "gamepad_emergency": "Not-Stopp: Fortsetzen drücken",
        "gamepad_resume": "Fortsetzen drücken",
        "gamepad_zero": "Tempo ist 0",
        "gamepad_ready": "Bereit",
        "gamepad_error": "Eingabefehler",
        "supporting_motor": "Arm",
        "supporting_forward": "Vorwärts",
        "supporting_backward": "Rückwärts",
        "supporting_stop": "Arm stoppen",
        "supporting_reverse": "Richtung umkehren",
        "supporting_stopped": "Gestoppt",
        "supporting_hint": "Richtungstaste halten; Loslassen stoppt nur diesen Motor.",
        "supporting_unavailable": "Anschluss wird vom Antrieb genutzt; motor_profile.supporting_motor ändern",
    },
    "ru": {
        "window_title": "Robot X Studio",
        "title": "Robot X Studio",
        "ui_lang": "UI",
        "connect": "Подключить",
        "disconnect": "Отключить",
        "run_action_idle": "🤖 Действие: ожидание",
        "run_action": "🤖 Действие",
        "run_motors": "⚙️ Моторы",
        "run_speed": "🚀 Скорость",
        "run_duration": "⏱ Длительность",
        "run_remaining": "⌛ Осталось",
        "sensors": "Сенсоры",
        "sensor_left": "🧭 S1 Левый",
        "sensor_right": "🧭 S2 Правый",
        "sensor_color": "🎨 Цвет",
        "sensor_s1_short": "🧭 S1",
        "sensor_s2_short": "🧭 S2",
        "sensor_col_short": "🎨 ЦВЕТ",
        "mode": "Режим работы",
        "mode_offline": "Офлайн",
        "mode_online": "Нужен интернет",
        "avoid_front": "Избегать препятствий спереди во всех режимах",
        "motor_speed": "Скорость моторов",
        "turn_friction": "Коэф. поворота",
        "invert_on": "Инверсия движения: ВКЛ",
        "invert_off": "Инверсия движения: ВЫКЛ",
        "voice": "Голосовое управление",
        "voice_lang": "Язык:",
        "voice_not_listening": "Не слушает",
        "voice_listening": "Слушает…",
        "voice_default_duration": "Длительность по умолчанию (с):",
        "manual": "Ручное управление",
        "manual_forward": "▲ Вперёд",
        "manual_backward": "▼ Назад",
        "manual_left": "◀ Влево",
        "manual_right": "▶ Вправо",
        "manual_stop": "СТОП",
        "manual_hint": "Клавиатура: ↑ ↓ ← → или W A S D (удерживать), Пробел/Esc = СТОП",
        "ai": "AI-программирование (нужен интернет)",
        "ai_placeholder": "напр. 'вперёд 2 секунды, потом направо'",
        "ai_run": "Старт",
        "resume": "Продолжить",
        "emergency": "АВАРИЙНЫЙ СТОП",
        "console": "Консоль разработчика",
        "console_clear": "Очистить",
        "console_show": "Консоль ▸",
        "console_hide": "Консоль ▾",
        "mode_status": "Режим",
        "gamepad": "Настройка геймпада",
        "gamepad_enable": "Включить геймпад",
        "gamepad_none": "Нет геймпада",
        "gamepad_disabled": "Отключён: включите геймпад",
        "gamepad_paused": "Пауза: закройте настройки / активируйте приложение",
        "gamepad_unbound": "Нет назначенных действий",
        "gamepad_mode": "Выберите ручной или голосовой режим",
        "gamepad_release": "Отпустите назначенные входы",
        "gamepad_connect": "Подключите робота",
        "gamepad_emergency": "Аварийный стоп: нажмите Продолжить",
        "gamepad_resume": "Нажмите Продолжить",
        "gamepad_zero": "Скорость равна 0",
        "gamepad_ready": "Готов",
        "gamepad_error": "Ошибка ввода",
        "supporting_motor": "Манипулятор",
        "supporting_forward": "Вперёд",
        "supporting_backward": "Назад",
        "supporting_stop": "Остановить манипулятор",
        "supporting_reverse": "Обратное направление",
        "supporting_stopped": "Остановлен",
        "supporting_hint": "Удерживайте кнопку направления; отпускание останавливает только этот мотор.",
        "supporting_unavailable": "Порт занят приводом; измените motor_profile.supporting_motor",
    },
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
        self.ui_language = (
            config.ui_language if getattr(config, "ui_language", "en") in _UI_LABELS else "en"
        )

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
        self._held_gamepad_action: Action | None = None
        self._held_gamepad_task: asyncio.Task | None = None
        self._supporting_hold_action: Action | None = None
        self._supporting_hold_task: asyncio.Task | None = None
        self._supporting_hold_source: str | None = None
        self._supporting_active_command: MotionCommand | None = None
        self._supporting_started_at: float | None = None
        self._supporting_error = ""
        self._closing = False
        self._shutdown_task: asyncio.Task | None = None
        self._shutdown_complete = False
        self._gamepad_dialog: GamepadDialog | None = None
        self._gamepad_command_error = ""
        self._application_active = True
        self.gamepad = GamepadController(config.gamepad_bindings, config.max_speed, self)
        self._active_command: MotionCommand | None = None
        self._active_started_at: float | None = None
        self._active_duration_s: float | None = None
        self.speed = config.default_speed
        self.supporting_speed = max(0, min(config.max_speed, config.supporting_speed))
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
        self.gamepad.movement_changed.connect(self._on_gamepad_movement)
        self.gamepad.supporting_changed.connect(self._on_gamepad_supporting)
        self.gamepad.action_requested.connect(self._on_gamepad_action)
        self.gamepad.selected_changed.connect(self._on_gamepad_selected)
        self.gamepad.input_changed.connect(self._on_gamepad_input)
        self.gamepad.bindings_changed.connect(self._save_gamepad_settings)
        self.gamepad.error_changed.connect(self._on_gamepad_error)
        self.gamepad.set_enabled(config.gamepad_enabled)
        app = QApplication.instance()
        if app is not None:
            app.installEventFilter(self)
        self._append_console(
            f"Startup ({'simulation' if self.simulate else 'bluetooth'}) "
            f"mode={self._mode_label(start_mode)}"
        )

        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(100)
        self._poll_timer.timeout.connect(self._poll_recognizer)
        self._poll_timer.start()

        self.set_mode(start_mode)
        self._refresh_safety_ui()
        self._on_link_state(self.link.state, None)

    def _t(self, key: str) -> str:
        return _UI_LABELS.get(self.ui_language, _UI_LABELS["en"]).get(
            key, _UI_LABELS["en"].get(key, key)
        )

    def _mode_label(self, mode: OperatingMode) -> str:
        return _MODE_LABELS_I18N.get(self.ui_language, _MODE_LABELS_I18N["en"]).get(
            mode, _MODE_LABELS_I18N["en"][mode]
        )

    def _state_label(self, state: ConnectionState) -> str:
        return _STATE_LABELS_I18N.get(self.ui_language, _STATE_LABELS_I18N["en"]).get(
            state, _STATE_LABELS_I18N["en"][state]
        )

    def _on_ui_language_changed(self, _index: int) -> None:
        code = self.ui_lang_combo.currentData()
        if not isinstance(code, str) or code not in _UI_LABELS or code == self.ui_language:
            return
        self.ui_language = code
        self.config.ui_language = code
        try:
            self.config.save()
        except Exception as exc:  # noqa: BLE001
            log.warning("Failed to persist config: %s", exc)
        self._apply_ui_language()

    def _on_console_visibility_toggled(self, checked: bool) -> None:
        self.console_panel.setVisible(checked)

    def _apply_ui_language(self) -> None:
        self.setWindowTitle(self._t("window_title"))
        self.title_label.setText(f"<b>{self._t('title')}</b>")
        self.ui_lang_title_label.setText(self._t("ui_lang"))
        self.sensor_panel.setTitle(self._t("sensors"))
        self.left_sensor_title.setText(self._t("sensor_left"))
        self.right_sensor_title.setText(self._t("sensor_right"))
        self.color_sensor_title.setText(self._t("sensor_color"))
        self.top_sensor_left_label.setText(f"{self._t('sensor_s1_short')}: —")
        self.top_sensor_right_label.setText(f"{self._t('sensor_s2_short')}: —")
        self.top_sensor_color_label.setText(f"{self._t('sensor_col_short')}: —")
        self.mode_panel.setTitle(self._t("mode"))
        self.speed_panel.setTitle(self._t("motor_speed"))
        self.voice_panel.setTitle(self._t("voice"))
        self.manual_panel.setTitle(self._t("manual"))
        self.supporting_panel.setTitle(
            f"{self._t('supporting_motor')} (M{self.motors.supporting_motor_number})"
        )
        self.supporting_forward_button.setText(self._t("supporting_forward"))
        self.supporting_backward_button.setText(self._t("supporting_backward"))
        self.supporting_stop_button.setText(self._t("supporting_stop"))
        self.supporting_reverse_checkbox.setText(self._t("supporting_reverse"))
        self.supporting_hint_label.setText(self._t("supporting_hint"))
        self.ai_panel.setTitle(self._t("ai"))
        self.console_panel.setTitle(self._t("console"))
        self.mode_hint_label.setText(
            self._t("mode_online") if MODE_REQUIRES_INTERNET[self.mode] else self._t("mode_offline")
        )
        self.avoid_all_modes_checkbox.setText(self._t("avoid_front"))
        self.turn_friction_title_label.setText(self._t("turn_friction"))
        self.voice_language_title_label.setText(self._t("voice_lang"))
        self.listening_label.setText(self._t("voice_not_listening"))
        self.voice_default_seconds_title_label.setText(self._t("voice_default_duration"))
        self.manual_forward_button.setText(self._t("manual_forward"))
        self.manual_backward_button.setText(self._t("manual_backward"))
        self.manual_left_button.setText(self._t("manual_left"))
        self.manual_right_button.setText(self._t("manual_right"))
        self.manual_stop_button.setText(self._t("manual_stop"))
        self.keyboard_hint_label.setText(self._t("manual_hint"))
        self.gamepad_button.setText(self._t("gamepad"))
        self.gamepad_enabled_checkbox.setText(self._t("gamepad_enable"))
        self._on_gamepad_selected(self.gamepad.selected)
        self.ai_instruction.setPlaceholderText(self._t("ai_placeholder"))
        self.ai_run_button.setText(self._t("ai_run"))
        self.resume_button.setText(self._t("resume"))
        self.emergency_button.setText(self._t("emergency"))
        self.console_clear_button.setText(self._t("console_clear"))
        self.console_visibility_checkbox.setText(self._t("console"))
        self.connect_button.setText(
            self._t("disconnect") if self.link.state == ConnectionState.CONNECTED else self._t("connect")
        )
        self.status_label.setText(self._state_label(self.link.state))

        self.mode_combo.blockSignals(True)
        for i in range(self.mode_combo.count()):
            mode = self.mode_combo.itemData(i)
            if isinstance(mode, OperatingMode):
                self.mode_combo.setItemText(i, self._mode_label(mode))
        self.mode_combo.blockSignals(False)

        self.console_panel.setVisible(self.console_visibility_checkbox.isChecked())
        self._sync_invert_button_label()
        self._refresh_running_status()
        self._refresh_supporting_status()

    # ------------------------------------------------------------------ #
    # UI construction
    # ------------------------------------------------------------------ #
    def _build_ui(self) -> None:
        self.setWindowTitle(self._t("window_title"))
        self.resize(480, 640)

        central = QWidget(self)
        self.setCentralWidget(central)
        root = QVBoxLayout(central)

        root.addLayout(self._build_header())
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        content = QWidget()
        panels = QVBoxLayout(content)
        scroll.setWidget(content)
        root.addWidget(scroll, 1)
        self.sensor_panel = self._build_sensor_panel()
        self.sensor_panel.setVisible(False)
        self.mode_panel = self._build_mode_panel()
        panels.addWidget(self.mode_panel)
        self.speed_panel = self._build_speed_panel()
        panels.addWidget(self.speed_panel)
        self.voice_panel = self._build_voice_panel()
        panels.addWidget(self.voice_panel)
        self.manual_panel = self._build_manual_panel()
        panels.addWidget(self.manual_panel)
        self.supporting_panel = self._build_supporting_panel()
        panels.addWidget(self.supporting_panel)
        panels.addLayout(self._build_gamepad_panel())
        self.ai_panel = self._build_ai_panel()
        panels.addWidget(self.ai_panel)
        self.console_panel = self._build_console_panel()
        self.console_panel.setVisible(False)
        panels.addWidget(self.console_panel)
        root.addLayout(self._build_safety_panel())

        self.setStatusBar(QStatusBar(self))
        self.statusBar().showMessage("Ready.")
        self._apply_ui_language()

    def _build_header(self) -> QVBoxLayout:
        layout = QVBoxLayout()
        top_row = QHBoxLayout()
        self.title_label = QLabel(f"<b>{self._t('title')}</b>")
        self.title_label.setStyleSheet("font-size: 18px;")
        top_row.addWidget(self.title_label)
        top_row.addStretch(1)
        self.status_label = QLabel(self._state_label(self.link.state))
        top_row.addWidget(self.status_label)
        self.ui_lang_title_label = QLabel(self._t("ui_lang"))
        top_row.addWidget(self.ui_lang_title_label)
        self.ui_lang_combo = QComboBox()
        self.ui_lang_combo.addItem("EN", "en")
        self.ui_lang_combo.addItem("DE", "de")
        self.ui_lang_combo.addItem("RU", "ru")
        ui_idx = self.ui_lang_combo.findData(self.ui_language)
        if ui_idx >= 0:
            self.ui_lang_combo.setCurrentIndex(ui_idx)
        self.ui_lang_combo.currentIndexChanged.connect(self._on_ui_language_changed)
        top_row.addWidget(self.ui_lang_combo)
        self.connect_button = QPushButton(self._t("connect"))
        self.connect_button.clicked.connect(self._on_connect_clicked)
        top_row.addWidget(self.connect_button)
        self.console_visibility_checkbox = QCheckBox(self._t("console"))
        self.console_visibility_checkbox.setChecked(False)
        self.console_visibility_checkbox.toggled.connect(self._on_console_visibility_toggled)
        top_row.addWidget(self.console_visibility_checkbox)
        layout.addLayout(top_row)

        run_row = QHBoxLayout()
        self.run_action_label = QLabel(self._t("run_action_idle"))
        self.run_motors_label = QLabel(f"{self._t('run_motors')}: —")
        self.run_speed_label = QLabel(f"{self._t('run_speed')}: —")
        self.run_duration_label = QLabel(f"{self._t('run_duration')}: —")
        self.run_remaining_label = QLabel(f"{self._t('run_remaining')}: —")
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

        sensor_row = QHBoxLayout()
        self.top_sensor_left_label = QLabel("🧭 S1: —")
        self.top_sensor_right_label = QLabel("🧭 S2: —")
        self.top_sensor_color_label = QLabel("🎨 COL: —")
        for label in (
            self.top_sensor_left_label,
            self.top_sensor_right_label,
            self.top_sensor_color_label,
        ):
            label.setStyleSheet("font-size: 12px;")
            sensor_row.addWidget(label)
        sensor_row.addStretch(1)
        layout.addLayout(sensor_row)
        self._refresh_running_status()
        return layout

    def _build_sensor_panel(self) -> QGroupBox:
        box = QGroupBox(self._t("sensors"))
        layout = QHBoxLayout(box)
        self.left_sensor_title = QLabel(self._t("sensor_left"))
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

        self.right_sensor_title = QLabel(self._t("sensor_right"))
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

        self.color_sensor_title = QLabel(self._t("sensor_color"))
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
        box = QGroupBox(self._t("mode"))
        layout = QVBoxLayout(box)
        row = QHBoxLayout()
        self.mode_combo = QComboBox()
        for mode in OperatingMode:
            self.mode_combo.addItem(self._mode_label(mode), mode)
        self.mode_combo.currentIndexChanged.connect(self._on_mode_combo_changed)
        row.addWidget(self.mode_combo)
        self.mode_hint_label = QLabel(self._t("mode_offline"))
        row.addWidget(self.mode_hint_label)
        layout.addLayout(row)
        self.avoid_all_modes_checkbox = QCheckBox(self._t("avoid_front"))
        self.avoid_all_modes_checkbox.setChecked(self.avoid_obstacles_all_modes)
        self.avoid_all_modes_checkbox.toggled.connect(self._on_avoid_obstacles_all_modes_toggled)
        layout.addWidget(self.avoid_all_modes_checkbox)
        return box

    def _build_speed_panel(self) -> QGroupBox:
        box = QGroupBox(self._t("motor_speed"))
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
        self.turn_friction_title_label = QLabel(self._t("turn_friction"))
        friction_row.addWidget(self.turn_friction_title_label)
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
        box = QGroupBox(self._t("voice"))
        layout = QVBoxLayout(box)
        row = QHBoxLayout()
        self.voice_language_title_label = QLabel(self._t("voice_lang"))
        row.addWidget(self.voice_language_title_label)
        self.lang_combo = QComboBox()
        for lang in self.config.available_languages:
            self.lang_combo.addItem(lang.upper(), lang)
        idx = self.lang_combo.findData(self.config.language)
        if idx >= 0:
            self.lang_combo.setCurrentIndex(idx)
        self.lang_combo.currentIndexChanged.connect(self._on_language_changed)
        row.addWidget(self.lang_combo)
        self.listening_label = QLabel(self._t("voice_not_listening"))
        row.addWidget(self.listening_label)
        layout.addLayout(row)
        timing_row = QHBoxLayout()
        self.voice_default_seconds_title_label = QLabel(self._t("voice_default_duration"))
        timing_row.addWidget(self.voice_default_seconds_title_label)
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
        box = QGroupBox(self._t("manual"))
        grid = QGridLayout(box)
        self.manual_forward_button = QPushButton(self._t("manual_forward"))
        self.manual_backward_button = QPushButton(self._t("manual_backward"))
        self.manual_left_button = QPushButton(self._t("manual_left"))
        self.manual_right_button = QPushButton(self._t("manual_right"))
        self.manual_stop_button = QPushButton(self._t("manual_stop"))
        self.manual_forward_button.clicked.connect(lambda: self._submit_manual(Action.FORWARD))
        self.manual_backward_button.clicked.connect(lambda: self._submit_manual(Action.BACKWARD))
        self.manual_left_button.clicked.connect(lambda: self._submit_manual(Action.LEFT))
        self.manual_right_button.clicked.connect(lambda: self._submit_manual(Action.RIGHT))
        self.manual_stop_button.clicked.connect(lambda: self._submit_manual(Action.STOP))
        grid.addWidget(self.manual_forward_button, 0, 1)
        grid.addWidget(self.manual_left_button, 1, 0)
        grid.addWidget(self.manual_stop_button, 1, 1)
        grid.addWidget(self.manual_right_button, 1, 2)
        grid.addWidget(self.manual_backward_button, 2, 1)
        self.keyboard_hint_label = QLabel(self._t("manual_hint"))
        self.keyboard_hint_label.setWordWrap(True)
        grid.addWidget(self.keyboard_hint_label, 3, 0, 1, 3)
        return box

    def _build_ai_panel(self) -> QGroupBox:
        box = QGroupBox(self._t("ai"))
        layout = QVBoxLayout(box)
        self.ai_instruction = QLineEdit()
        self.ai_instruction.setPlaceholderText(self._t("ai_placeholder"))
        layout.addWidget(self.ai_instruction)
        row = QHBoxLayout()
        self.ai_run_button = QPushButton(self._t("ai_run"))
        self.ai_run_button.clicked.connect(self._on_ai_run_clicked)
        row.addWidget(self.ai_run_button)
        self.ai_status_label = QLabel("")
        row.addWidget(self.ai_status_label)
        layout.addLayout(row)
        return box

    def _build_supporting_panel(self) -> QGroupBox:
        box = QGroupBox(self._t("supporting_motor"))
        layout = QVBoxLayout(box)
        speed_row = QHBoxLayout()
        self.supporting_speed_slider = QSlider(Qt.Orientation.Horizontal)
        self.supporting_speed_slider.setRange(0, self.config.max_speed)
        self.supporting_speed_slider.setValue(self.supporting_speed)
        self.supporting_speed_slider.valueChanged.connect(self._on_supporting_speed_changed)
        speed_row.addWidget(self.supporting_speed_slider)
        self.supporting_speed_label = QLabel(f"{self.supporting_speed} / {self.config.max_speed}")
        speed_row.addWidget(self.supporting_speed_label)
        self.supporting_reverse_checkbox = QCheckBox(self._t("supporting_reverse"))
        self.supporting_reverse_checkbox.setChecked(self.motors.supporting_inverted)
        self.supporting_reverse_checkbox.toggled.connect(self._on_supporting_reverse)
        speed_row.addWidget(self.supporting_reverse_checkbox)
        layout.addLayout(speed_row)
        buttons = QHBoxLayout()
        self.supporting_forward_button = QPushButton(self._t("supporting_forward"))
        self.supporting_backward_button = QPushButton(self._t("supporting_backward"))
        for button, action in (
            (self.supporting_forward_button, Action.SUPPORTING_FORWARD),
            (self.supporting_backward_button, Action.SUPPORTING_BACKWARD),
        ):
            button.pressed.connect(lambda a=action: self._start_supporting_hold(a, "supporting_manual"))
            button.released.connect(lambda a=action: self._release_supporting_button(a))
            buttons.addWidget(button)
        self.supporting_stop_button = QPushButton(self._t("supporting_stop"))
        self.supporting_stop_button.clicked.connect(self._stop_supporting_clicked)
        buttons.addWidget(self.supporting_stop_button)
        layout.addLayout(buttons)
        self.supporting_hint_label = QLabel(self._t("supporting_hint"))
        self.supporting_hint_label.setWordWrap(True)
        layout.addWidget(self.supporting_hint_label)
        self.supporting_status_label = QLabel()
        self.supporting_status_label.setWordWrap(True)
        layout.addWidget(self.supporting_status_label)
        return box

    def _build_gamepad_panel(self) -> QHBoxLayout:
        row = QHBoxLayout()
        self.gamepad_enabled_checkbox = QCheckBox(self._t("gamepad_enable"))
        self.gamepad_enabled_checkbox.setChecked(self.config.gamepad_enabled)
        self.gamepad_enabled_checkbox.toggled.connect(self._on_gamepad_enabled)
        row.addWidget(self.gamepad_enabled_checkbox)
        self.gamepad_status_label = QLabel(self._t("gamepad_none"))
        self.gamepad_status_label.setWordWrap(True)
        row.addWidget(self.gamepad_status_label, 1)
        self.gamepad_button = QPushButton(self._t("gamepad"))
        self.gamepad_button.clicked.connect(self._open_gamepad_bindings)
        row.addWidget(self.gamepad_button)
        return row

    def _build_safety_panel(self) -> QHBoxLayout:
        layout = QHBoxLayout()
        self.resume_button = QPushButton(self._t("resume"))
        self.resume_button.clicked.connect(self._on_resume_clicked)
        layout.addWidget(self.resume_button)
        self.emergency_button = QPushButton(self._t("emergency"))
        self.emergency_button.setStyleSheet(
            "background-color: #c0392b; color: white; font-weight: bold; padding: 12px;"
        )
        self.emergency_button.clicked.connect(self._on_emergency_clicked)
        layout.addWidget(self.emergency_button, stretch=1)
        return layout

    def _build_console_panel(self) -> QGroupBox:
        box = QGroupBox(self._t("console"))
        layout = QVBoxLayout(box)
        self.dev_console = QTextEdit()
        self.dev_console.setReadOnly(True)
        self.dev_console.setMinimumHeight(90)
        self.dev_console.setMaximumHeight(120)
        self.dev_console.setPlaceholderText("Connection, motor, and command events will appear here.")
        self.dev_console.document().setMaximumBlockCount(400)
        layout.addWidget(self.dev_console)
        row = QHBoxLayout()
        row.addStretch(1)
        self.console_clear_button = QPushButton(self._t("console_clear"))
        self.console_clear_button.clicked.connect(self.dev_console.clear)
        row.addWidget(self.console_clear_button)
        layout.addLayout(row)
        return box

    # ------------------------------------------------------------------ #
    # Mode switching
    # ------------------------------------------------------------------ #
    def set_mode(self, mode: OperatingMode) -> None:
        if mode != self.mode:
            self._interrupt_all_motion()
            self._submit_command_task(MotionCommand(Action.STOP, "mode_change"))
        self.mode = mode
        idx = self.mode_combo.findData(mode)
        if idx >= 0 and self.mode_combo.currentIndex() != idx:
            self.mode_combo.blockSignals(True)
            self.mode_combo.setCurrentIndex(idx)
            self.mode_combo.blockSignals(False)

        needs_internet = MODE_REQUIRES_INTERNET[mode]
        self.mode_hint_label.setText(self._t("mode_online") if needs_internet else self._t("mode_offline"))
        manual_allowed = mode in {OperatingMode.MANUAL, OperatingMode.VOICE}
        self.manual_panel.setVisible(manual_allowed)
        self.supporting_panel.setVisible(manual_allowed)
        self.voice_panel.setVisible(True)
        self.ai_panel.setVisible(mode == OperatingMode.AI_PROGRAMMING)
        self.gamepad.set_motion_allowed(manual_allowed)

        if mode in _VOICE_ACTIVE_MODES:
            asyncio.ensure_future(self._ensure_recognizer_running())
        else:
            self._stop_recognizer()

        self.statusBar().showMessage(f"{self._t('mode_status')}: {self._mode_label(mode)}")
        self._refresh_gamepad_status()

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
        self.status_label.setText(self._state_label(state) + (f" ({detail})" if detail else ""))
        self.connect_button.setText(self._t("disconnect") if state == ConnectionState.CONNECTED else self._t("connect"))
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
        left_val = str(reading.s1) if reading.s1 is not None else "—"
        right_val = str(reading.s2) if reading.s2 is not None else "—"
        color_val = str(reading.color) if reading.color is not None else "—"
        self.top_sensor_left_label.setText(
            f"{self._t('sensor_s1_short')}: {self._distance_to_emoji(reading.s1)} {left_val}"
        )
        self.top_sensor_right_label.setText(
            f"{self._t('sensor_s2_short')}: {self._distance_to_emoji(reading.s2)} {right_val}"
        )
        self.top_sensor_color_label.setText(
            f"{self._t('sensor_col_short')}: {self._color_index_to_emoji(reading.color)} {color_val}"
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
    def _distance_to_emoji(value: int | None) -> str:
        if value is None:
            return "⚪"
        if value in {0, 1}:
            return "🔴" if value == 0 else "🟢"
        if value <= _VOICE_OBSTACLE_DISTANCE_CM:
            return "🔴"
        if value <= 10:
            return "🟠"
        return "🟢"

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

    @staticmethod
    def _color_index_to_emoji(value: int | None) -> str:
        color_map = {
            1: "🔴",
            2: "🟠",
            3: "🟡",
            4: "🟢",
            5: "🔵",
            6: "🟣",
            7: "⚪",
        }
        return color_map.get(value, "⚫")

    # ------------------------------------------------------------------ #
    # Speed
    # ------------------------------------------------------------------ #
    def _on_speed_changed(self, value: int) -> None:
        self.speed = value
        self.speed_label.setText(f"{value} / {self.config.max_speed}")
        self.interpreter.default_speed = value
        self.obstacle_behavior.speed = value
        self.line_behavior.speed = value
        self._refresh_gamepad_status()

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
        self.invert_button.setText(self._t("invert_on") if self.invert_drive else self._t("invert_off"))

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

    def _interrupt_all_motion(self) -> None:
        self._stop_keyboard_hold(send_stop=False)
        self._stop_supporting_hold(send_stop=False)
        self._cancel_gamepad_drive()
        self.gamepad.interrupt()
        try:
            current = asyncio.current_task()
        except RuntimeError:
            current = None
        for task in (self._ai_task, self._voice_script_task):
            if task is not None and task is not current and not task.done():
                task.cancel()

    async def _submit_command(self, command: MotionCommand) -> bool:
        if command.action not in {Action.STOP, Action.DRIVE_STOP, Action.SUPPORTING_STOP} and (
            self._closing or not self._application_active or self._gamepad_dialog is not None
        ):
            return False
        if command.action is Action.STOP:
            self._interrupt_all_motion()
        elif command.action is Action.SUPPORTING_STOP and command.source != "supporting_release":
            self._stop_supporting_hold(send_stop=False)
            self.gamepad.interrupt_supporting()
        elif command.action in SUPPORTING_MOVES:
            if command.source not in {"gamepad", "supporting_manual"}:
                self._stop_supporting_hold(send_stop=False)
                self.gamepad.interrupt_supporting()
        elif (
            command.action not in SUPPORTING_ACTIONS
            and command.source not in {"gamepad", "drive_release"}
            and self._held_gamepad_action is not None
        ):
            self._cancel_gamepad_drive()
        mapped = self._map_command_for_drive_orientation(command)
        if mapped.action is not command.action:
            self._append_console(
                f"CMD remap source={command.source} {command.action.value}->{mapped.action.value}"
            )
        sent = await self.watchdog.submit(mapped)
        if mapped.action in SUPPORTING_ACTIONS:
            self._track_supporting_command(mapped, sent=sent)
            return sent
        if sent and mapped.action is Action.STOP:
            self._supporting_active_command = None
            self._refresh_supporting_status()
        self._track_running_command(mapped, sent=sent)
        return sent

    def _submit_command_task(self, command: MotionCommand) -> None:
        asyncio.ensure_future(self._submit_command(command))

    def _track_running_command(self, command: MotionCommand, *, sent: bool) -> None:
        if not sent:
            return
        if command.action in {Action.STOP, Action.DRIVE_STOP}:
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
            self.run_action_label.setText(self._t("run_action_idle"))
            self.run_motors_label.setText(f"{self._t('run_motors')}: —")
            self.run_speed_label.setText(f"{self._t('run_speed')}: —")
            self.run_duration_label.setText(f"{self._t('run_duration')}: —")
            self.run_remaining_label.setText(f"{self._t('run_remaining')}: —")
            return

        self.run_action_label.setText(f"{self._t('run_action')}: {command.action.value}")
        self.run_motors_label.setText(f"{self._t('run_motors')}: {self._format_motor_targets(command.action)}")
        self.run_speed_label.setText(f"{self._t('run_speed')}: {command.speed}")

        duration = self._active_duration_s
        if duration is None:
            self.run_duration_label.setText(f"{self._t('run_duration')}: ∞")
            self.run_remaining_label.setText(f"{self._t('run_remaining')}: ∞")
            return

        self.run_duration_label.setText(f"{self._t('run_duration')}: {duration:.2f}s")
        started = self._active_started_at or time.monotonic()
        remaining = max(0.0, duration - (time.monotonic() - started))
        self.run_remaining_label.setText(f"{self._t('run_remaining')}: {remaining:.2f}s")

        if remaining <= 0.0 and command.action in {Action.FORWARD, Action.BACKWARD, Action.LEFT, Action.RIGHT}:
            self._active_command = None
            self._active_started_at = None
            self._active_duration_s = None
            self.run_action_label.setText(self._t("run_action_idle"))
            self.run_motors_label.setText(f"{self._t('run_motors')}: —")
            self.run_speed_label.setText(f"{self._t('run_speed')}: —")
            self.run_duration_label.setText(f"{self._t('run_duration')}: —")
            self.run_remaining_label.setText(f"{self._t('run_remaining')}: —")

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
                MotionCommand(action=Action.DRIVE_STOP, source="drive_release", speed=0)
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
        self._refresh_gamepad_status()
        self._refresh_supporting_status()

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
        self.listening_label.setText(self._t("voice_listening") if listening else self._t("voice_not_listening"))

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
        self.gamepad.interrupt()
        asyncio.ensure_future(self.watchdog.emergency_stop())

    def _on_resume_clicked(self) -> None:
        if not self.watchdog.resume():
            self.statusBar().showMessage("Cannot resume: robot is not connected.")
            self._append_console("CMD resume failed (not connected)")
        else:
            self._append_console("CMD resume ok")

    def _refresh_safety_ui(self) -> None:
        if self.watchdog.halted:
            self._interrupt_all_motion()
            self._active_command = None
            self._supporting_active_command = None
            self._refresh_running_status()
        if self.watchdog.emergency:
            self.statusBar().showMessage("EMERGENCY STOP engaged. Press Resume to continue.")
        elif self.watchdog.needs_resume:
            self.statusBar().showMessage("Link was lost. Reconnect, then press Resume.")
        self.resume_button.setEnabled(self.watchdog.halted and self.link.is_connected)
        self._refresh_gamepad_status()
        self._refresh_supporting_status()

    def _on_link_io(self, message: str) -> None:
        if message.startswith("RX sensor "):
            return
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

        if self.mode in {OperatingMode.MANUAL, OperatingMode.VOICE}:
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

        if self.mode in {OperatingMode.MANUAL, OperatingMode.VOICE}:
            action = _KEYBOARD_ACTIONS.get(event.key())
            if action is not None and self._held_key_action is action:
                self._stop_keyboard_hold(send_stop=True)
                event.accept()
                return True

        return False

    def eventFilter(self, watched: object, event: QEvent) -> bool:  # noqa: N802 - Qt override signature
        if event.type() in {QEvent.Type.ApplicationDeactivate, QEvent.Type.ApplicationActivate}:
            was_held = any((
                self._held_key_action, self._held_gamepad_action, self._supporting_hold_action,
                self._active_command, self._supporting_active_command,
            ))
            self._application_active = event.type() == QEvent.Type.ApplicationActivate
            if not self._application_active:
                self._interrupt_all_motion()
            self.gamepad.set_suspended(not self._application_active or self._gamepad_dialog is not None)
            if not self._application_active and was_held:
                self._submit_command_task(MotionCommand(Action.STOP, "focus_loss"))
        if self._gamepad_dialog is not None:
            return super().eventFilter(watched, event)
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
        if self._shutdown_task is not None:
            if not self._shutdown_complete:
                event.ignore()
                return
            super().closeEvent(event)
            return
        self._closing = True
        self._interrupt_all_motion()
        self.gamepad.close()
        self._poll_timer.stop()
        self._stop_recognizer()
        app = QApplication.instance()
        if app is not None:
            app.removeEventFilter(self)
        if self.link.is_connected:
            event.ignore()
            self._shutdown_task = asyncio.ensure_future(self._shutdown())
            return
        super().closeEvent(event)

    async def _shutdown(self) -> None:
        try:
            await self._submit_command(MotionCommand(Action.STOP, "shutdown"))
            await self.link.disconnect()
        except Exception:
            log.exception("Robot shutdown failed")
        finally:
            self._shutdown_complete = True
            self.close()

    # ------------------------------------------------------------------ #
    # Gamepad
    # ------------------------------------------------------------------ #
    def _on_gamepad_selected(self, device) -> None:
        self._refresh_gamepad_status()
        self.gamepad_status_label.setToolTip(device.guid if device else "")

    def _gamepad_status_text(self) -> str:
        if self._gamepad_command_error:
            return f"{self._t('gamepad_error')}: {self._gamepad_command_error}"
        state = self.gamepad.status
        if state == "error":
            return f"{self._t('gamepad_error')}: {self.gamepad._error}"
        if state in {"none", "disabled", "paused", "unbound"}:
            return self._t(f"gamepad_{state}")
        if not self.link.is_connected:
            return self._t("gamepad_connect")
        if self.watchdog.emergency:
            return self._t("gamepad_emergency")
        if self.watchdog.needs_resume:
            return self._t("gamepad_resume")
        if not self.gamepad.motion_allowed:
            return self._t("gamepad_mode")
        actions = set(self.gamepad.profile.values())
        drive_bound = bool(actions & {"forward", "backward", "left", "right"})
        supporting_bound = bool(actions & {action.value for action in SUPPORTING_MOVES})
        if supporting_bound and not self.motors.supporting_available and not drive_bound:
            return self._t("supporting_unavailable")
        drive_ready = drive_bound and self.speed > 0
        supporting_ready = (
            supporting_bound and self.motors.supporting_available and self.supporting_speed > 0
        )
        if (drive_bound or supporting_bound) and not (drive_ready or supporting_ready):
            return self._t("gamepad_zero")
        return self._t(f"gamepad_{state}")

    def _refresh_gamepad_status(self) -> None:
        status = self._gamepad_status_text()
        device = self.gamepad.selected
        self.gamepad_status_label.setText(f"{device.name}: {status}" if device else status)

    def _on_gamepad_input(self, control: str, pressed: bool) -> None:
        action = self.gamepad.profile.get(control)
        if pressed and action:
            self._append_console(
                f"GAMEPAD input={control} action={action} status={self._gamepad_status_text()}"
            )

    def _on_gamepad_error(self, error: str) -> None:
        if error:
            self._append_console(f"Gamepad error: {error}")
        self._refresh_gamepad_status()

    def _on_gamepad_enabled(self, enabled: bool) -> None:
        self.gamepad.set_enabled(enabled)
        self.config.gamepad_enabled = enabled
        self._save_gamepad_settings()
        self._refresh_gamepad_status()

    def _save_gamepad_settings(self) -> None:
        self.config.gamepad_bindings = self.gamepad.bindings
        try:
            self.config.save()
            if self._gamepad_dialog:
                self._gamepad_dialog.status_label.setText(self._gamepad_dialog.labels["saved"])
        except OSError as exc:
            self.statusBar().showMessage(f"Could not save gamepad settings: {exc}")
            if self._gamepad_dialog:
                self._gamepad_dialog.status_label.setText(
                    f"{self._gamepad_dialog.labels['save_error']}: {exc}"
                )

    def _open_gamepad_bindings(self) -> None:
        if self._gamepad_dialog is not None:
            self._gamepad_dialog.raise_()
            return
        self._stop_keyboard_hold(send_stop=False)
        self._stop_supporting_hold(send_stop=False)
        self._cancel_gamepad_drive()
        self.gamepad.set_suspended(True)
        self._submit_command_task(MotionCommand(Action.STOP, "gamepad_config"))
        self._gamepad_dialog = GamepadDialog(self.gamepad, self.ui_language, self)
        self._gamepad_dialog.enabled_checkbox.toggled.connect(self.gamepad_enabled_checkbox.setChecked)
        self._gamepad_dialog.finished.connect(self._close_gamepad_bindings)
        self._gamepad_dialog.show()

    def _close_gamepad_bindings(self, _result: int) -> None:
        dialog = self._gamepad_dialog
        self._gamepad_dialog = None
        if dialog is not None:
            dialog.deleteLater()
        self.gamepad.set_suspended(not self._application_active)
        self._refresh_gamepad_status()

    def _on_gamepad_action(self, action: str) -> None:
        if action == "stop":
            self._stop_keyboard_hold(send_stop=False)
            for task in (self._voice_script_task, self._ai_task):
                if task is not None and not task.done():
                    task.cancel()
            self._submit_command_task(MotionCommand(action=Action.STOP, source="gamepad"))
        elif action == "speed_up":
            self.speed_slider.setValue(self.speed + 1)
        elif action == "speed_down":
            self.speed_slider.setValue(self.speed - 1)
        elif action.startswith("speed:"):
            self.speed_slider.setValue(int(action.split(":", 1)[1]))
        elif action == "supporting_stop":
            self._stop_supporting_clicked()
        elif action == "supporting_speed_up":
            self.supporting_speed_slider.setValue(self.supporting_speed + 1)
        elif action == "supporting_speed_down":
            self.supporting_speed_slider.setValue(self.supporting_speed - 1)
        elif action.startswith("supporting_speed:"):
            self.supporting_speed_slider.setValue(int(action.split(":", 1)[1]))

    def _on_gamepad_movement(self, action: str | None) -> None:
        previous = self._held_gamepad_action
        self._held_gamepad_action = Action(action) if action else None
        if self._held_gamepad_task is not None:
            self._held_gamepad_task.cancel()
            self._held_gamepad_task = None
        if action is not None:
            self._gamepad_command_error = ""
            self._append_console(f"CMD gamepad action={action} speed={self.speed}")
            self._stop_keyboard_hold(send_stop=False)
            if self._voice_script_task is not None and not self._voice_script_task.done():
                self._voice_script_task.cancel()
            self._held_gamepad_task = asyncio.ensure_future(self._gamepad_hold_loop(Action(action)))
        elif previous is not None:
            self._submit_command_task(MotionCommand(action=Action.DRIVE_STOP, source="drive_release"))

    async def _gamepad_hold_loop(self, action: Action) -> None:
        try:
            while self._held_gamepad_action is action:
                if self.watchdog.halted or self.gamepad.suspended:
                    self.gamepad.interrupt()
                    return
                sent = await self._submit_command(
                    MotionCommand(action=action, source="gamepad", speed=self.speed)
                )
                if not sent:
                    reason = self._gamepad_status_text() if self.watchdog.halted else "command interval; retrying"
                    self._append_console(f"CMD gamepad not sent: {reason}")
                await asyncio.sleep(max(0.1, self.config.command_min_interval_s + 0.05))
        except asyncio.CancelledError:
            pass
        except Exception as exc:
            self.gamepad.interrupt()
            self._gamepad_command_error = str(exc)
            self._on_gamepad_error(str(exc))
        finally:
            if self._held_gamepad_task is asyncio.current_task():
                self._held_gamepad_task = None
                self._held_gamepad_action = None
                self.gamepad.interrupt_drive()

    def _cancel_gamepad_drive(self) -> None:
        self._held_gamepad_action = None
        if self._held_gamepad_task is not None:
            self._held_gamepad_task.cancel()
        self._held_gamepad_task = None
        self.gamepad.interrupt_drive()

    # ------------------------------------------------------------------ #
    # Supporting motor
    # ------------------------------------------------------------------ #
    def _on_supporting_speed_changed(self, speed: int) -> None:
        self.supporting_speed = speed
        self.config.supporting_speed = speed
        self.supporting_speed_label.setText(f"{speed} / {self.config.max_speed}")
        try:
            self.config.save()
        except OSError as exc:
            self.statusBar().showMessage(f"Could not save arm speed: {exc}")
        self._refresh_supporting_status()
        self._refresh_gamepad_status()

    def _on_supporting_reverse(self, checked: bool) -> None:
        self._stop_supporting_clicked()
        self.motors.supporting_inverted = checked
        self.config.motor_profile["flip_supporting"] = checked
        try:
            self.config.save()
        except OSError as exc:
            self.statusBar().showMessage(f"Could not save arm direction: {exc}")

    def _on_gamepad_supporting(self, action: str | None) -> None:
        if action:
            self._start_supporting_hold(Action(action), "gamepad")
        elif self._supporting_hold_source == "gamepad":
            self._stop_supporting_hold(send_stop=True)

    def _start_supporting_hold(self, action: Action, source: str) -> None:
        self._stop_supporting_hold(send_stop=False)
        if source != "gamepad":
            self.gamepad.interrupt_supporting()
        self._supporting_error = ""
        if (
            not self.motors.supporting_available or self.watchdog.halted
            or self.mode not in {OperatingMode.MANUAL, OperatingMode.VOICE}
            or self._closing or not self._application_active or self._gamepad_dialog is not None
        ):
            self.gamepad.interrupt_supporting()
            self._refresh_supporting_status()
            return
        self._supporting_hold_action = action
        self._supporting_hold_source = source
        self._append_console(f"CMD {source} action={action.value} speed={self.supporting_speed}")
        self._supporting_hold_task = asyncio.ensure_future(self._supporting_hold_loop(action, source))

    def _release_supporting_button(self, action: Action) -> None:
        if self._supporting_hold_source == "supporting_manual" and self._supporting_hold_action is action:
            self._stop_supporting_hold(send_stop=True)

    def _stop_supporting_hold(self, *, send_stop: bool) -> None:
        previous = self._supporting_hold_action
        self._supporting_hold_action = None
        self._supporting_hold_source = None
        if self._supporting_hold_task is not None:
            self._supporting_hold_task.cancel()
        self._supporting_hold_task = None
        if send_stop and previous is not None:
            self._submit_command_task(MotionCommand(Action.SUPPORTING_STOP, "supporting_release", speed=0))

    def _stop_supporting_clicked(self) -> None:
        self._stop_supporting_hold(send_stop=False)
        self.gamepad.interrupt_supporting()
        self._submit_command_task(MotionCommand(Action.SUPPORTING_STOP, "supporting_manual", speed=0))

    async def _supporting_hold_loop(self, action: Action, source: str) -> None:
        try:
            while self._supporting_hold_action is action and self._supporting_hold_source == source:
                if self.watchdog.halted or (source == "gamepad" and self.gamepad.suspended):
                    return
                await self._submit_command(MotionCommand(action, source, speed=self.supporting_speed))
                await asyncio.sleep(max(0.1, self.config.command_min_interval_s + 0.05))
        except asyncio.CancelledError:
            pass
        except Exception as exc:
            self._supporting_error = str(exc)
            self._submit_command_task(MotionCommand(Action.SUPPORTING_STOP, "supporting_release", speed=0))
        finally:
            if self._supporting_hold_task is asyncio.current_task():
                self._supporting_hold_action = None
                self._supporting_hold_source = None
                self._supporting_hold_task = None
                self.gamepad.interrupt_supporting()
                self._refresh_supporting_status()

    def _track_supporting_command(self, command: MotionCommand, *, sent: bool) -> None:
        if sent:
            self._supporting_active_command = command if command.action in SUPPORTING_MOVES else None
            self._supporting_started_at = time.monotonic()
            self._refresh_supporting_status()

    def _refresh_supporting_status(self) -> None:
        available = self.motors.supporting_available and not self._closing
        enabled = (
            available and not self.watchdog.halted and self._application_active
            and self.mode in {OperatingMode.MANUAL, OperatingMode.VOICE}
            and self._gamepad_dialog is None
        )
        self.supporting_forward_button.setEnabled(enabled)
        self.supporting_backward_button.setEnabled(enabled)
        self.supporting_stop_button.setEnabled(available and self.link.is_connected)
        self.supporting_speed_slider.setEnabled(available)
        self.supporting_reverse_checkbox.setEnabled(available)
        if not self.motors.supporting_available:
            status = self._t("supporting_unavailable")
        elif self._supporting_error:
            status = self._supporting_error
        elif not self.link.is_connected:
            status = self._t("gamepad_connect")
        elif self.watchdog.emergency:
            status = self._t("gamepad_emergency")
        elif self.watchdog.needs_resume:
            status = self._t("gamepad_resume")
        elif self.supporting_speed == 0:
            status = self._t("gamepad_zero")
        else:
            command = self._supporting_active_command
            if command is not None:
                duration = min(
                    self.config.max_move_seconds,
                    command.seconds if command.seconds is not None else self.config.max_move_seconds,
                )
                if time.monotonic() - (self._supporting_started_at or 0) >= duration:
                    self._supporting_active_command = None
                    command = None
            status = (
                f"{self._t(command.action.value)} | {self._t('run_speed')}: {command.speed}"
                if command else self._t("supporting_stopped")
            )
        self.supporting_status_label.setText(status)
