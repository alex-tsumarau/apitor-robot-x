# AGENT.md

This document is the implementation guide for coding agents working in `apitor-robot-x`.

## 1) Canonical local repository structure (from GitHub, reflected locally)

```text
apitor-robot-x/
├── README.md
├── AGENT.md
├── BUSINESS.md
├── assets/
│   └── laptop-ui-latest.png
├── android/
│   └── README.md                      # placeholder for upcoming mobile client
├── mac/                               # macOS desktop client (Python)
│   ├── main.py
│   ├── config.json
│   ├── requirements*.txt
│   ├── ai/
│   ├── behaviors/
│   ├── core/
│   ├── robot/
│   ├── safety/
│   ├── ui/
│   ├── voice/
│   └── tools_smoke_check.py
└── windows/                           # Windows desktop client (Python)
    ├── main.py
    ├── config.json
    ├── requirements*.txt
    ├── ai/
    ├── behaviors/
    ├── core/
    ├── robot/
    ├── safety/
    ├── ui/
    ├── voice/
    └── tools_smoke_check.py
```

## 2) Architecture model

Both `mac/` and `windows/` implement the same control architecture:

1. Command sources (manual UI, keyboard, voice, reactive behaviors, AI planner) create `MotionCommand`.
2. `SafetyWatchdog.submit()` is the mandatory safety gate.
3. `MotorController.apply()` maps actions to motor/LED writes.
4. `RobotLink` (real BLE) or `SimulatedRobotLink` executes transport.

Core invariant: **no direct motor/BLE writes outside the watchdog pipeline**.

## 3) Parity rule across desktop clients

The desktop codebases are intended to stay feature-aligned.

- Implement behavior changes in **both** `mac/` and `windows/`.
- Keep module layout and naming consistent.
- Treat README differences as platform-specific docs only.

When finishing a change, compare trees:

```bash
diff -qr mac windows
```

Expected output should normally show only intentionally platform-specific files.

## 4) Safety invariants that must not regress

From `safety/watchdog.py` and dashboard orchestration:

- `STOP` preempts immediately.
- Emergency stop latches until explicit resume.
- Disconnect/error blocks movement until reconnect + resume.
- Speed/duration are clamped (`max_speed`, `max_move_seconds`).
- Default timeout auto-stops moves without explicit duration.
- Obstacle guard behavior remains conservative when sensors are unavailable.

## 5) Mode model

Desktop clients support these modes:

- Manual
- Voice (offline EN/RU/DE)
- Autonomous obstacle avoidance
- Line following
- Color reaction
- AI programming (internet required)

Source of truth for internet requirements: `core/types.py` (`MODE_REQUIRES_INTERNET`).

## 6) Config and secrets model

- Non-secret runtime settings are in each platform's `config.json`.
- Secrets are loaded from `.env` (`OPENAI_API_KEY`); never commit real secrets.
- Vosk models are local filesystem dependencies in `<platform>/models/`.

## 7) Extension playbook

### New action

1. Update `core/types.py` (`Action`).
2. Update watchdog policy if needed.
3. Update motor mapping in `robot/motors.py`.
4. Wire command sources.
5. Mirror changes in both `mac/` and `windows/`.

### New mode

1. Add enum + internet requirement in `core/types.py`.
2. Add UI labels and mode-switch behavior in `ui/dashboard.py`.
3. Add behavior logic and safety interactions.
4. Mirror in both platform directories.

### Voice parsing updates

1. Update phrase dictionaries and script parsing in `voice/commands.py`.
2. Keep STOP precedence intact.
3. Mirror in both platform directories.

### AI planner updates

1. Keep JSON-only planner contract.
2. Preserve strict allowlist validation and clamping in `ai/planner.py`.
3. Never execute raw model output directly.

## 8) Practical local run commands

macOS client:

```bash
cd mac
./.venv/bin/python main.py --simulate
```

Windows client (PowerShell):

```powershell
cd windows
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\python main.py --simulate
```

Smoke checks:

```bash
cd mac && ./.venv/bin/python tools_smoke_check.py
cd windows && .venv/Scripts/python tools_smoke_check.py
```

## 9) Decision priorities for agents

When tradeoffs are needed, prioritize:

1. Safety behavior correctness
2. Shared command pipeline integrity
3. mac/windows parity
4. Offline-first usability (except AI mode)
5. Clear local operability and diagnostics

