from __future__ import annotations

import asyncio
import hashlib
import io
import logging
import re
import time
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path
from typing import Any

import numpy as np

from drvocal.voices import russian_voice_for

log = logging.getLogger(__name__)

Synth = Callable[[str], tuple[np.ndarray, int]]
OnlineSynth = Callable[..., tuple[np.ndarray, int]]  # (identifiant de voix, texte, cache=bool)
Play = Callable[[np.ndarray, int], None]

ONLINE_TIMEOUT_S = 6.0  # par phrase (service mesure entre 1,6 et 4,2 s) : au-dela, repli sur Piper
OFFLINE_RETRY_S = 300.0  # apres une panne de la voix en ligne, Piper garde la parole ce temps-la (voix stable)
RUSSIAN_RETRIES = 1  # voix russe : un second essai avant de sauter le morceau
MIN_PART_CHARS = 25  # morceaux plus courts colles au suivant : moins de requetes, intonation plus naturelle


CACHED_MAX_CHARS = 80  # phrases courtes (confirmations) gardees sur disque : rejouees sans reseau


def split_sentences(text: str) -> list[str]:
    """Coupe une reponse en phrases pour dire la premiere pendant que la suivante se prepare.

    Texte court (une confirmation) : laisse entier. Morceaux trop courts colles au suivant.
    """
    text = text.strip()
    if len(text) <= CACHED_MAX_CHARS:
        return [text]
    parts: list[str] = []
    for piece in re.split(r"(?<=[.!?…;:])\s+", text):
        if parts and len(parts[-1]) < MIN_PART_CHARS:
            parts[-1] = f"{parts[-1]} {piece}"
        else:
            parts.append(piece)
    if len(parts) > 1 and len(parts[-1]) < MIN_PART_CHARS:
        last = parts.pop()
        parts[-1] = f"{parts[-1]} {last}"
    return [p for p in parts if p.strip()]


_CYRILLIC = re.compile(r"[\u0400-\u04FF]")


def split_by_language(text: str) -> list[str]:
    """Comme split_sentences, sans jamais coller une phrase russe a une phrase francaise (mode russe)."""
    groups: list[tuple[bool, str]] = []
    for piece in re.split(r"(?<=[.!?…;:])\s+", text.strip()):
        cyr = bool(_CYRILLIC.search(piece))
        if groups and groups[-1][0] == cyr:
            groups[-1] = (cyr, f"{groups[-1][1]} {piece}")
        elif piece.strip():
            groups.append((cyr, piece))
    return [sentence for _, group in groups for sentence in split_sentences(group)]


def split_scripts(text: str) -> list[tuple[bool, str]]:
    """Coupe un texte en tranches (cyrillique ?, texte) : une tranche commence a sa premiere lettre.

    Ponctuation, espaces et chiffres restent avec la tranche precedente ; la concatenation redonne le texte.
    """
    runs: list[tuple[bool, str]] = []
    for ch in text:
        if ch.isalpha():
            cyr = bool(_CYRILLIC.match(ch))
            if not runs or runs[-1][0] != cyr:
                runs.append((cyr, ""))
        elif not runs:
            runs.append((False, ""))
        runs[-1] = (runs[-1][0], runs[-1][1] + ch)
    return runs


def _decode_mp3(mp3: bytes) -> tuple[np.ndarray, int]:
    import av

    with av.open(io.BytesIO(mp3), mode="r") as box:
        stream = box.streams.audio[0]
        rate = stream.rate
        frames = [frame.to_ndarray().reshape(-1, frame.samples)[0] for frame in box.decode(stream)]
    return np.concatenate(frames).astype(np.float32), rate


def _edge_fetch(voice: str, text: str) -> bytes:
    import edge_tts

    async def fetch() -> bytes:
        data = bytearray()
        async for chunk in edge_tts.Communicate(text, voice).stream():
            if chunk["type"] == "audio":
                data += chunk.get("data", b"")
        return bytes(data)

    mp3 = asyncio.run(asyncio.wait_for(fetch(), ONLINE_TIMEOUT_S))  # fil de synthese : boucle a part
    if not mp3:
        raise RuntimeError("aucun son recu du service")
    return mp3


