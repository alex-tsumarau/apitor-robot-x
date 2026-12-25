# Apitor Robot X

This repository contains the Robot X control app and platform-specific variants.

## Folders

- **Laptop (current desktop app):** [`laptop/`](./laptop)
- **Windows (planned):** [`windows/`](./windows)
- **Android (planned):** [`android/`](./android)

## Supported modes (current: Laptop version)

| Mode | What it does | Internet |
|---|---|---|
| Manual | Control with UI buttons and keyboard | No |
| Voice | Offline EN/RU/DE voice commands (including step scripts like “forward 2 sec then right 2 sec”) | No |
| Autonomous | Obstacle avoidance based on sensor input | No |
| Line following | Follow a line using configured sensor mapping | No |
| Color reaction | React to detected color values | No |
| AI programming | Generate multi-step routines from natural language | Yes |

These modes are implemented in `laptop/`. Windows and Android folders are placeholders for upcoming platform-specific clients.

## UI screenshots (compressed)

> Lightweight JPGs (~37–44 KB each) for quick repo loading.

### Main

![Robot X Studio laptop UI](./assets/laptop-ui-latest.png)

### Per mode

| Manual | Voice |
|---|---|
| ![Manual mode](./assets/modes/manual.jpg) | ![Voice mode](./assets/modes/voice.jpg) |

| Autonomous | Line following |
|---|---|
| ![Autonomous mode](./assets/modes/autonomous.jpg) | ![Line following mode](./assets/modes/line_following.jpg) |

| Color reaction | AI programming |
|---|---|
| ![Color reaction mode](./assets/modes/color_reaction.jpg) | ![AI programming mode](./assets/modes/ai_programming.jpg) |

The goal is to keep feature parity across platforms while adapting each client to its native UX.
