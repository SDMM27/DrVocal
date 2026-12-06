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
