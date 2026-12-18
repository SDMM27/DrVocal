import asyncio
import threading

import numpy as np

from drvocal.audio.tts import Speaker

AUDIO = np.zeros(100, dtype=np.int16)


async def test_say_synthesizes_then_plays_off_loop(tmp_path):
    threads = []
    played = []

    def synth(text):
        threads.append(threading.current_thread())
        return AUDIO, 22050

    speaker = Speaker(tmp_path / "v.onnx", synth=synth, play=lambda a, r: played.append((len(a), r)))
    await speaker.say("bonjour")
    assert played == [(100, 22050)]
    assert threads[0] is not threading.main_thread()


async def test_tts_missing_voice_is_silent(tmp_path, caplog):
    played = []
    speaker = Speaker(tmp_path / "absente.onnx", play=lambda a, r: played.append(1))
    await speaker.say("bonjour")
    assert played == []
    assert "absente" in caplog.text


async def test_say_never_raises(tmp_path):
    def boom(_text):
        raise RuntimeError("piper casse")

    await Speaker(tmp_path / "v.onnx", synth=boom, play=lambda a, r: None).say("bonjour")


async def test_one_sentence_at_a_time(tmp_path):
    active = 0
    peak = 0

    def play(a, r):
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        threading.Event().wait(0.02)
        active -= 1

    speaker = Speaker(tmp_path / "v.onnx", synth=lambda t: (AUDIO, 1), play=play)
    await asyncio.wait_for(asyncio.gather(speaker.say("a"), speaker.say("b")), 5)
    assert peak == 1


async def test_set_voice_reloads(tmp_path):
    speaker = Speaker(tmp_path / "a.onnx", synth=lambda t: (AUDIO, 1), play=lambda a, r: None)
    speaker._voice = (tmp_path / "a.onnx", object())
    speaker.set_voice(tmp_path / "b.onnx")
    assert speaker.voice_path == tmp_path / "b.onnx"
    assert speaker._voice is None


async def test_speaking_flag(tmp_path):
    seen = []
    speaker = Speaker(tmp_path / "v.onnx", synth=lambda t: (AUDIO, 1), play=lambda a, r: seen.append(speaker.speaking))
    assert not speaker.speaking
    await speaker.say("bonjour")
    assert seen == [True]
    assert not speaker.speaking


def test_stop_calls_hook(tmp_path):
    stopped = []
    Speaker(tmp_path / "v.onnx", play=lambda a, r: None, stop=lambda: stopped.append(1)).stop()
    assert stopped == [1]


async def test_volume_scales_samples_and_keeps_dtype(tmp_path):
    played = []
    loud = np.array([1000, -1000, 32767, -32768], dtype=np.int16)
    speaker = Speaker(tmp_path / "v.onnx", synth=lambda t: (loud, 22050), play=lambda a, r: played.append(a),
                      volume=0.5)
    await speaker.say("bonjour")
    assert played[0].dtype == np.int16
    assert played[0].tolist() == [500, -500, 16383, -16384]


async def test_volume_zero_is_silent_and_full_is_untouched(tmp_path):
    played = []
    loud = np.array([1000, -1000], dtype=np.int16)
    for volume in (0.0, 1.0):
        speaker = Speaker(tmp_path / "v.onnx", synth=lambda t: (loud, 22050), play=lambda a, r: played.append(a),
                          volume=volume)
        await speaker.say("bonjour")
    assert played[0].tolist() == [0, 0] and played[1].tolist() == [1000, -1000]


async def test_volume_on_float_samples_is_clipped(tmp_path):
    played = []
    samples = np.array([0.5, -0.8], dtype=np.float32)
    speaker = Speaker(tmp_path / "v.onnx", synth=lambda t: (samples, 22050), play=lambda a, r: played.append(a),
                      volume=0.5)
    await speaker.say("bonjour")
    assert played[0].dtype == np.float32 and np.allclose(played[0], [0.25, -0.4])


