import importlib.util
from pathlib import Path

from PIL import Image

_spec = importlib.util.spec_from_file_location(
    "install_app_shortcut", Path(__file__).parent.parent / "tools" / "install_app_shortcut.py"
)
install_app_shortcut = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(install_app_shortcut)


def test_shortcut_launches_the_assistant_without_console():
    target, arguments = install_app_shortcut.shortcut_target(Path("D:/Jeux/DrVocal"))
    assert target == str(Path("D:/Jeux/DrVocal") / ".venv" / "Scripts" / "pythonw.exe")
    assert arguments == "-m drvocal"


def test_icon_is_written_with_a_large_size(tmp_path):
    path = install_app_shortcut.write_icon(tmp_path / "data" / "drvocal.ico")
    with Image.open(path) as ico:
        assert (256, 256) in ico.info["sizes"]
        assert (16, 16) in ico.info["sizes"]
