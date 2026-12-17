import os
import sys
from pathlib import Path

from PyInstaller.__main__ import run


def main() -> None:
    if sys.platform != "win32":
        raise SystemExit("請在 Windows 製作 DAM-Test.exe。")
    project = Path(__file__).resolve().parent
    build = project / "build"
    os.environ.setdefault("PYINSTALLER_CONFIG_DIR", str(build / "cache"))
    run([
        "--name", "DAM-Test",
        "--onefile", "--console", "--noconfirm",
        "--specpath", str(build),
        "--workpath", str(build / "pyinstaller"),
        "--distpath", str(project),
        "--add-data", f"{project / 'templates'};templates",
        "--add-data", f"{project / 'static'};static",
        str(project / "launcher.py"),
    ])


if __name__ == "__main__":
    main()
