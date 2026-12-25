# Apitor Robot X

This repository contains the Robot X control app and platform-specific variants.

## Folders

- **macOS desktop app:** [`mac/`](./mac)
- **Windows desktop app:** [`windows/`](./windows)
- **Android (planned):** [`android/`](./android)

## Supported modes (current: macOS + Windows versions)

| Mode | What it does | Internet |
|---|---|---|
| Manual | Control with UI buttons and keyboard | No |
| Voice | Offline EN/RU/DE voice commands (including step scripts like “forward 2 sec then right 2 sec”) | No |
| Autonomous | Obstacle avoidance based on sensor input | No |
| Line following | Follow a line using configured sensor mapping | No |
| Color reaction | React to detected color values | No |
| AI programming | Generate multi-step routines from natural language | Yes |

These modes are implemented in `mac/` and `windows/`. Android folder is a placeholder for the upcoming mobile client.

## UI screenshot

![Robot X Studio desktop UI](./assets/laptop-ui-latest.png)

The goal is to keep feature parity across platforms while adapting each client to its native UX.
