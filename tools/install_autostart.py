"""Lance Dr Vocal a l'ouverture de session Windows (tache planifiee utilisateur, sans droits admin).

    uv run python tools/install_autostart.py            # installe
    uv run python tools/install_autostart.py --remove   # retire

La tache `DrVocal` demarre 30 s apres l'ouverture de session (pythonw.exe : pas de console). La cle Run, peu fiable,
n'est plus utilisee : l'ancienne valeur est supprimee a l'installation. Journal : LOCALAPPDATA/DrVocal/logs/drvocal.log.
"""
from __future__ import annotations

import argparse
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
VALUE_NAME = "DrVocal"
TASK_NAME = "DrVocal"
LOGON_DELAY = "PT30S"


def autostart_command(root: Path) -> tuple[str, str]:
    """(executable, arguments) de la tache (fonction pure)."""
    return str(root / ".venv" / "Scripts" / "pythonw.exe"), "-m drvocal"


def _ps_quote(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _powershell(script: str) -> str:
    done = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                          capture_output=True, text=True, encoding="utf-8", check=True)
    return done.stdout.strip()


def register_script(root: Path) -> str:
    """Script PowerShell qui (re)cree la tache planifiee (fonction pure)."""
    exe, arguments = autostart_command(root)
    return (
        "$user = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name; "
        "$trigger = New-ScheduledTaskTrigger -AtLogOn -User $user; "
        f"$trigger.Delay = {_ps_quote(LOGON_DELAY)}; "
        f"$action = New-ScheduledTaskAction -Execute {_ps_quote(exe)} -Argument {_ps_quote(arguments)} "
        f"-WorkingDirectory {_ps_quote(str(root))}; "
        "$principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited; "
        "$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries "
        "-ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew; "
        f"Register-ScheduledTask -TaskName {_ps_quote(TASK_NAME)} -Trigger $trigger -Action $action "
        "-Principal $principal -Settings $settings -Force | Out-Null"
    )


def unregister_script() -> str:
    """Script PowerShell qui supprime la tache si elle existe, et affiche `removed` (fonction pure)."""
    return (
        f"if (Get-ScheduledTask -TaskName {_ps_quote(TASK_NAME)} -ErrorAction SilentlyContinue) "
        f"{{ Unregister-ScheduledTask -TaskName {_ps_quote(TASK_NAME)} -Confirm:$false; 'removed' }}"
    )


def remove_run_value() -> bool:
    """Supprime l'ancienne valeur de la cle Run ; False si elle n'existait pas."""
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
            winreg.DeleteValue(key, VALUE_NAME)
    except FileNotFoundError:
        return False
    return True


def install(root: Path = ROOT) -> str:
    _powershell(register_script(root))
    remove_run_value()  # evite un double lancement
    exe, arguments = autostart_command(root)
    return f'"{exe}" {arguments}'


def remove() -> bool:
    removed = _powershell(unregister_script()) == "removed"
    return remove_run_value() or removed


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--remove", action="store_true", help="retire le lancement au demarrage")
    args = ap.parse_args()
    if args.remove:
        print("retire" if remove() else "rien a retirer")
    else:
        print(f"installe (tache {TASK_NAME}, 30 s apres l'ouverture de session) : {install()}")


if __name__ == "__main__":
    main()
