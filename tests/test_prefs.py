from drvocal.prefs import Prefs


def test_defaults(tmp_path):
    prefs = Prefs(tmp_path / "prefs.json")
    assert prefs.voice is None
    assert prefs.silent is False


def test_roundtrip(tmp_path):
    path = tmp_path / "prefs.json"
    prefs = Prefs(path)
    prefs.voice = "tom"
    prefs.silent = True
    again = Prefs(path)
    assert again.voice == "tom"
    assert again.silent is True


def test_corrupt_file(tmp_path):
    path = tmp_path / "prefs.json"
    path.write_text("{pas du json", encoding="utf-8")
    prefs = Prefs(path)
    assert prefs.voice is None
    assert prefs.silent is False
