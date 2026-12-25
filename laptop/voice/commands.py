"""Multilingual voice command interpretation (English / Russian / German).

Pure string -> :class:`~core.types.MotionCommand` (or ``None``) logic, kept
free of any audio/Qt dependency so it's trivially unit-testable. STOP words
are checked first, across all languages, before anything else -- mirroring
the watchdog's "stop always wins" rule at the parsing layer too.
"""
from __future__ import annotations

import re

from core.types import Action, MotionCommand

# Order matters: STOP is checked before any other phrase, in every language.
_STOP_WORDS = ["stop", "стоп", "остановись", "halt", "stopp"]

_PHRASES: dict[Action, list[str]] = {
    Action.FORWARD: [
        "forward",
        "ahead",
        "вперед",
        "вперёд",
        "перед",
        "vpered",
        "pered",
        "vorwärts",
        "vorwaerts",
    ],
    Action.BACKWARD: ["backward", "back", "назад", "rückwärts", "rueckwaerts", "zurück", "zurueck"],
    Action.LEFT: ["left", "налево", "влево", "links"],
    Action.RIGHT: ["right", "направо", "вправо", "rechts"],
}
_STOP_WORD_SET = {word.lower() for word in _STOP_WORDS}
_TOKEN_ACTIONS: dict[str, Action] = {
    phrase.lower(): action
    for action, phrases in _PHRASES.items()
    for phrase in phrases
    if " " not in phrase
}
_TOKEN_RE = re.compile(r"[\wёäöüß]+", re.IGNORECASE)

# "Обойди препятствие" / "avoid obstacles" style phrasing switches the mode
# rather than issuing a single motion -- handled by the caller via `mode_hint`.
_AUTONOMOUS_PHRASES = [
    "avoid obstacle",
    "obstacle avoidance",
    "объезжай препятств",
    "объезжай преперст",
    "hindernis",
]

_DURATION_RE = re.compile(
    r"(\d+(?:[.,]\d+)?)\s*"
    r"(sec(?:ond|onds|od|ods)?|secs?|s|сек|секунд|секунды|sek|sekunde|sekunden)\b",
    re.IGNORECASE,
)

_SCRIPT_SEPARATOR_RE = re.compile(
    r"(?:[,;]+|\b(?:then|and then|and|затем|потом|после этого|и|dann|danach|und dann|und)\b)",
    re.IGNORECASE,
)


class CommandInterpreter:
    """Turns a recognized utterance into a :class:`MotionCommand`, if any."""

    def __init__(self, default_speed: int = 6) -> None:
        self.default_speed = default_speed

    def parse(self, text: str, source: str = "voice") -> MotionCommand | None:
        normalized = text.strip().lower()
        if not normalized:
            return None

        if any(word in normalized for word in _STOP_WORDS):
            return MotionCommand(action=Action.STOP, source=source)

        seconds = self._extract_duration(normalized)

        for action, phrases in _PHRASES.items():
            if any(phrase in normalized for phrase in phrases):
                return MotionCommand(
                    action=action,
                    source=source,
                    speed=self.default_speed,
                    seconds=seconds,
                )

        return None

    def is_autonomous_request(self, text: str) -> bool:
        normalized = text.strip().lower()
        return any(phrase in normalized for phrase in _AUTONOMOUS_PHRASES)

    def parse_script(self, text: str, source: str = "voice") -> list[MotionCommand]:
        """Parse one utterance into 0..N sequenced commands.

        Examples:
        - "forward 2 sec then right 2 sec"
        - "вперед 2 сек, затем направо 2 сек"
        - "vorwärts 2 sekunden dann rechts 2 sekunden"
        """
        normalized = text.strip().lower()
        if not normalized:
            return []

        chunks = [chunk.strip() for chunk in _SCRIPT_SEPARATOR_RE.split(normalized) if chunk.strip()]
        commands: list[MotionCommand] = []
        for chunk in chunks:
            command = self.parse(chunk, source=source)
            if command is not None:
                commands.append(command)

        if commands:
            if len(commands) > 1:
                return commands
            if len(chunks) > 1:
                return commands

        # Fallback for compact phrases without separators, e.g.
        # "forward left stop" or ASR variants with missing punctuation.
        inline_sequence = self._extract_inline_sequence(normalized, source=source)
        if len(inline_sequence) > 1:
            return inline_sequence
        if inline_sequence:
            return inline_sequence

        command = self.parse(text, source=source)
        return [command] if command is not None else []

    def _extract_inline_sequence(self, text: str, source: str) -> list[MotionCommand]:
        commands: list[MotionCommand] = []
        for token in _TOKEN_RE.findall(text):
            token = token.lower()
            if token in _STOP_WORD_SET:
                commands.append(MotionCommand(action=Action.STOP, source=source))
                continue
            action = _TOKEN_ACTIONS.get(token)
            if action is None:
                continue
            commands.append(
                MotionCommand(
                    action=action,
                    source=source,
                    speed=self.default_speed,
                    seconds=None,
                )
            )
        return commands

    @staticmethod
    def _extract_duration(text: str) -> float | None:
        match = _DURATION_RE.search(text)
        if not match:
            return None
        return float(match.group(1).replace(",", "."))
