"""Build a native, self-contained desktop archive with PyInstaller."""
from __future__ import annotations

import argparse
import importlib.metadata
import json
import shutil
import subprocess
import sys
from urllib.request import Request, urlopen
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--platform", choices=("mac", "windows"), required=True)
    args = parser.parse_args()
    if (args.platform == "mac") != (sys.platform == "darwin"):
        parser.error("Build on the target OS; PyInstaller cannot cross-compile.")
    source = ROOT / args.platform
    build = ROOT / "build" / args.platform
    dist = ROOT / "dist" / args.platform
    legal = build / "legal"
    legal.mkdir(parents=True, exist_ok=True)
    for name in ("LICENSE", "THIRD_PARTY_NOTICES.md"):
        shutil.copy2(ROOT / name, legal / name)
    for distribution in importlib.metadata.distributions():
        for file in distribution.files or ():
            if any(part.lower().startswith(("license", "licence", "copying", "notice", "lgpl", "gpl", "copyright"))
                   for part in file.parts):
                original = distribution.locate_file(file)
                if original.is_file():
                    target = legal / distribution.metadata["Name"] / file
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(original, target)
    # pygame wheels omit the license texts for their bundled SDL libraries.
    pygame_version = importlib.metadata.version("pygame")
    request = Request(
        f"https://api.github.com/repos/pygame/pygame/contents/docs/licenses?ref={pygame_version}",
        headers={"User-Agent": "Robot-X-Studio-build"},
    )
    with urlopen(request, timeout=30) as response:
        licenses = json.load(response)
    pygame_legal = legal / "pygame" / "bundled-libraries"
    pygame_legal.mkdir(parents=True, exist_ok=True)
    for item in licenses:
        if item["type"] == "file" and item["name"].startswith("LICENSE."):
            with urlopen(item["download_url"], timeout=30) as response:
                (pygame_legal / item["name"]).write_bytes(response.read())
    command = [
        sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--windowed",
        "--name", "Robot X Studio", "--distpath", str(dist), "--workpath", str(build / "work"),
        "--specpath", str(build), "--paths", str(source),
        "--add-data", f"{source / 'config.json'}:.",
        "--add-data", f"{legal}:legal",
        "--collect-all", "vosk", "--collect-all", "sounddevice",
        "--collect-all", "_sounddevice_data", "--collect-all", "pygame",
        "--collect-submodules", "bleak",
    ]
    for module in ("PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets", "PySide6.QtQml",
                   "PySide6.QtQuick", "PySide6.QtPdf", "PySide6.QtNetworkAuth"):
        command.extend(("--exclude-module", module))
    if args.platform == "mac":
        command.extend(("--osx-bundle-identifier", "com.alextsumarau.robotxstudio"))
    command.append(str(source / "main.py"))
    subprocess.run(command, check=True)
    if args.platform == "mac":
        import plistlib

        app = dist / "Robot X Studio.app"
        plist_path = app / "Contents" / "Info.plist"
        with plist_path.open("rb") as handle:
            plist = plistlib.load(handle)
        plist["NSBluetoothAlwaysUsageDescription"] = "Connect to your Apitor Robot X."
        plist["NSMicrophoneUsageDescription"] = "Listen for offline robot voice commands."
        with plist_path.open("wb") as handle:
            plistlib.dump(plist, handle)
        subprocess.run(["codesign", "--force", "--deep", "--sign", "-", str(app)], check=True)
        archive = ROOT / "dist" / "Robot-X-Studio-macOS.zip"
        subprocess.run(["ditto", "-c", "-k", "--sequesterRsrc", "--keepParent",
                        str(app), str(archive)], check=True)
    else:
        shutil.make_archive(str(ROOT / "dist" / "Robot-X-Studio-Windows"), "zip",
                            root_dir=dist, base_dir="Robot X Studio")


if __name__ == "__main__":
    main()
