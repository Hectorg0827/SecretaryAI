#!/usr/bin/env python3
"""Build the QuickBooks Desktop connector and stage it for the desktop installer.

    python scripts/build_qb_connector.py            # build + selfcheck + stage
    python scripts/build_qb_connector.py --no-stage # build + selfcheck only

Steps:
  1. PyInstaller builds connector/connector.spec into a single executable.
  2. The executable runs ``--selfcheck`` (loads the Conductor adapter from
     inside the frozen bundle; fails the build if it cannot).
  3. It is copied to desktop/src-tauri/resources/, where
     desktop/src-tauri/tauri.windows.conf.json bundles it into the Windows
     installer and desktop/src-tauri/src/connector.rs launches it.

Nothing here signs, uploads or publishes anything. Requires ``pyinstaller``
and connector/requirements.txt in the current Python environment.
"""
from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SPEC = ROOT / "connector" / "connector.spec"
STAGE_DIR = ROOT / "desktop" / "src-tauri" / "resources"
EXE_NAME = "SecretaryAIConnector"


def exe_filename(platform: str = sys.platform) -> str:
    return f"{EXE_NAME}.exe" if platform == "win32" else EXE_NAME


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--no-stage", action="store_true", help="do not copy into desktop resources")
    parser.add_argument("--work-dir", type=Path, help="where PyInstaller writes build/ and dist/")
    args = parser.parse_args()

    work = args.work_dir or Path(tempfile.mkdtemp(prefix="lionbi-connector-"))
    work.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [sys.executable, "-m", "PyInstaller", "--clean", "--noconfirm",
         "--distpath", str(work / "dist"), "--workpath", str(work / "build"), str(SPEC)],
        check=True,
    )
    built = work / "dist" / exe_filename()
    if not built.is_file():
        print(f"FAIL: PyInstaller did not produce {built}", file=sys.stderr)
        return 1
    check = subprocess.run([str(built), "--selfcheck"], capture_output=True, text=True)
    print(check.stdout.strip())
    if check.returncode != 0:
        print(f"FAIL: selfcheck exited {check.returncode}\n{check.stderr}", file=sys.stderr)
        return 1
    if not args.no_stage:
        STAGE_DIR.mkdir(parents=True, exist_ok=True)
        target = STAGE_DIR / exe_filename()
        shutil.copy2(built, target)
        print(f"Staged {target.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