async def test_online_voice_is_used_for_string_voices(tmp_path):
    played, asked = [], []

    def online(voice, text, cache=True):
        asked.append((voice, text))
        return np.zeros(10, dtype=np.float32), 24000

    speaker = Speaker("fr-FR-DeniseNeural", synth=lambda t: (AUDIO, 1), play=lambda a, r: played.append(r),
                      online=online, fallback=tmp_path / "v.onnx")
    await speaker.say("bonjour")
    assert asked == [("fr-FR-DeniseNeural", "bonjour")] and played == [24000]


async def test_online_failure_falls_back_to_piper(tmp_path, caplog):
    played = []

    def offline(voice, text, cache=True):
        raise OSError("pas de reseau")

    speaker = Speaker("fr-FR-DeniseNeural", synth=lambda t: (AUDIO, 22050), play=lambda a, r: played.append(r),
                      online=offline, fallback=tmp_path / "v.onnx")
    await speaker.say("bonjour")
    assert played == [22050]
    assert "repli sur Piper" in caplog.text


async def test_online_voice_never_checks_a_file(tmp_path):
    played = []
    speaker = Speaker("fr-FR-DeniseNeural", play=lambda a, r: played.append(r),
                      online=lambda v, t, cache=True: (np.zeros(10, dtype=np.float32), 24000))
    await speaker.say("bonjour")
    assert played == [24000]


def _mp3() -> bytes:
    import io

    import av

    out = io.BytesIO()
    with av.open(out, mode="w", format="mp3") as box:
        stream = box.add_stream("mp3", rate=24000)
        frame = av.AudioFrame.from_ndarray(np.zeros((1, 2400), dtype=np.float32), format="fltp", layout="mono")
        frame.sample_rate = 24000
        for packet in stream.encode(frame):
            box.mux(packet)
        for packet in stream.encode(None):
            box.mux(packet)
    return out.getvalue()


def test_edge_synth_caches_short_phrases(tmp_path):
    from drvocal.audio.tts import edge_synth

    mp3, calls = _mp3(), []

    def fetch(voice, text):
        calls.append(text)
        return mp3

    synth = edge_synth(tmp_path, fetch=fetch)
    audio, rate = synth("fr-FR-DeniseNeural", "Je lance la musique.")
    again, _ = synth("fr-FR-DeniseNeural", "Je lance la musique.")
    synth("fr-FR-DeniseNeural", "x" * 200)
    synth("fr-FR-DeniseNeural", "x" * 200)
    assert rate == 24000 and audio.dtype == np.float32 and len(again) == len(audio)
    assert calls == ["Je lance la musique.", "x" * 200, "x" * 200]
    assert len(list(tmp_path.glob("*.mp3"))) == 1


async def test_stop_during_synthesis_skips_playback(tmp_path):
    played = []
    speaker: Speaker

    def online(voice, text, cache=True):
        speaker.stop()  # touche pressee pendant le chargement de la voix en ligne
        return np.zeros(10, dtype=np.float32), 24000

    speaker = Speaker("fr-FR-DeniseNeural", play=lambda a, r: played.append(r), stop=lambda: None, online=online)
    await speaker.say("une longue reponse")
    assert played == []
    speaker._online = lambda v, t, cache=True: (np.zeros(10, dtype=np.float32), 24000)
    await speaker.say("phrase suivante")
    assert played == [24000]


def test_split_sentences_keeps_short_text_whole_and_merges_tiny_parts():
    from drvocal.audio.tts import split_sentences

    assert split_sentences("Oui. Je lance la musique.") == ["Oui. Je lance la musique."]
    long = "Oui. Paris est la capitale de la France depuis longtemps. Elle compte deux millions d'habitants. Voila."
    assert split_sentences(long) == [
        "Oui. Paris est la capitale de la France depuis longtemps.",
        "Elle compte deux millions d'habitants. Voila.",
    ]


