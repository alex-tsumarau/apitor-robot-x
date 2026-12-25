"""Turns a free-form instruction into a validated list of motion commands.

The model is never allowed to send raw Bluetooth bytes or call the robot
itself: it only returns JSON text, which we parse and validate against a
strict whitelist of :class:`~core.types.Action` values here. Every field is
re-clamped server-side (speed/duration are never trusted from the model
output), unknown actions are dropped with a warning, and a plan is capped at
``MAX_STEPS`` commands so a pathological response can't run forever.
"""
from __future__ import annotations

import json
import logging

from core.types import Action, MotionCommand

log = logging.getLogger(__name__)

MAX_STEPS = 20

_SYSTEM_PROMPT = """You control a small two-wheeled robot. Convert the user's \
instruction into a short JSON array of steps. Each step must be an object \
with keys: "action" (one of: forward, backward, left, right, stop, wait), \
"speed" (integer 0-12, default 6), "seconds" (number of seconds to run this \
step, default 1). Respond with ONLY the JSON array, no prose, no markdown \
fences. Keep plans short and safe (generally under 10 steps). Example:
[{"action": "forward", "speed": 6, "seconds": 2}, {"action": "stop"}]"""


class AIPlannerUnavailable(RuntimeError):
    """Raised when there's no OpenAI API key configured."""


class AIPlanner:
    def __init__(
        self,
        api_key: str | None,
        model: str = "gpt-4o-mini",
        max_speed: int = 12,
        max_seconds: float = 4.0,
    ) -> None:
        self.api_key = api_key
        self.model = model
        self.max_speed = max_speed
        self.max_seconds = max_seconds
        self._client = None

    @property
    def available(self) -> bool:
        return bool(self.api_key)

    def _get_client(self):
        if self._client is None:
            if not self.api_key:
                raise AIPlannerUnavailable(
                    "No OPENAI_API_KEY configured. Copy .env.example to .env and set it."
                )
            from openai import OpenAI

            self._client = OpenAI(api_key=self.api_key)
        return self._client

    async def plan(self, instruction: str) -> list[MotionCommand]:
        """Call OpenAI and return a validated, clamped list of commands.

        Never raises for a malformed/non-JSON model response (returns an
        empty plan instead); only raises :class:`AIPlannerUnavailable` if no
        API key is configured, since that's a configuration error, not a bad
        robot action.
        """
        client = self._get_client()  # raises AIPlannerUnavailable early if unconfigured
        import asyncio

        response = await asyncio.to_thread(self._call_openai, client, instruction)
        return self._validate(response)

    def _call_openai(self, client, instruction: str) -> str:
        completion = client.chat.completions.create(
            model=self.model,
            messages=[
                {"role": "system", "content": _SYSTEM_PROMPT},
                {"role": "user", "content": instruction},
            ],
            temperature=0.2,
        )
        return completion.choices[0].message.content or "[]"

    def _validate(self, raw_response: str) -> list[MotionCommand]:
        text = raw_response.strip()
        # Be lenient about accidental markdown code fences from the model.
        if text.startswith("```"):
            text = text.strip("`")
            if text.lower().startswith("json"):
                text = text[4:]
        try:
            steps = json.loads(text)
        except json.JSONDecodeError:
            log.warning("AI planner returned non-JSON response; ignoring it.")
            return []
        if not isinstance(steps, list):
            log.warning("AI planner response was not a JSON array; ignoring it.")
            return []

        commands: list[MotionCommand] = []
        for step in steps[:MAX_STEPS]:
            if not isinstance(step, dict):
                continue
            action_name = str(step.get("action", "")).lower()
            try:
                action = Action(action_name)
            except ValueError:
                log.warning("Dropping unknown AI-planned action: %r", action_name)
                continue
            speed = self._coerce_int(step.get("speed"), default=6)
            speed = max(0, min(self.max_speed, speed))
            seconds = self._coerce_float(step.get("seconds"), default=1.0)
            seconds = max(0.0, min(self.max_seconds, seconds))
            commands.append(
                MotionCommand(action=action, source="ai", speed=speed, seconds=seconds)
            )
        return commands

    @staticmethod
    def _coerce_int(value: object, default: int) -> int:
        try:
            return int(value)  # type: ignore[arg-type]
        except (TypeError, ValueError):
            return default

    @staticmethod
    def _coerce_float(value: object, default: float) -> float:
        try:
            return float(value)  # type: ignore[arg-type]
        except (TypeError, ValueError):
            return default
