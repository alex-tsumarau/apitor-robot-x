"""Live gamepad binding view. Editing never drives the robot."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QHBoxLayout, QLabel, QPushButton,
    QScrollArea, QVBoxLayout, QWidget,
)

from core.gamepad import GamepadController

_LABELS = {
    "en": {
        "title": "Gamepad bindings", "controller": "Controller", "none": "No gamepad connected",
        "hint": "Connect the EasySMX USB receiver and turn on the controller. Click an input, "
                "then choose an action. Or press Learn input and use a button, stick or D-pad. "
                "Bindings save automatically. Robot driving is paused while this view is open.",
        "enable": "Enable gamepad (driving starts only after closing this view)",
        "learn": "Learn input", "listening": "Press a button or move a stick / D-pad...",
        "unbound": "Unbound", "forward": "Forward", "backward": "Backward", "left": "Left",
        "right": "Right", "stop": "Stop", "speed_up": "Speed +", "speed_down": "Speed -",
        "speed": "Set speed", "clear": "Clear bindings", "close": "Close",
        "supporting_forward": "Arm forward",
        "supporting_backward": "Arm backward",
        "supporting_stop": "Arm stop",
        "supporting_speed_up": "Arm speed +",
        "supporting_speed_down": "Arm speed -",
        "supporting_speed": "Set arm speed",
        "button": "Button", "axis": "Axis", "hat": "D-pad", "up": "Up", "down": "Down",
        "saved": "Bindings saved", "save_error": "Could not save bindings",
    },
    "de": {
        "title": "Gamepad-Belegung", "controller": "Controller", "none": "Kein Gamepad verbunden",
        "hint": "EasySMX-USB-Empfänger anschließen und Controller einschalten. Eingang anklicken "
                "und Aktion auswählen. Oder Eingang erkennen und Taste, Stick oder Steuerkreuz "
                "betätigen. Die Belegung wird automatisch gespeichert. Fahren ist hier pausiert.",
        "enable": "Gamepad aktivieren (Fahren erst nach Schließen dieser Ansicht)",
        "learn": "Eingang erkennen", "listening": "Taste, Stick oder Steuerkreuz betätigen...",
        "unbound": "Nicht belegt", "forward": "Vorwärts", "backward": "Rückwärts", "left": "Links",
        "right": "Rechts", "stop": "Stopp", "speed_up": "Tempo +", "speed_down": "Tempo -",
        "speed": "Tempo setzen", "clear": "Belegung löschen", "close": "Schließen",
        "supporting_forward": "Arm vorwärts",
        "supporting_backward": "Arm rückwärts",
        "supporting_stop": "Arm stoppen",
        "supporting_speed_up": "Arm Tempo +",
        "supporting_speed_down": "Arm Tempo -",
        "supporting_speed": "Arm Tempo setzen",
        "button": "Taste", "axis": "Achse", "hat": "Steuerkreuz", "up": "Oben", "down": "Unten",
        "saved": "Belegung gespeichert", "save_error": "Belegung konnte nicht gespeichert werden",
    },
    "ru": {
        "title": "Настройка геймпада", "controller": "Контроллер", "none": "Геймпад не подключён",
        "hint": "Подключите USB-приёмник EasySMX и включите контроллер. Нажмите на вход и "
                "выберите действие. Или нажмите Определить вход и используйте кнопку, стик или "
                "крестовину. Настройки сохраняются автоматически. Движение здесь приостановлено.",
        "enable": "Включить геймпад (движение только после закрытия этого окна)",
        "learn": "Определить вход", "listening": "Нажмите кнопку или используйте стик / крестовину...",
        "unbound": "Не назначено", "forward": "Вперёд", "backward": "Назад", "left": "Влево",
        "right": "Вправо", "stop": "Стоп", "speed_up": "Скорость +", "speed_down": "Скорость -",
        "speed": "Установить скорость", "clear": "Очистить настройки", "close": "Закрыть",
        "supporting_forward": "Манипулятор вперёд",
        "supporting_backward": "Манипулятор назад",
        "supporting_stop": "Остановить манипулятор",
        "supporting_speed_up": "Скорость манипулятора +",
        "supporting_speed_down": "Скорость манипулятора -",
        "supporting_speed": "Установить скорость манипулятора",
        "button": "Кнопка", "axis": "Ось", "hat": "Крестовина", "up": "Вверх", "down": "Вниз",
        "saved": "Настройки сохранены", "save_error": "Не удалось сохранить настройки",
    },
}


class GamepadDialog(QDialog):
    def __init__(self, controller: GamepadController, language: str, parent=None) -> None:
        super().__init__(parent)
        self.controller = controller
        self.labels = _LABELS.get(language, _LABELS["en"])
        self._selected_control: str | None = None
        self._learning = False
        self.buttons: dict[str, QPushButton] = {}
        self.setWindowTitle(self.labels["title"])
        self.setWindowModality(Qt.WindowModality.WindowModal)
        self.resize(560, 600)
        root = QVBoxLayout(self)
        hint = QLabel(self.labels["hint"])
        hint.setWordWrap(True)
        root.addWidget(hint)
        self.enabled_checkbox = QCheckBox(self.labels["enable"])
        self.enabled_checkbox.setChecked(controller.enabled)
        self.enabled_checkbox.toggled.connect(controller.set_enabled)
        root.addWidget(self.enabled_checkbox)
        row = QHBoxLayout()
        row.addWidget(QLabel(self.labels["controller"]))
        self.device_combo = QComboBox()
        self.device_combo.currentIndexChanged.connect(self._select_device)
        row.addWidget(self.device_combo, 1)
        root.addLayout(row)
        self.status_label = QLabel()
        self.status_label.setWordWrap(True)
        root.addWidget(self.status_label)
        self.learn_button = QPushButton(self.labels["learn"])
        self.learn_button.setCheckable(True)
        self.learn_button.toggled.connect(self._learn)
        root.addWidget(self.learn_button)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        root.addWidget(self.scroll, 1)
        self.selected_label = QLabel()
        root.addWidget(self.selected_label)
        self.action_combo = QComboBox()
        self.action_combo.addItem(self.labels["unbound"], None)
        for action in ("forward", "backward", "left", "right", "stop", "speed_up", "speed_down",
                       "supporting_forward", "supporting_backward", "supporting_stop",
                       "supporting_speed_up", "supporting_speed_down"):
            self.action_combo.addItem(self.labels[action], action)
        for speed in range(controller.max_speed + 1):
            self.action_combo.addItem(f"{self.labels['speed']} {speed}", f"speed:{speed}")
        for speed in range(controller.max_speed + 1):
            self.action_combo.addItem(f"{self.labels['supporting_speed']} {speed}", f"supporting_speed:{speed}")
        self.action_combo.currentIndexChanged.connect(self._bind)
        root.addWidget(self.action_combo)
        footer = QHBoxLayout()
        clear = QPushButton(self.labels["clear"])
        clear.clicked.connect(controller.clear_bindings)
        footer.addWidget(clear)
        close = QPushButton(self.labels["close"])
        close.clicked.connect(self.accept)
        footer.addWidget(close)
        root.addLayout(footer)
        controller.devices_changed.connect(self._devices_changed)
        controller.selected_changed.connect(self._selected_changed)
        controller.input_changed.connect(self._input_changed)
        controller.bindings_changed.connect(self._refresh_buttons)
        controller.error_changed.connect(self.status_label.setText)
        self.finished.connect(self._disconnect_signals)
        self._devices_changed(controller.devices)
        self._selected_changed(controller.selected)

    def _devices_changed(self, devices) -> None:
        self.device_combo.blockSignals(True)
        self.device_combo.clear()
        for device in devices:
            self.device_combo.addItem(f"{device.name} ({device.instance_id})", device.instance_id)
        if not devices:
            self.device_combo.addItem(self.labels["none"], None)
        if self.controller.selected:
            self.device_combo.setCurrentIndex(self.device_combo.findData(self.controller.selected.instance_id))
        self.device_combo.blockSignals(False)

    def _select_device(self, _index: int) -> None:
        self.controller.select_device(self.device_combo.currentData())

    def _selected_changed(self, device) -> None:
        self._devices_changed(self.controller.devices)
        self.learn_button.setChecked(False)
        self.learn_button.setEnabled(device is not None)
        self._selected_control = None
        self.selected_label.clear()
        self.action_combo.setEnabled(False)
        content = QWidget()
        rows = QVBoxLayout(content)
        self.buttons = {}
        for control in device.controls if device else ():
            button = QPushButton()
            button.setCheckable(True)
            button.clicked.connect(lambda _checked=False, key=control: self._choose(key))
            self.buttons[control] = button
            rows.addWidget(button)
        rows.addStretch()
        old = self.scroll.takeWidget()
        if old is not None:
            old.deleteLater()
        self.scroll.setWidget(content)
        self._refresh_buttons()

    def _control_label(self, control: str) -> str:
        parts = control.split(":")
        text = f"{self.labels[parts[0]]} {int(parts[1]) + 1}"
        if len(parts) > 2:
            text += f" {self.labels.get(parts[2], parts[2])}"
        return text

    def _refresh_buttons(self) -> None:
        for control, button in self.buttons.items():
            action = self.controller.profile.get(control)
            index = self.action_combo.findData(action)
            button.setText(f"{self._control_label(control)}: {self.action_combo.itemText(max(0, index))}")
        if self._selected_control in self.buttons:
            self.action_combo.blockSignals(True)
            self.action_combo.setCurrentIndex(
                max(0, self.action_combo.findData(self.controller.profile.get(self._selected_control)))
            )
            self.action_combo.blockSignals(False)

    def _choose(self, control: str) -> None:
        self._selected_control = control
        self.selected_label.setText(self._control_label(control))
        self.action_combo.blockSignals(True)
        self.action_combo.setCurrentIndex(max(0, self.action_combo.findData(self.controller.profile.get(control))))
        self.action_combo.blockSignals(False)
        self.action_combo.setEnabled(True)
        self.action_combo.setFocus()

    def _learn(self, checked: bool) -> None:
        self._learning = checked
        self.status_label.setText(self.labels["listening"] if checked else "")

    def _input_changed(self, control: str, pressed: bool) -> None:
        button = self.buttons.get(control)
        if button:
            button.setChecked(pressed)
        if pressed and self._learning and button:
            self.learn_button.setChecked(False)
            self._choose(control)
            self.scroll.ensureWidgetVisible(button)
            self.action_combo.showPopup()

    def _bind(self, _index: int) -> None:
        if self._selected_control:
            self.controller.bind(self._selected_control, self.action_combo.currentData())

    def _disconnect_signals(self, _result: int) -> None:
        self.controller.devices_changed.disconnect(self._devices_changed)
        self.controller.selected_changed.disconnect(self._selected_changed)
        self.controller.input_changed.disconnect(self._input_changed)
        self.controller.bindings_changed.disconnect(self._refresh_buttons)
        self.controller.error_changed.disconnect(self.status_label.setText)
