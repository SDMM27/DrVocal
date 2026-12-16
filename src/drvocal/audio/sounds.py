from __future__ import annotations

import io
import logging
import threading
import wave
from collections.abc import Callable
from pathlib import Path

import numpy as np

log = logging.getLogger(__name__)

RATE = 22050
SOUND_NAMES = ("wake", "success", "failure", "done")


# Partiels d'une lame de marimba : (rapport de frequence, amplitude, amortissement par seconde).
# Les aigus s'eteignent vite : attaque boisee, puis note ronde.
_MARIMBA_PARTIALS = ((1.0, 1.0, 16.0), (3.93, 0.22, 45.0), (9.2, 0.06, 90.0))


def _mallet(freq: float, ms: int, volume: float) -> np.ndarray:
    """Note frappee facon marimba : attaque breve, decroissance exponentielle."""
    t = np.arange(int(RATE * ms / 1000)) / RATE
    note = np.zeros(len(t))
    for ratio, amp, decay in _MARIMBA_PARTIALS:
        if freq * ratio < RATE / 2:  # pas de repliement au-dela de Nyquist
            note += amp * np.sin(2 * np.pi * freq * ratio * t) * np.exp(-decay * t)
    envelope = np.ones(len(t))
    attack = int(RATE * 0.002)
    release = int(RATE * 0.015)  # fin a zero : pas de claquement
    envelope[:attack] = np.linspace(0, 1, attack)
    envelope[-release:] = np.linspace(1, 0, release)
    note *= envelope
    return note / np.max(np.abs(note)) * volume


def _sequence(notes: list[tuple[float, int]], gap_ms: int, volume: float) -> np.ndarray:
    """Notes qui se chevauchent, chacune lancee gap_ms apres la precedente."""
    gap = int(RATE * gap_ms / 1000)
    parts = [_mallet(freq, ms, volume) for freq, ms in notes]
    out = np.zeros(gap * (len(parts) - 1) + max(len(p) for p in parts))
    for i, part in enumerate(parts):
        out[i * gap:i * gap + len(part)] += part
    return out


def _wav(samples: np.ndarray) -> bytes:
    pcm = (np.clip(samples, -1, 1) * 32767).astype(np.int16)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(pcm.tobytes())
    return buf.getvalue()


def default_sounds() -> dict[str, bytes]:
    """Notes de marimba courtes, volume modere, en WAV mis en memoire.
    Le reveil reste sous 260 ms : sa resonance ne doit pas deborder sur la commande captee."""
    return {
        "wake": _wav(_sequence([(659, 170), (880, 180)], 80, 0.3)),
        "success": _wav(_mallet(1047, 260, 0.28)),
        "failure": _wav(_sequence([(440, 200), (294, 280)], 110, 0.28)),
        "done": _wav(_mallet(523, 320, 0.14)),
    }


def _play_memory(data: bytes) -> None:
    """Lecture winsound sans prendre le focus. SND_ASYNC est refuse depuis la memoire :
    on joue en synchrone dans un fil a part, ce qui ne bloque pas l'appelant."""
    def run() -> None:
        try:
            import winsound

            winsound.PlaySound(data, winsound.SND_MEMORY | winsound.SND_NODEFAULT)
        except Exception as exc:
            log.warning("lecture du son impossible (%s)", exc)

    threading.Thread(target=run, daemon=True).start()


class SoundPlayer:
    """Joue un son par nom. Ne leve jamais ; un fichier de surcharge illisible retombe sur le defaut."""

    def __init__(self, overrides: dict[str, Path] | None = None,
                 play: Callable[[bytes], None] = _play_memory) -> None:
        self._play = play
        self._sounds = default_sounds()
        for name, path in (overrides or {}).items():
            if name not in self._sounds:
                log.warning("son inconnu dans [sounds] : %s", name)
                continue
            try:
                data = Path(path).read_bytes()
                with wave.open(io.BytesIO(data)):  # verifie que c'est un WAV valide
                    pass
                self._sounds[name] = data
            except Exception as exc:
                log.warning("son %s illisible (%s), son par defaut", name, exc)

    def play(self, name: str) -> None:
        data = self._sounds.get(name)
        if data is None:
            log.warning("son inconnu : %s", name)
            return
        try:
            self._play(data)
        except Exception as exc:
            log.warning("lecture du son %s impossible (%s)", name, exc)
