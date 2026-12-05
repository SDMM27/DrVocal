"""Voix Piper installees dans models/piper : nom parle, choix et repli."""
import re
import unicodedata
from pathlib import Path

_NAME = re.compile(r"^[a-z]{2}_[A-Z]{2}-(?P<name>.+)-(?P<quality>x_low|low|medium|high)$")
_QUALITY = {"x_low": 0, "low": 1, "high": 2, "medium": 3}  # medium prefere : bon compromis vitesse et qualite


def fold(text: str) -> str:
    text = unicodedata.normalize("NFD", text.lower())
    return "".join(c for c in text if unicodedata.category(c) != "Mn").strip()


def _parts(path: Path) -> tuple[str, str]:
    m = _NAME.match(path.stem)
    return (m["name"], m["quality"]) if m else (path.stem, "medium")


def spoken_name(path: Path) -> str:
    return _parts(path)[0].replace("_", " ").title()


def list_voices(directory: Path) -> dict[str, Path]:
    best: dict[str, tuple[int, Path]] = {}
    if not directory.is_dir():
        return {}
    for path in sorted(directory.glob("*.onnx")):
        name, quality = _parts(path)
        key, rank = fold(name.replace("_", " ")), _QUALITY.get(quality, 0)
        if key not in best or rank > best[key][0]:
            best[key] = (rank, path)
    return {key: path for key, (_, path) in best.items()}


def resolve_voice(prefs_voice: str | None, voices: dict[str, Path], default: Path) -> Path:
    if prefs_voice and prefs_voice in voices and voices[prefs_voice].exists():
        return voices[prefs_voice]
    return default
