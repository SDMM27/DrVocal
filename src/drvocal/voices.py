"""Voix de Dr Vocal : voix Piper installees dans models/piper (locales) et voix neuronales Microsoft
(en ligne, via edge-tts) ; nom parle, choix et repli."""
import re
import unicodedata
from pathlib import Path

_NAME = re.compile(r"^[a-z]{2}_[A-Z]{2}-(?P<name>.+)-(?P<quality>x_low|low|medium|high)$")
_QUALITY = {"x_low": 0, "low": 1, "high": 2, "medium": 3}  # medium prefere : bon compromis vitesse et qualite


# Voix en ligne : une chaine (identifiant edge-tts) ; voix Piper : un chemin de fichier .onnx.
Voice = Path | str

# Nom parle -> identifiant edge-tts. Les voix multilingues prononcent bien les titres anglais.
ONLINE_VOICES = {
    "Vivienne": "fr-FR-VivienneMultilingualNeural",
    "Rémy": "fr-FR-RemyMultilingualNeural",
    "Denise": "fr-FR-DeniseNeural",
    "Henri": "fr-FR-HenriNeural",
}
# Voix russes en ligne : les voix francaises multilingues ne disent rien d'un texte cyrillique.
RUSSIAN_VOICES = {"female": "ru-RU-SvetlanaNeural", "male": "ru-RU-DmitryNeural"}
_MALE_VOICES = {"fr-FR-RemyMultilingualNeural", "fr-FR-HenriNeural"}
_ONLINE_NAMES = {voice_id: name for name, voice_id in ONLINE_VOICES.items()}


def russian_voice_for(voice: Voice) -> str:
    """Voix russe assortie : masculine pour Remy et Henri, feminine sinon."""
    return RUSSIAN_VOICES["male" if voice in _MALE_VOICES else "female"]


def fold(text: str) -> str:
    text = unicodedata.normalize("NFD", text.lower())
    return "".join(c for c in text if unicodedata.category(c) != "Mn").strip()


def _parts(path: Path) -> tuple[str, str]:
    m = _NAME.match(path.stem)
    return (m["name"], m["quality"]) if m else (path.stem, "medium")


def spoken_name(voice: Voice) -> str:
    if isinstance(voice, str):
        return _ONLINE_NAMES.get(voice, voice)
    return _parts(voice)[0].replace("_", " ").title()


def list_voices(directory: Path, online: bool = False) -> dict[str, Voice]:
    """Voix Piper du dossier, plus les voix en ligne si `online` (une voix en ligne gagne en cas d'homonyme)."""
    voices: dict[str, Voice] = dict(_piper_voices(directory))
    if online:
        voices.update({fold(name): voice_id for name, voice_id in ONLINE_VOICES.items()})
    return voices


def _piper_voices(directory: Path) -> dict[str, Path]:
    best: dict[str, tuple[int, Path]] = {}
    if not directory.is_dir():
        return {}
    for path in sorted(directory.glob("*.onnx")):
        name, quality = _parts(path)
        key, rank = fold(name.replace("_", " ")), _QUALITY.get(quality, 0)
        if key not in best or rank > best[key][0]:
            best[key] = (rank, path)
    return {key: path for key, (_, path) in best.items()}


def resolve_voice(prefs_voice: str | None, voices: dict[str, Voice], default: Voice) -> Voice:
    voice = voices.get(prefs_voice) if prefs_voice else None
    if voice is not None and (isinstance(voice, str) or voice.exists()):
        return voice
    return default