async def test_long_answer_is_spoken_sentence_by_sentence(tmp_path):
    asked, played = [], []

    def online(voice, text, cache=True):
        asked.append((text, cache))
        return np.zeros(10, dtype=np.float32), 24000

    speaker = Speaker("fr-FR-DeniseNeural", play=lambda a, r: played.append(r), online=online)
    await speaker.say("Premiere phrase assez longue pour rester seule. Deuxieme phrase elle aussi assez longue.")
    assert asked == [("Premiere phrase assez longue pour rester seule.", False),
                     ("Deuxieme phrase elle aussi assez longue.", False)]
    assert played == [24000, 24000]


async def test_short_phrase_goes_to_the_cache(tmp_path):
    asked = []
    speaker = Speaker("fr-FR-DeniseNeural", play=lambda a, r: None,
                      online=lambda v, t, cache=True: asked.append(cache) or (np.zeros(10, dtype=np.float32), 24000))
    await speaker.say("Je lance la musique.")
    assert asked == [True]


async def test_after_an_online_failure_piper_keeps_the_voice(tmp_path):
    calls, played = [], []

    def offline(voice, text, cache=True):
        calls.append(text)
        raise TimeoutError()

    speaker = Speaker("fr-FR-DeniseNeural", synth=lambda t: (AUDIO, 22050), play=lambda a, r: played.append(r),
                      online=offline, fallback=tmp_path / "v.onnx")
    await speaker.say("bonjour")
    await speaker.say("encore")
    assert calls == ["bonjour"] and played == [22050, 22050]
    speaker.set_voice("fr-FR-HenriNeural")  # nouvelle voix choisie : on retente le service
    await speaker.say("salut")
    assert calls == ["bonjour", "salut"]


async def test_online_timeout_is_logged_by_name(tmp_path, caplog):
    def offline(voice, text, cache=True):
        raise TimeoutError()

    speaker = Speaker("fr-FR-DeniseNeural", synth=lambda t: (AUDIO, 22050), play=lambda a, r: None,
                      online=offline, fallback=tmp_path / "v.onnx")
    await speaker.say("bonjour")
    assert "TimeoutError" in caplog.text


VIVIENNE = "fr-FR-VivienneMultilingualNeural"
SVETLANA = "ru-RU-SvetlanaNeural"


def _recorder(calls, fail_for=None):
    def online(voice, text, cache=True):
        if fail_for and voice == fail_for:
            raise OSError("pas de reseau")
        calls.append((voice, text, cache))
        return np.zeros(10, dtype=np.float32), 24000

    return online


def test_split_scripts():
    from drvocal.audio.tts import split_scripts

    text = "En russe, on dit : Привет, как дела ? Voilà."
    assert split_scripts(text) == [(False, "En russe, on dit : "), (True, "Привет, как дела ? "), (False, "Voilà.")]
    assert split_scripts("Bonjour") == [(False, "Bonjour")]
    assert split_scripts("12 !") == [(False, "12 !")]
    assert split_scripts("") == []
    assert "".join(t for _, t in split_scripts(text)) == text


async def test_cyrillic_run_goes_to_the_russian_voice(tmp_path):
    calls = []
    speaker = Speaker(VIVIENNE, play=lambda a, r: None, online=_recorder(calls), fallback=tmp_path / "v.onnx")
    await speaker.say("On dit : Привет.")
    assert [(v, t) for v, t, _ in calls] == [(VIVIENNE, "On dit : "), (SVETLANA, "Привет.")]


async def test_russian_mode_sends_each_cyrillic_sentence_whole_to_the_russian_voice(tmp_path):
    calls = []
    speaker = Speaker(VIVIENNE, play=lambda a, r: None, online=_recorder(calls), fallback=tmp_path / "v.onnx")
    speaker.set_russian(True)
    assert speaker.russian is True
    await speaker.say("Привет, Paris. Le mot veut dire bonjour.")
    assert [(v, t) for v, t, _ in calls] == [(SVETLANA, "Привет, Paris."), (VIVIENNE, "Le mot veut dire bonjour.")]


