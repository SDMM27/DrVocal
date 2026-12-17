from pathlib import Path

from drvocal.voices import list_voices, resolve_voice, spoken_name


def _touch(d: Path, *names: str) -> None:
    for n in names:
        (d / n).write_bytes(b"")


def test_list_voices(tmp_path):
    _touch(tmp_path, "fr_FR-tom-medium.onnx", "fr_FR-siwis-low.onnx", "fr_FR-siwis-medium.onnx", "notes.txt",
           "fr_FR-tom-medium.onnx.json")
    assert list_voices(tmp_path) == {"tom": tmp_path / "fr_FR-tom-medium.onnx",
                                     "siwis": tmp_path / "fr_FR-siwis-medium.onnx"}


def test_list_voices_missing_dir(tmp_path):
    assert list_voices(tmp_path / "absent") == {}


def test_spoken_name():
    assert spoken_name(Path("models/piper/fr_FR-tom-medium.onnx")) == "Tom"


def test_resolve_missing_falls_back(tmp_path):
    default = tmp_path / "fr_FR-siwis-medium.onnx"
    _touch(tmp_path, "fr_FR-tom-medium.onnx")
    voices = {"tom": tmp_path / "fr_FR-tom-medium.onnx"}
    assert resolve_voice("gilles", voices, default) == default
    assert resolve_voice(None, voices, default) == default
    assert resolve_voice("tom", voices, default) == voices["tom"]


def test_resolve_deleted_file_falls_back(tmp_path):
    default = tmp_path / "fr_FR-siwis-medium.onnx"
    assert resolve_voice("tom", {"tom": tmp_path / "fr_FR-tom-medium.onnx"}, default) == default


def test_russian_voice_for():
    from drvocal.voices import RUSSIAN_VOICES, russian_voice_for

    assert RUSSIAN_VOICES == {"female": "ru-RU-SvetlanaNeural", "male": "ru-RU-DmitryNeural"}
    assert russian_voice_for("fr-FR-RemyMultilingualNeural") == "ru-RU-DmitryNeural"
    assert russian_voice_for("fr-FR-HenriNeural") == "ru-RU-DmitryNeural"
    assert russian_voice_for("fr-FR-VivienneMultilingualNeural") == "ru-RU-SvetlanaNeural"
    assert russian_voice_for(Path("fr_FR-siwis-medium.onnx")) == "ru-RU-SvetlanaNeural"
