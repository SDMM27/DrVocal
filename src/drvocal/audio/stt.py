from __future__ import annotations

import logging
import os
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np

log = logging.getLogger(__name__)

BEAM_SIZE = 5
TOKENS_PER_S = 8  # le francais parle donne ~4 a 5 jetons par seconde : marge x2
MIN_TOKENS = 24
MAX_TOKENS = 224  # plafond de Whisper par fenetre de 30 s : 448 jetons, la moitie est le prompt


def add_cuda_libraries() -> None:
    """Met sur le PATH les DLL de l'extra `gpu` (nvidia-cublas-cu12, nvidia-cudnn-cu12).

    ctranslate2 les charge par leur nom a la premiere transcription : os.add_dll_directory ne
    suffit pas, il faut le PATH. Sans l'extra, ne fait rien (le repli sur processeur s'en charge).
    """
    try:
        import nvidia  # pyright: ignore[reportMissingImports]  # extra gpu, absent en CI
    except ImportError:
        return
    current = os.environ.get("PATH", "").split(os.pathsep)
    dirs = [str(d) for root in nvidia.__path__ for d in sorted(Path(root).glob("*/bin")) if d.is_dir()]
    missing = [d for d in dirs if d not in current]
    if missing:
        os.environ["PATH"] = os.pathsep.join([*missing, *current])


def max_new_tokens(samples: int, sample_rate: int = 16000) -> int:
    """Jetons a generer au plus par fenetre de 30 s : une transcription qui deraille s'arrete vite."""
    seconds = min(samples / sample_rate, 30.0)
    return min(MAX_TOKENS, MIN_TOKENS + round(TOKENS_PER_S * seconds))


class Transcriber:
    """Transcription faster-whisper en francais, modele charge a la demande."""

    def __init__(self, model: str, device: str, compute_type: str = "int8",
                 hotwords: Callable[[], str] | None = None) -> None:
        self._model_name = model
        self._device = device
        self._compute_type = compute_type
        self._hotwords = hotwords
        self.language = "fr"  # langue d'ecoute, changee par l'appelant ; "fr,ru" : detectee parmi ces langues
        self._model: Any = None
        self._load_lock = threading.Lock()

    @property
    def loaded(self) -> bool:
        return self._model is not None

    def _ensure_loaded(self) -> Any:
        with self._load_lock:  # le prechargement peut croiser une premiere transcription
            if self._model is None:
                self._model = self._load()
            return self._model

    def _load(self) -> Any:
        from faster_whisper import WhisperModel

        if self._device.startswith("cuda"):
            # carte graphique : ~0,4 s au lieu de ~2,5 s pour une commande, ~400 Mo de memoire video
            # (docs/mesures.md). int8 seul n'existe pas sur la carte : int8_float16.
            compute_type = "int8_float16" if self._compute_type == "int8" else self._compute_type
            try:
                add_cuda_libraries()
                model = WhisperModel(self._model_name, device=self._device, compute_type=compute_type)
                # les DLL CUDA ne se chargent qu'au premier encodage, qui prend aussi ~4 s de rodage :
                # le faire ici (prechargement) plutot que sur la premiere commande.
                segments, _info = model.transcribe(np.zeros(16000, dtype=np.float32), language="fr", beam_size=1)
                list(segments)
                return model
            except Exception:
                log.warning("Whisper sur la carte graphique impossible (extra gpu installe ? uv sync --extra gpu), "
                            "repli sur le processeur", exc_info=True)
                self._device, self._compute_type = "cpu", "int8"
        return WhisperModel(self._model_name, device=self._device, compute_type=self._compute_type)

    def preload(self) -> None:
        """Charge le modele maintenant (une vingtaine de secondes sur processeur), a appeler hors de la boucle."""
        self._ensure_loaded()

    def transcribe(self, audio: np.ndarray, vocabulary: str | None = None, language: str | None = None) -> str:
        """`vocabulary` remplace le vocabulaire habituel (verification de la phrase de reveil).

        `language` l'emporte sur `self.language`. Le vocabulaire habituel est francais : il est
        ignore dans une autre langue.
        """
        model = self._ensure_loaded()
        samples = audio.astype(np.float32) / 32768.0
        options: dict[str, Any] = {}
        lang = language or self.language
        if "," in lang:
            lang = self._detect(model, samples, lang.split(","))
        words = vocabulary if vocabulary is not None else (self._vocabulary() if lang == "fr" else "")
        if words:
            options["hotwords"] = words
        segments, _info = model.transcribe(
            # beam 5 : meme duree mesuree sur un ordre reel (1,7 s), noms mieux transcrits
            # ("MCPOW FOSS RICESSE" -> "MCPOW, fausse richesse"), voir docs/mesures.md.
            # Une seule passe, bornee : quand Whisper deraille (repetitions, emojis), le repli en
            # temperature relancait jusqu'a 6 decodages complets, 45 a 68 s pour 5 s d'audio.
            samples, language=lang, beam_size=BEAM_SIZE, vad_filter=False, temperature=0.0,
            condition_on_previous_text=False, max_new_tokens=max_new_tokens(len(samples)), **options
        )
        return " ".join(s.text.strip() for s in segments).strip()

    @staticmethod
    def _detect(model: Any, samples: np.ndarray, candidates: list[str]) -> str:
        """Langue la plus probable parmi `candidates` (mode russe : l'utilisateur passe du russe au francais).

        La detection libre de Whisper confond les phrases courtes avec des langues voisines (ukrainien,
        bulgare) : on ne compare que les langues attendues.
        """
        try:
            _lang, _prob, probs = model.detect_language(samples)
        except Exception:
            log.exception("detection de langue impossible, %s par defaut", candidates[0])
            return candidates[0]
        scores = dict(probs)
        return max(candidates, key=lambda c: scores.get(c, 0.0))

    def _vocabulary(self) -> str:
        if self._hotwords is None:
            return ""
        try:
            return self._hotwords()
        except Exception:
            log.exception("vocabulaire indisponible, transcription sans")
            return ""

    def unload(self) -> None:
        self._model = None