async def test_text_without_cyrillic_keeps_the_old_path(tmp_path):
    calls = []
    speaker = Speaker(VIVIENNE, play=lambda a, r: None, online=_recorder(calls), fallback=tmp_path / "v.onnx")
    await speaker.say("Bonjour tout le monde.")
    assert calls == [(VIVIENNE, "Bonjour tout le monde.", True)]


async def test_russian_voice_failure_never_reads_cyrillic_with_piper(tmp_path):
    played, piper, calls = [], [], []

    def failing(voice, text, cache=True):
        calls.append((voice, text, cache))
        if voice == SVETLANA:
            raise OSError("delai depasse")
        return np.zeros(10, dtype=np.float32), 24000

    speaker = Speaker(VIVIENNE, synth=lambda t: piper.append(t) or (AUDIO, 22050), play=lambda a, r: played.append(r),
                      online=failing, fallback=tmp_path / "v.onnx")
    await speaker.say("Привет. Bonjour tout le monde.")
    assert piper == []  # la voix Piper francaise lirait le cyrillique en charabia
    assert [v for v, _, _ in calls].count(SVETLANA) == 2  # un second essai
    assert [(v, t) for v, t, _ in calls if v == VIVIENNE] == [(VIVIENNE, "Bonjour tout le monde.")]
    assert len(played) == 1  # la phrase francaise reste dite, la voix francaise n'est pas mise hors ligne


async def test_piper_voice_in_russian_mode_uses_online_russian_voice(tmp_path):
    calls, played = [], []
    speaker = Speaker(tmp_path / "v.onnx", synth=lambda t: (AUDIO, 22050), play=lambda a, r: played.append(r),
                      online=_recorder(calls))
    await speaker.say("On dit : Привет.")  # voix Piper hors mode russe : pas de decoupage
    assert calls == [] and played == [22050]
    speaker.set_russian(True)
    await speaker.say("Привет.")
    assert [(v, t) for v, t, _ in calls] == [(SVETLANA, "Привет.")]
    speaker._online = _recorder([], fail_for=SVETLANA)
    await speaker.say("Привет.")
    assert len(played) == 2  # voix russe injoignable : rien n'est lu


async def test_slow_russian_voice_falls_back_to_the_local_russian_voice(tmp_path):
    local = tmp_path / "ru.onnx"
    local.write_bytes(b"")
    calls, russian, french_piper, played = [], [], [], []

    def online(voice, text, cache=True):
        calls.append(voice)
        if voice == SVETLANA:
            raise TimeoutError()
        return np.zeros(10, dtype=np.float32), 24000

    speaker = Speaker(VIVIENNE, synth=lambda t: french_piper.append(t) or (AUDIO, 22050),
                      play=lambda a, r: played.append(r), online=online, fallback=tmp_path / "v.onnx",
                      russian_fallback=local, russian_synth=lambda t: russian.append(t) or (AUDIO, 22050))
    speaker.set_russian(True)
    await speaker.say("Давай поговорим по-русски.")
    await speaker.say("Как дела? Bonjour tout le monde.")
    assert calls.count(SVETLANA) == 1  # un seul essai en ligne, puis la voix locale garde la parole
    assert russian == ["Давай поговорим по-русски.", "Как дела?"] and french_piper == []
    assert VIVIENNE in calls and len(played) == 3


async def test_missing_local_russian_voice_keeps_the_retry(tmp_path):
    calls = []

    def online(voice, text, cache=True):
        calls.append(voice)
        raise TimeoutError()

    speaker = Speaker(VIVIENNE, synth=lambda t: (AUDIO, 22050), play=lambda a, r: None, online=online,
                      fallback=tmp_path / "v.onnx", russian_fallback=tmp_path / "absent.onnx")
    speaker.set_russian(True)
    await speaker.say("Привет.")
    assert calls == [SVETLANA, SVETLANA]
