# Robot X Studio (Windows)

Windows variant of the Robot X desktop controller (manual, voice, autonomous, line-following, color-reaction, AI programming).

## Requirements

- Windows 10/11
- Python 3.12
- Bluetooth enabled (for physical robot)
- Microphone permissions (for voice mode)

## Start

From `windows/`:

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install --upgrade pip
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\python main.py
```

Simulation mode:

```powershell
.venv\Scripts\python main.py --simulate
```

## Voice models (required for voice mode)

Voice mode needs local Vosk model folders inside `windows/models/`:

- `vosk-model-small-en-us-0.15`
- `vosk-model-small-ru-0.22`
- `vosk-model-small-de-0.15`

After download/unpack, your structure should look like:

```text
windows/models/vosk-model-small-en-us-0.15/
windows/models/vosk-model-small-ru-0.22/
windows/models/vosk-model-small-de-0.15/
```

If models are missing, the app now shows a clear `Voice error` with the exact path to fix.