def edge_synth(cache_dir: Path | None = None, fetch: Callable[[str, str], bytes] = _edge_fetch) -> OnlineSynth:
    """Voix neuronale Microsoft (edge-tts) : MP3 recu en entier puis decode en float32 mono.

    Phrases courtes gardees dans `cache_dir` (une par voix et par texte) : rejouees sans attendre le reseau.
    """
    def synth(voice: str, text: str, cache: bool = True) -> tuple[np.ndarray, int]:
        cached = None
        if cache and cache_dir is not None and len(text) <= CACHED_MAX_CHARS:
            key = hashlib.sha1(f"{voice}|{text}".encode()).hexdigest()
            cached = cache_dir / f"{key}.mp3"
            if cached.is_file():
                try:
                    return _decode_mp3(cached.read_bytes())
                except Exception as exc:  # fichier abime : on le refait
                    log.warning("cache de voix illisible (%s), nouvelle synthese", exc)
        mp3 = fetch(voice, text)
        audio = _decode_mp3(mp3)
        if cached is not None:
            try:
                cached.parent.mkdir(parents=True, exist_ok=True)
                cached.write_bytes(mp3)
            except OSError as exc:
                log.warning("cache de voix impossible (%s)", exc)
        return audio

    return synth


def _play_default(audio: np.ndarray, rate: int) -> None:
    import sounddevice as sd

    sd.play(audio, rate)
    sd.wait()


def _stop_default() -> None:
    import sounddevice as sd

    sd.stop()


