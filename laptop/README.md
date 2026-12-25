# Robot X Studio

Robot X Studio is a desktop control application for the Robot X robot. It provides manual controls, voice commands, line-following, color reactions, obstacle avoidance, and AI-assisted programming.

## Requirements

- macOS
- Python 3.12
- Bluetooth access for a physical robot
- Microphone and audio permissions for voice mode

The repository includes a ready-to-use virtual environment in `.venv`.

## Start the app

From the repository root:

```bash
./.venv/bin/python main.py
```

For local development without a physical robot, use simulated hardware:

```bash
./.venv/bin/python main.py --simulate
```

To start in a specific operating mode:

```bash
./.venv/bin/python main.py --simulate --start-mode manual
```

Available start modes:

- `manual`
- `voice`
- `autonomous`
- `line-following`
- `color-reaction`
- `ai`

## Optional setup

If you need to recreate or update the virtual environment:

```bash
python3.12 -m venv .venv
./.venv/bin/python -m pip install --upgrade pip
./.venv/bin/pip install -r requirements.txt
./.venv/bin/pip install -r requirements-dev.txt
```

To enable AI programming mode, copy `.env.example` to `.env` and set an API key:

```bash
cp .env.example .env
```

```dotenv
OPENAI_API_KEY=your-api-key
```

Do not commit `.env`.

## Configuration

Application settings are read from `config.json`, including language, speed limits, Vosk voice models, and log level. A custom configuration file can be used with:

```bash

### Motor calibration

If a Robot X build has reversed wheels or uses different motor ports, adjust `motor_profile` in `config.json`:

```json
"motor_profile": {
  "left_motor": 1,
  "right_motor": 2,
  "flip_left": false,
  "flip_right": false
}
```

- `left_motor` and `right_motor` use physical motor numbers `1`, `2`, or `3`.
- Set `flip_left` or `flip_right` to `true` if that wheel rotates backward when moving forward.
- Restart the app after changing the profile.bash
./.venv/bin/python main.py --config /path/to/config.json
```
