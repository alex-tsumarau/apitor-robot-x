"""Robot X Studio entry point.

Wires the Qt event loop together with asyncio (via qasync) so the whole app
-- GUI, BLE I/O, voice recognition, and the AI planner -- can share a single
cooperative event loop on the main thread.
"""
from __future__ import annotations

import argparse
import asyncio
import logging
import sys

from PySide6.QtWidgets import QApplication
from qasync import QEventLoop

from core.config import load_config
from core.types import OperatingMode

_START_MODES = {
    "voice": OperatingMode.VOICE,
    "autonomous": OperatingMode.AUTONOMOUS,
    "line-following": OperatingMode.LINE_FOLLOWING,
    "color-reaction": OperatingMode.COLOR_REACTION,
    "ai": OperatingMode.AI_PROGRAMMING,
    "manual": OperatingMode.MANUAL,
}


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Robot X Studio")
    parser.add_argument(
        "--simulate",
        action="store_true",
        help="Run against a simulated robot link instead of real Bluetooth hardware.",
    )
    parser.add_argument(
        "--smoke-check",
        action="store_true",
        help="Run the simulated startup/safety checks and exit (also works in packaged builds).",
    )
    parser.add_argument(
        "--start-mode",
        choices=sorted(_START_MODES),
        default="voice",
        help="Operating mode to start in (default: voice).",
    )
    parser.add_argument(
        "--config",
        default=None,
        help="Path to a config.json file (default: ./config.json).",
    )
    parser.add_argument(
        "--log-level",
        default=None,
        help="Override the configured log level (DEBUG, INFO, WARNING, ...).",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    config = load_config(args.config)
    logging.basicConfig(
        level=getattr(logging, (args.log_level or config.log_level).upper(), logging.INFO),
        format="%(asctime)s %(levelname)-8s %(name)s: %(message)s",
    )

    app = QApplication(sys.argv[:1])
    loop = QEventLoop(app)
    asyncio.set_event_loop(loop)

    # Imported after QApplication exists, since constructing widgets requires it.
    from ui.dashboard import MainWindow

    window = MainWindow(
        config,
        simulate=args.simulate or args.smoke_check,
        start_mode=OperatingMode.MANUAL if args.smoke_check else _START_MODES[args.start_mode],
    )
    window.show()

    with loop:
        if args.smoke_check:
            from tools_smoke_check import run_checks

            try:
                loop.run_until_complete(run_checks(window))
            finally:
                loop.run_until_complete(window.link.disconnect())
                window.close()
            return 0
        return loop.run_forever()


if __name__ == "__main__":
    raise SystemExit(main())
