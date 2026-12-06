from pathlib import Path

from drvocal.voices import list_voices, resolve_voice, spoken_name


def test_online_voices_listed_only_when_enabled(tmp_path):
    (tmp_path / "fr_FR-tom-medium.onnx").touch()
    assert set(list_voices(tmp_path)) == {"tom"}
    voices = list_voices(tmp_path, online=True)
    assert voices["remy"] == "fr-FR-RemyMultilingualNeural" and voices["tom"] == tmp_path / "fr_FR-tom-medium.onnx"


def test_online_spoken_name_keeps_accent():
    assert spoken_name("fr-FR-RemyMultilingualNeural") == "Rémy"
    assert spoken_name(Path("fr_FR-tom-medium.onnx")) == "Tom"


def test_resolve_online_preference_without_file(tmp_path):
    voices = list_voices(tmp_path, online=True)
    assert resolve_voice("denise", voices, tmp_path / "x.onnx") == "fr-FR-DeniseNeural"
