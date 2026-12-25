# Third-Party Notices

This project includes third-party dependencies with their own licenses.

The project `LICENSE` file applies to this repository's original code only; the dependencies below remain under their respective licenses.

## Runtime dependencies (mac/requirements.txt, windows/requirements.txt)

| Dependency | License | Upstream |
|---|---|---|
| PySide6 | `LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only` | https://pyside.org |
| qasync | `BSD-2-Clause` | https://github.com/CabbageDevelopment/qasync |
| vosk | `Apache-2.0` (via package classifiers) | https://github.com/alphacep/vosk-api |
| sounddevice | `MIT` | https://python-sounddevice.readthedocs.io/ |
| bleak | `MIT` | https://github.com/hbldh/bleak |
| apitor-ble | `MIT` | https://github.com/kaxpur/apitor-ble |
| openai | `Apache-2.0` | https://github.com/openai/openai-python |
| python-dotenv | `BSD-3-Clause` | https://github.com/theskumar/python-dotenv |
| pygame (including SDL components) | `LGPL-2.1-or-later` (pygame); bundled libraries retain their own licenses | https://www.pygame.org |

## Notes

- These notices are based on dependency metadata from the current development environment.
- Before distributing binaries/installers, include required third-party license texts in your distribution and/or legal/about screen.
- Pay special attention to Qt/PySide6 obligations when distributing desktop binaries.

