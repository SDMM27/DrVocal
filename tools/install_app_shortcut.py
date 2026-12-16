"""Cree (ou retire) le raccourci « Dr Vocal » sur le bureau, comme une application.

    uv run python tools/install_app_shortcut.py            # cree le raccourci
    uv run python tools/install_app_shortcut.py --remove   # le retire

Double-clic : lance l'assistant sans console (pythonw.exe), avec l'icone micro de la zone de
notification. Une deuxieme instance est refusee par Dr Vocal lui-meme. L'icone .ico est ecrite
dans data/ (ignore par git). Le bureau reel est demande a Windows (il peut etre dans OneDrive).
Pour l'epingler : clic droit sur le raccourci > Afficher d'autres options > Epingler a la barre des taches.
"""
from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from drvocal.tray import make_icon_image  # noqa: E402

SHORTCUT_NAME = "Dr Vocal.lnk"
ICON_SIZES = [(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]
_DESKTOP = "[Environment]::GetFolderPath('Desktop')"


def shortcut_target(root: Path) -> tuple[str, str]:
    """(cible, arguments) du raccourci (fonction pure)."""
    return str(root / ".venv" / "Scripts" / "pythonw.exe"), "-m drvocal"


def icon_path(root: Path) -> Path:
    return root / "data" / "drvocal.ico"


def write_icon(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    make_icon_image(256).save(path, format="ICO", sizes=ICON_SIZES)
    return path


def _ps_quote(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _powershell(script: str) -> str:
    done = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                          capture_output=True, text=True, encoding="utf-8", check=True)
    return done.stdout.strip()


def install(root: Path = ROOT) -> str:
    target, arguments = shortcut_target(root)
    icon = write_icon(icon_path(root))
    script = (
        f"$lnk = Join-Path ({_DESKTOP}) {_ps_quote(SHORTCUT_NAME)}; "
        "$s = (New-Object -ComObject WScript.Shell).CreateShortcut($lnk); "
        f"$s.TargetPath = {_ps_quote(target)}; $s.Arguments = {_ps_quote(arguments)}; "
        f"$s.WorkingDirectory = {_ps_quote(str(root))}; $s.Description = 'Lancer Dr Vocal'; "
        f"$s.IconLocation = {_ps_quote(str(icon) + ',0')}; $s.Save(); $lnk"
    )
    return _powershell(script)


def remove() -> bool:
    script = (
        f"$lnk = Join-Path ({_DESKTOP}) {_ps_quote(SHORTCUT_NAME)}; "
        "if (Test-Path -LiteralPath $lnk) { Remove-Item -LiteralPath $lnk; 'removed' }"
    )
    return _powershell(script) == "removed"


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--remove", action="store_true", help="retire le raccourci du bureau")
    args = ap.parse_args()
    if args.remove:
        print("retire" if remove() else "rien a retirer")
    else:
        print(f"cree : {install()}")


if __name__ == "__main__":
    main()