class Speaker:
    """Synthese puis lecture, une phrase a la fois, hors de la boucle asyncio.

    Voix : un fichier Piper (Path, locale) ou un identifiant edge-tts (str, en ligne). Voix en ligne en
    echec (reseau, service) : repli sur la voix Piper `fallback`, gardee OFFLINE_RETRY_S pour ne pas changer
    de voix a chaque phrase. Reponse longue : dite phrase par phrase, la suivante synthetisee pendant la
    lecture. Voix absente ou erreur : avertissement journalise, retour silencieux.
    """

    def __init__(self, voice_path: Path | str, synth: Synth | None = None, play: Play | None = None,
                 stop: Callable[[], None] | None = None, volume: float = 1.0, fallback: Path | None = None,
                 online: OnlineSynth | None = None, russian_fallback: Path | None = None,
                 russian_synth: Synth | None = None) -> None:
        self._path: Path | str = voice_path if isinstance(voice_path, str) else Path(voice_path)
        self._fallback = fallback
        self._online = online or edge_synth()
        self._volume = volume
        self._voice: tuple[Path, Any] | None = None  # (chemin, voix Piper chargee)
        self._synth = synth or self._piper_synth
        self._play = play or _play_default
        self._stop = stop or _stop_default
        self._lock = asyncio.Lock()
        self._speaking = False
        self._stopped = False
        self._offline_until = 0.0  # voix en ligne en panne : Piper jusqu'a cet instant (time.monotonic)
        self._russian_fallback = russian_fallback  # voix Piper russe locale, secours de la voix russe en ligne
        self._russian_voice: tuple[Path, Any] | None = None
        self._russian_synth = russian_synth or self._piper_russian_synth
        self._russian_offline_until = 0.0  # voix russe en ligne trop lente : Piper russe jusqu'a cet instant
        self._russian = False  # mode russe : chaque phrase en cyrillique va entiere a la voix russe

    @property
    def russian(self) -> bool:
        return self._russian

    def set_russian(self, on: bool) -> None:
        self._russian = on

    @property
    def voice_path(self) -> Path | str:
        return self._path

    @property
    def speaking(self) -> bool:
        return self._speaking

    def set_voice(self, path: Path | str) -> None:
        """Prend effet a la phrase suivante : la voix Piper est rechargee a la demande."""
        self._path = path if isinstance(path, str) else Path(path)
        self._voice = None
        self._offline_until = 0.0

    def stop(self) -> None:
        """Coupe la phrase en cours (reveil pendant que Dr Vocal parle), meme pendant sa synthese."""
        self._stopped = True
        try:
            self._stop()
        except Exception as exc:
            log.warning("arret de la voix impossible (%s)", exc)

    def _piper_synth(self, text: str) -> tuple[np.ndarray, int]:
        path = self._piper_path()
        cached = self._voice
        if cached is None or cached[0] != path:  # voix changee pendant un chargement : on recharge la bonne
            from piper import PiperVoice

            cached = self._voice = (path, PiperVoice.load(path))
        voice = cached[1]
        chunks = list(voice.synthesize(text))
        audio = np.concatenate([c.audio_int16_array for c in chunks])
        return audio, chunks[0].sample_rate

    def _piper_russian_synth(self, text: str) -> tuple[np.ndarray, int]:
        path = self._russian_fallback
        assert path is not None
        if self._russian_voice is None:
            from piper import PiperVoice

            self._russian_voice = (path, PiperVoice.load(path))
        chunks = list(self._russian_voice[1].synthesize(text))
        return np.concatenate([c.audio_int16_array for c in chunks]), chunks[0].sample_rate

    def _piper_path(self) -> Path:
        return self._fallback if isinstance(self._path, str) and self._fallback else Path(self._path)

    def _synth_part(self, text: str, cache: bool, voice: str | None = None) -> tuple[np.ndarray, int] | None:
        """Son d'un morceau ; None : morceau russe sans voix russe joignable (il est saute)."""
        if voice is not None:
            return self._synth_russian(voice, text, cache)
        chosen: Path | str = self._path
        if not isinstance(chosen, str):
            return self._synth(text)
        can_fall_back = self._fallback is not None
        if can_fall_back and time.monotonic() < self._offline_until:
            return self._synth(text)
        try:
            return self._online(chosen, text, cache=cache)
        except Exception as exc:
            if not can_fall_back:
                raise
            self._offline_until = time.monotonic() + OFFLINE_RETRY_S
            log.warning("voix en ligne indisponible (%s), repli sur Piper pour %d s",
                        str(exc) or type(exc).__name__, OFFLINE_RETRY_S)
            return self._synth(text)

    def _synth_russian(self, voice: str, text: str, cache: bool) -> tuple[np.ndarray, int] | None:
        """Voix russe en ligne, sinon la voix Piper russe locale (gardee OFFLINE_RETRY_S, le service lent
        l'est souvent plusieurs minutes). Jamais une voix Piper francaise : elle lirait le cyrillique en
        charabia. Une panne ne coupe pas la voix francaise. Sans voix locale : un second essai, puis None."""
        local = self._russian_fallback is not None and self._russian_fallback.exists()
        if local and time.monotonic() < self._russian_offline_until:
            return self._russian_synth(text)
        for attempt in range(1 if local else 1 + RUSSIAN_RETRIES):
            try:
                return self._online(voice, text, cache=cache)
            except Exception as exc:
                log.warning("voix russe indisponible (%s), essai %d", str(exc) or type(exc).__name__, attempt + 1)
        if not local:
            return None
        self._russian_offline_until = time.monotonic() + OFFLINE_RETRY_S
        log.warning("repli sur la voix russe locale pour %d s", OFFLINE_RETRY_S)
        return self._russian_synth(text)

    def _pieces(self, sentence: str) -> list[tuple[str | None, str]]:
        """(voix, texte) : la voix courante (None) ou la voix russe pour les tranches cyrilliques."""
        russian = russian_voice_for(self._path)
        if self._russian:  # conversation : une phrase russe entiere a la voix russe, une phrase francaise a la voix courante
            return [(russian if _CYRILLIC.search(sentence) else None, sentence)]
        if not isinstance(self._path, str):
            return [(None, sentence)]
        return [(russian if cyr else None, run) for cyr, run in split_scripts(sentence)]

    def _speak_blocking(self, text: str) -> None:
        sentences = split_by_language(text) if self._russian else split_sentences(text)
        pieces = [piece for sentence in sentences for piece in self._pieces(sentence)]
        cache = len(pieces) == 1  # seules les phrases courtes entieres vont au cache disque
        pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="drvocal-tts")
        try:
            pending: Future[tuple[np.ndarray, int] | None] = pool.submit(self._synth_part, pieces[0][1], cache, pieces[0][0])
            for nxt in [*pieces[1:], None]:
                result = pending.result()
                if self._stopped:  # coupee pendant la synthese : on ne joue pas
                    return
                if nxt is not None:  # le morceau suivant se prepare pendant la lecture
                    pending = pool.submit(self._synth_part, nxt[1], cache, nxt[0])
                if result is None:  # morceau russe injoignable : saute
                    continue
                audio, rate = result
                self._play(self._scaled(audio), rate)
                if self._stopped:
                    return
        finally:
            pool.shutdown(wait=False, cancel_futures=True)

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
            if (not isinstance(self._path, str) and self._synth == self._piper_synth
                    and not self._path.exists()):
                log.warning("voix Piper absente (%s), phrase ignoree", self._path)
                return
            self._speaking = True
            self._stopped = False
            try:
                await asyncio.to_thread(self._speak_blocking, text)
            except Exception as exc:
                log.warning("synthese vocale impossible (%s)", exc)
            finally:
                self._speaking = False
