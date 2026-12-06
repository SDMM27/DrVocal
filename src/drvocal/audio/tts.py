from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np

log = logging.getLogger(__name__)

Synth = Callable[[str], tuple[np.ndarray, int]]
Play = Callable[[np.ndarray, int], None]


def _play_default(audio: np.ndarray, rate: int) -> None:
    import sounddevice as sd

    sd.play(audio, rate)
    sd.wait()


def _stop_default() -> None:
    import sounddevice as sd

    sd.stop()


class Speaker:
    """Voix Piper : synthese puis lecture, une phrase a la fois, hors de la boucle asyncio.

    Voix absente ou erreur : avertissement journalise, retour silencieux.
    """

    def __init__(self, voice_path: Path, synth: Synth | None = None, play: Play | None = None,
                 stop: Callable[[], None] | None = None, volume: float = 1.0) -> None:
        self._path = Path(voice_path)
        self._volume = volume
        self._voice: tuple[Path, Any] | None = None  # (chemin, voix Piper chargee)
        self._synth = synth or self._piper_synth
        self._play = play or _play_default
        self._stop = stop or _stop_default
        self._lock = asyncio.Lock()
        self._speaking = False

    @property
    def voice_path(self) -> Path:
        return self._path

    @property
    def speaking(self) -> bool:
        return self._speaking

    def set_voice(self, path: Path) -> None:
        """Prend effet a la phrase suivante : la voix Piper est rechargee a la demande."""
        self._path = Path(path)
        self._voice = None

    def stop(self) -> None:
        """Coupe la phrase en cours (reveil pendant que Dr Vocal parle)."""
        try:
            self._stop()
        except Exception as exc:
            log.warning("arret de la voix impossible (%s)", exc)

    def _piper_synth(self, text: str) -> tuple[np.ndarray, int]:
        path = self._path
        cached = self._voice
        if cached is None or cached[0] != path:  # voix changee pendant un chargement : on recharge la bonne
            from piper import PiperVoice

            cached = self._voice = (path, PiperVoice.load(path))
        voice = cached[1]
        chunks = list(voice.synthesize(text))
        audio = np.concatenate([c.audio_int16_array for c in chunks])
        return audio, chunks[0].sample_rate

    def _speak_blocking(self, text: str) -> None:
        audio, rate = self._synth(text)
        self._play(self._scaled(audio), rate)

    def _scaled(self, audio: np.ndarray) -> np.ndarray:
        """Volume applique aux echantillons avant la lecture, sans depasser la plage du type d'origine."""
        if self._volume == 1.0:
            return audio
        if np.issubdtype(audio.dtype, np.integer):
            info = np.iinfo(audio.dtype)
            return np.clip(audio.astype(np.float32) * self._volume, info.min, info.max).astype(audio.dtype)
        return np.clip(audio * self._volume, -1.0, 1.0).astype(audio.dtype)

    async def say(self, text: str) -> None:
        if not text.strip():
            return
        async with self._lock:
            if self._synth == self._piper_synth and not self._path.exists():
                log.warning("voix Piper absente (%s), phrase ignoree", self._path)
                return
            self._speaking = True
            try:
                await asyncio.to_thread(self._speak_blocking, text)
            except Exception as exc:
                log.warning("synthese vocale impossible (%s)", exc)
            finally:
                self._speaking = False
