"""Build the standalone Expenses daemon that the MCP downloads need.

The desktop installer starts the backend through Electron. The macOS MCP zip and the standalone
Windows MCP download have no Electron shell, so this script freezes the same `yoraito-expenses`
CLI with PyInstaller. A user runs `yoraito-expenses serve` once, then points the MCP client at the
daemon on 127.0.0.1:8787.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def run(cmd: list[str], cwd: Path) -> None:
    print(f"\n> {' '.join(cmd)}   (in {cwd})", flush=True)
    subprocess.run(cmd, cwd=str(cwd), check=True)


def main() -> None:
    ap = argparse.ArgumentParser(description="Build the standalone yoraito-expenses daemon.")
    ap.add_argument("--dist", default=str(ROOT / "release"), help="folder for the one-file binary")
    ap.add_argument("--work", default=str(ROOT / "desktop" / "stage" / "_pyinstaller_daemon"))
    args = ap.parse_args()

    try:
        import PyInstaller  # noqa: F401
    except ImportError:
        sys.exit("PyInstaller is missing in this Python. Install the dev extra.")

    dist = Path(args.dist).resolve()
    work = Path(args.work).resolve()
    dist.mkdir(parents=True, exist_ok=True)
    work.mkdir(parents=True, exist_ok=True)
    static = ROOT / "src" / "yoraito_expenses" / "static"
    if not (static / "index.html").is_file():
        sys.exit(f"The web interface is missing: {static / 'index.html'}")

    cmd = [
        sys.executable, "-m", "PyInstaller",
        "--onefile", "--console", "--noconfirm", "--clean",
        "--name", "yoraito-expenses",
        "--distpath", str(dist), "--workpath", str(work), "--specpath", str(work),
        "--paths", str(ROOT / "src"),
        "--add-data", f"{static}{os.pathsep}yoraito_expenses/static",
        "--hidden-import", "uvicorn",
        "--hidden-import", "yoraito_expenses.daemon",
        "--collect-submodules", "yoraito_expenses",
        "--collect-submodules", "uvicorn",
        "--collect-all", "rapidocr",
        str(ROOT / "packaging" / "expenses_cli.py"),
    ]
    run(cmd, ROOT)
    exe = dist / ("yoraito-expenses.exe" if sys.platform == "win32" else "yoraito-expenses")
    if not exe.is_file():
        sys.exit(f"The daemon was not built: {exe}")
    print(f"\nDaemon : {exe}")
    print(f"Size   : {exe.stat().st_size:,} bytes")


if __name__ == "__main__":
    main()
