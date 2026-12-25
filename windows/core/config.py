"""Loads ``config.json`` (non-secret settings) merged with ``.env`` (secrets).

Nothing in ``config.json`` is sensitive, so it's safe to commit; the OpenAI API
key is read only from the environment / ``.env`` and is never written back to
disk by :meth:`AppConfig.save`.
"""
from __future__ import annotations

import json
import logging
import os
import sys
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

from dotenv import load_dotenv

log = logging.getLogger(__name__)

_BUNDLED_CONFIG_PATH = Path(__file__).resolve().parent.parent / "config.json"
if getattr(sys, "frozen", False):
    _BUNDLED_CONFIG_PATH = Path(sys._MEIPASS) / "config.json"
    _USER_DATA = (
        Path.home() / "Library" / "Application Support"
        if sys.platform == "darwin"
        else Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
    )
    DEFAULT_CONFIG_PATH = _USER_DATA / "Robot X Studio" / "config.json"
else:
    DEFAULT_CONFIG_PATH = _BUNDLED_CONFIG_PATH
_GUESSED_SENSOR_BYTE_MAP = {"s1_index": 5, "s2_index": 6, "color_index": None}

_DEFAULTS: dict = {
    "language": "de",
    "ui_language": "en",
    "available_languages": ["en", "ru", "de"],
    "robot_product": "x",
    "robot_name_filter": "x",
    "scan_timeout_s": 10.0,
    "default_speed": 1,
    "supporting_speed": 1,
    "max_speed": 12,
    "invert_drive": False,
    "max_move_seconds": 4.0,
    "command_min_interval_s": 0.5,
    "vosk_models": {
        "en": "models/vosk-model-small-en-us-0.15",
        "ru": "models/vosk-model-small-ru-0.22",
        "de": "models/vosk-model-small-de-0.15",
    },
    "sample_rate": 16000,
    "voice_default_seconds": 2.0,
    "voice_default_turn_seconds": 0.6,
    "avoid_obstacles_all_modes": False,
    "turn_friction_coeff": 1.0,
    "openai_model": "gpt-4o-mini",
    "sensor_byte_map": dict(_GUESSED_SENSOR_BYTE_MAP),
    "motor_profile": {
        "left_motor": 1,
        "right_motor": 2,
        "flip_left": False,
        "flip_right": False,
        "supporting_motor": 3,
        "flip_supporting": False,
    },
    "log_level": "INFO",
    "gamepad_enabled": False,
    "gamepad_bindings": {},
}


@dataclass
class AppConfig:
    language: str = "de"
    ui_language: str = "en"
    available_languages: list[str] = field(default_factory=lambda: ["en", "ru", "de"])
    robot_product: str = "x"
    robot_name_filter: str = "x"
    scan_timeout_s: float = 10.0
    default_speed: int = 1
    supporting_speed: int = 1
    max_speed: int = 12
    invert_drive: bool = False
    max_move_seconds: float = 4.0
    command_min_interval_s: float = 0.5
    vosk_models: dict[str, str] = field(default_factory=dict)
    sample_rate: int = 16000
    voice_default_seconds: float = 2.0
    voice_default_turn_seconds: float = 0.6
    avoid_obstacles_all_modes: bool = False
    turn_friction_coeff: float = 1.0
    openai_model: str = "gpt-4o-mini"
    openai_api_key: str | None = None
    sensor_byte_map: dict[str, int | None] = field(
        default_factory=lambda: dict(_GUESSED_SENSOR_BYTE_MAP)
    )
    motor_profile: dict[str, int | bool] = field(
        default_factory=lambda: {
            "left_motor": 1,
            "right_motor": 2,
            "flip_left": False,
            "flip_right": False,
            "supporting_motor": 3,
            "flip_supporting": False,
        }
    )
    log_level: str = "INFO"
    gamepad_enabled: bool = False
    gamepad_bindings: dict[str, dict[str, str]] = field(default_factory=dict)
    config_path: Path = DEFAULT_CONFIG_PATH

    def vosk_model_path(self, language: str | None = None) -> Path:
        """Resolve the configured model directory for ``language`` (default: current)."""
        lang = language or self.language
        rel = self.vosk_models.get(lang)
        if not rel:
            raise KeyError(
                f"No Vosk model configured for language '{lang}'. "
                "Add one under 'vosk_models' in config.json."
            )
        root = Path(self.config_path).resolve().parent
        return (root / rel).resolve()

    def save(self) -> None:
        """Persist non-secret settings back to ``config.json``."""
        data = asdict(self)
        data.pop("openai_api_key", None)
        data.pop("config_path", None)
        path = Path(self.config_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def load_config(path: str | Path | None = None) -> AppConfig:
    """Load defaults, then ``config.json``, then environment secrets, in that order."""
    load_dotenv()  # populates os.environ from a local .env file, if present
    config_path = Path(path) if path else DEFAULT_CONFIG_PATH
    read_path = config_path
    if path is None and not config_path.exists() and getattr(sys, "frozen", False):
        read_path = _BUNDLED_CONFIG_PATH

    data = json.loads(json.dumps(_DEFAULTS))  # cheap deep copy
    if read_path.exists():
        try:
            with read_path.open("r", encoding="utf-8") as handle:
                user_data = json.load(handle)
            for key, value in user_data.items():
                if isinstance(value, dict) and isinstance(data.get(key), dict):
                    data[key] = {**data[key], **value}
                else:
                    data[key] = value
        except (json.JSONDecodeError, OSError) as exc:
            log.warning("Could not read %s (%s); using defaults.", config_path, exc)
    else:
        log.info("No config file at %s; using defaults.", config_path)

    sensor_map = data.get("sensor_byte_map")
    if isinstance(sensor_map, dict):
        if sensor_map.get("s1_index") is None and sensor_map.get("s2_index") is None:
            data["sensor_byte_map"] = {**sensor_map, **_GUESSED_SENSOR_BYTE_MAP}
            log.info("Applied guessed sensor mapping: s1_index=5, s2_index=6.")

    data["openai_api_key"] = os.environ.get("OPENAI_API_KEY") or None
    data["config_path"] = config_path

    known = {f.name for f in fields(AppConfig)}
    return AppConfig(**{k: v for k, v in data.items() if k in known})
