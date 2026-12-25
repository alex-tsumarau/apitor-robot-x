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

## EasySMX / USB gamepad controls

On macOS or Windows, plug in the 2.4 GHz USB receiver and turn on the gamepad.
Open **Gamepad bindings** and select the detected controller. Click a listed button,
axis direction, or D-pad direction and choose **Forward**, **Backward**, **Left**,
**Right**, **Stop**, **Speed +**, **Speed -**, or a fixed speed. **Learn input** lets
you press a physical control to select its row instead. No button numbering or
EasySMX operating mode is assumed; use the inputs actually reported by your OS.

Bindings save automatically per controller model. Close the view, select Manual
or Voice mode, connect the robot, press Resume if required, and check **Enable
gamepad** (also available inside the binding view). The controller status explains
whether it is ready or blocked, including a disconnected robot, disabled gamepad,
zero motor speed, a paused view, or a required Resume. The developer console logs
assigned button presses and their actions. Hold a movement control to drive;
release it to stop. Stop takes priority
over other bindings. Unplugging the controller, disabling it, opening the binding
view, or leaving the app stops gamepad movement. Release assigned controls before
driving again after a stop, reconnect, or resume. Only assigned controls must be
released; unassigned axes cannot prevent driving. Stop also works in other modes.
If no controller appears, check the receiver and try the controller's PC input
mode; compatibility depends on whether the OS exposes it as an SDL joystick.

## Arm / additional servo (M3)

Connect the third motor to **M3**. In Manual or Voice mode, the **Arm**
panel provides its own speed slider, direction reversal, and stop button. Hold
Forward or Backward to run it; releasing stops only this motor. Its speed and
reversal settings save automatically. The gamepad binding list also offers
Arm forward/backward, Arm stop, speed adjustment, and fixed speeds.

Driving and Arm can run simultaneously with independent safety
timeouts. Releasing a driving control stops only the wheels; Arm stop does
not stop driving. Global Stop, Emergency Stop, and leaving the app stop all motors.
Opening the binding view or changing mode also stops both channels.
`motor_profile.supporting_motor` selects the supporting port (default `3`);
controls are disabled if it overlaps a wheel port. Existing `supporting_*`
settings and gamepad bindings remain compatible.

The developer console keeps motor, connection, command, and safety events, but
does not print raw sensor packets. Decoded sensor readouts continue updating.

## Desktop downloads and builds

Download **Robot-X-Studio-macOS.zip** or **Robot-X-Studio-Windows.zip** from
[Releases](https://github.com/alex-tsumarau/apitor-robot-x/releases/latest).
Extract the whole archive; open **Robot X Studio.app** on macOS or **Robot X
Studio.exe** inside its folder on Windows. Python is included. The macOS app is
ad-hoc signed, not Apple-notarized; use Finder's Open action / Privacy & Security
to approve it if macOS blocks it. Windows builds are not Authenticode-signed.
Allow Bluetooth access for a real robot and microphone access for voice mode.
Vosk speech models and an AI API key remain optional external setup.

Packaged settings (including gamepad bindings) are stored in
`~/Library/Application Support/Robot X Studio/config.json` on macOS or
`%LOCALAPPDATA%\Robot X Studio\config.json` on Windows. Put configured Vosk models
relative to that settings folder. Source runs continue using the platform's
`config.json`.

GitHub Actions tests and packages both native clients on every main-branch push
and pull request. A `v*` tag additionally publishes both archives as a release.
For a local build, on the target OS install `<platform>/requirements-build.txt`
and run `python tools/build_desktop.py --platform mac` (or `windows`).
Archives include third-party license files under `legal`.
The source and packaged executables support `--smoke-check` for a hardware-free
startup and safety check; CI runs it on both packaged applications.
