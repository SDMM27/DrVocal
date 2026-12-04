import importlib.util
from pathlib import Path

_spec = importlib.util.spec_from_file_location(
    "install_autostart", Path(__file__).parent.parent / "tools" / "install_autostart.py"
)
install_autostart = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(install_autostart)

ROOT = Path("D:/Jeux/DrVocal")


def test_autostart_command_uses_pythonw():
    exe, arguments = install_autostart.autostart_command(ROOT)
    assert exe == str(ROOT / ".venv" / "Scripts" / "pythonw.exe")
    assert arguments == "-m drvocal"


def test_register_script_describes_logon_task():
    script = install_autostart.register_script(ROOT)
    assert "-AtLogOn" in script and "'PT30S'" in script
    assert f"-WorkingDirectory '{ROOT}'" in script
    assert "-RunLevel Limited" in script
    assert "-ExecutionTimeLimit ([TimeSpan]::Zero)" in script
    assert "-AllowStartIfOnBatteries" in script and "-DontStopIfGoingOnBatteries" in script
    assert "-MultipleInstances IgnoreNew" in script
    assert "-TaskName 'DrVocal'" in script and "-Force" in script


def test_register_script_quotes_apostrophes():
    script = install_autostart.register_script(Path("D:/L'ami/DrVocal"))
    assert "L''ami" in script


def test_unregister_script_targets_task():
    script = install_autostart.unregister_script()
    assert "Unregister-ScheduledTask -TaskName 'DrVocal'" in script and "'removed'" in script
