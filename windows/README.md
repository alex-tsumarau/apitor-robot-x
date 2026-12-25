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
