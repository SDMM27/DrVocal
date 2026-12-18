import unicodedata
import wave
from pathlib import Path

import numpy as np
import pytest

from drvocal.audio.stt import MAX_TOKENS, Transcriber, max_new_tokens

FIXTURES = Path(__file__).parent / "fixtures"


def load_wav(name: str) -> np.ndarray:
    with wave.open(str(FIXTURES / name), "rb") as w:
        assert w.getframerate() == 16000 and w.getnchannels() == 1
        return np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)


def normalise(text: str) -> str:
    text = unicodedata.normalize("NFD", text.lower())
    return "".join(c for c in text if unicodedata.category(c) != "Mn")


def test_model_is_not_loaded_until_first_use():
    t = Transcriber("small", "cpu")
    assert not t.loaded


def test_transcribes_french_with_beam_search_without_vad():
    seen = {}

    class Segment:
        text = " Lance MC Pao "

    class Model:
        def transcribe(self, samples, **kwargs):
            seen.update(kwargs)
            return [Segment()], None

    t = Transcriber("small", "cpu")
    t._model = Model()
    assert t.transcribe(np.zeros(1600, dtype=np.int16)) == "Lance MC Pao"
    assert seen["language"] == "fr" and seen["beam_size"] == 5 and seen["vad_filter"] is False
    # une seule passe bornee : une transcription qui deraille ne tourne plus une minute
    assert seen["temperature"] == 0.0 and seen["condition_on_previous_text"] is False
    assert seen["max_new_tokens"] == max_new_tokens(1600)


def test_token_budget_grows_with_audio_and_is_capped():
    assert max_new_tokens(16000 * 5) == 24 + 40  # commande de 5 s
    assert max_new_tokens(16000 * 2) < max_new_tokens(16000 * 10)
    assert max_new_tokens(16000 * 120) == MAX_TOKENS  # dictee longue : plafond par fenetre de 30 s


def test_unload_releases_model():
    t = Transcriber("small", "cpu")
    t._model = object()
    assert t.loaded
    t.unload()
    assert not t.loaded


def test_preload_loads_once_even_when_racing_a_transcription(monkeypatch):
    import threading
    import time

    import faster_whisper

    built = []

    class FakeModel:
        def __init__(self, *args, **kwargs):
            time.sleep(0.05)
            built.append(self)

    monkeypatch.setattr(faster_whisper, "WhisperModel", FakeModel)
    t = Transcriber("small", "cpu")
    threads = [threading.Thread(target=t.preload) for _ in range(4)]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    assert t.loaded
    assert len(built) == 1


def fake_whisper(monkeypatch, fail_on_cuda: bool):
    import faster_whisper

    built = []

    class FakeModel:
        def __init__(self, name, device, compute_type):
            built.append((device, compute_type))
            self.device = device

        def transcribe(self, samples, **kwargs):
            if fail_on_cuda and self.device == "cuda":
                raise RuntimeError("Library cublas64_12.dll is not found or cannot be loaded")
            return [], None

    monkeypatch.setattr(faster_whisper, "WhisperModel", FakeModel)
    return built


def test_cuda_uses_int8_float16_and_warms_up_at_preload(monkeypatch):
    built = fake_whisper(monkeypatch, fail_on_cuda=False)
    t = Transcriber("small", "cuda")
    t.preload()
    assert built == [("cuda", "int8_float16")]


def test_cuda_failure_falls_back_to_cpu(monkeypatch):
    built = fake_whisper(monkeypatch, fail_on_cuda=True)
    t = Transcriber("small", "cuda")
    t.preload()
    assert built == [("cuda", "int8_float16"), ("cpu", "int8")]
    assert t.transcribe(np.zeros(1600, dtype=np.int16)) == ""


@pytest.mark.slow
def test_transcribes_french_fixture():
    t = Transcriber("small", "cpu")
    text = t.transcribe(load_wav("mets_daft_punk.wav"))
    t.unload()
    assert "daft punk" in normalise(text)


def _model_recording(seen):
    class Segment:
        text = "ok"

    class Model:
        def transcribe(self, samples, **kwargs):
            seen.update(kwargs)
            return [Segment()], None

    return Model()


def test_hotwords_are_passed_to_the_model():
    seen = {}
    t = Transcriber("small", "cpu", hotwords=lambda: "Daft Punk, alex")
    t._model = _model_recording(seen)
    t.transcribe(np.zeros(1600, dtype=np.int16))
    assert seen["hotwords"] == "Daft Punk, alex"


def test_empty_hotwords_are_not_passed():
    seen = {}
    t = Transcriber("small", "cpu", hotwords=lambda: "")
    t._model = _model_recording(seen)
    t.transcribe(np.zeros(1600, dtype=np.int16))
    assert "hotwords" not in seen


def test_failing_hotwords_provider_still_transcribes():
    seen = {}

    def boom():
        raise RuntimeError("fournisseur")

    t = Transcriber("small", "cpu", hotwords=boom)
    t._model = _model_recording(seen)
    assert t.transcribe(np.zeros(1600, dtype=np.int16)) == "ok"
    assert "hotwords" not in seen


def _recording_transcriber(hotwords=None):
    seen = {}

    class Model:
        def transcribe(self, samples, **kwargs):
            seen.update(kwargs)
            return [], None

    t = Transcriber("small", "cpu", hotwords=hotwords)
    t._model = Model()
    return t, seen


def test_transcribe_uses_current_language():
    t, seen = _recording_transcriber()
    t.language = "ru"
    t.transcribe(np.zeros(1600, dtype=np.int16))
    assert seen["language"] == "ru"


def test_transcribe_language_argument_wins():
    t, seen = _recording_transcriber()
    t.language = "ru"
    t.transcribe(np.zeros(1600, dtype=np.int16), language="fr")
    assert seen["language"] == "fr"


def test_russian_skips_hotwords():
    t, seen = _recording_transcriber(hotwords=lambda: "MCPOW")
    t.language = "ru"
    t.transcribe(np.zeros(1600, dtype=np.int16))
    assert "hotwords" not in seen


def _detecting_transcriber(probs):
    seen = {}

    class Model:
        def detect_language(self, samples):
            return probs[0][0], probs[0][1], probs

        def transcribe(self, samples, **kwargs):
            seen.update(kwargs)
            return [], None

    t = Transcriber("small", "cpu", hotwords=lambda: "MCPOW")
    t._model = Model()
    return t, seen


def test_russian_mode_detects_french():
    t, seen = _detecting_transcriber([("fr", 0.8), ("ru", 0.1)])
    t.language = "fr,ru"
    t.transcribe(np.zeros(1600, dtype=np.int16))
    assert seen["language"] == "fr" and seen["hotwords"] == "MCPOW"


def test_russian_mode_ignores_languages_outside_the_candidates():
    t, seen = _detecting_transcriber([("uk", 0.6), ("ru", 0.3), ("fr", 0.05)])
    t.language = "fr,ru"
    t.transcribe(np.zeros(1600, dtype=np.int16))
    assert seen["language"] == "ru" and "hotwords" not in seen
