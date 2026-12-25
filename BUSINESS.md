# BUSINESS.md

This file captures the business context and product constraints that engineering agents should preserve while evolving `apitor-robot-x`.

## 1) Product summary

`apitor-robot-x` is a multi-platform Robot X control project:

- **macOS desktop client** (`mac/`)
- **Windows desktop client** (`windows/`)
- **Android client placeholder** (`android/`, planned)

Desktop clients provide the same core capability set: manual control, offline multilingual voice control, autonomous obstacle handling, line-following, color reaction, and optional AI-assisted routine generation.

## 2) Business objective

Provide a safer, lower-friction robotics control experience for users and developers by combining:

- immediate manual control,
- hands-free voice interaction,
- configurable autonomy,
- and local simulation for rapid iteration without hardware.

## 3) Primary user groups

1. Operators who need direct, predictable robot control.
2. Learners/makers exploring autonomy and voice workflows.
3. Developers extending behavior logic and platform clients.
4. QA/demo users validating end-to-end flows in simulation mode.

## 4) Value propositions

| Capability | User value | Business value |
|---|---|---|
| Safety watchdog and emergency stop | Reduces unsafe behavior risk | Trust and support burden reduction |
| Offline voice commands (EN/RU/DE) | Better accessibility and robustness without cloud dependence | Wider usability and language reach |
| Multi-mode operation | Supports beginner and advanced workflows | Broader adoption across skill levels |
| Simulation mode | Enables work without physical robot access | Faster development and lower validation cost |
| Config-driven behavior | Adapts to hardware variability | Easier deployment and maintenance |

## 5) Non-negotiable business invariants

Agents should treat these as hard constraints:

1. Safety behavior must remain deterministic and easy to trigger.
2. Motion commands must keep passing through validated control flow (watchdog path).
3. Core desktop operation should stay usable without internet in non-AI modes.
4. Secrets must stay outside committed source files.
5. macOS and Windows clients should preserve functional parity unless intentionally diverged.

## 6) Platform strategy

- **Current delivery focus:** `mac/` and `windows/` feature parity.
- **Android:** currently planned; keep architecture decisions friendly to future mobile parity.
- **Documentation:** root README explains portfolio; platform READMEs handle setup specifics.

## 7) Major risk areas

- Regressions in stop/emergency/disconnect safety handling.
- Feature drift between `mac/` and `windows/`.
- Hidden cloud dependencies introduced into offline flows.
- Calibration assumptions that fail unsafely on different robot builds.
- Poor diagnostics when models/keys/devices are missing.

## 8) Prioritization guidance

When choosing between implementation options:

1. Protect safety invariants first.
2. Preserve cross-platform behavior consistency.
3. Prefer reliability and explicit failure modes over optimistic assumptions.
4. Keep local setup and simulation workflows straightforward.
5. Improve AI mode only after core modes remain stable.

## 9) Definition of a business-safe change

A change is business-safe when it:

- keeps emergency and stop behavior reliable,
- preserves or improves user control clarity,
- does not increase baseline setup complexity,
- does not leak secrets or credentials,
- and keeps platform parity intentional and documented.

## 10) Canonical local structure

```text
apitor-robot-x/
├── README.md
├── AGENT.md
├── BUSINESS.md
├── assets/
├── android/
├── mac/
└── windows/
```

Agents should use this top-level model to anchor technical and business decisions.

