"""Preferences changees a la voix, depuis l'icone ou l'assistant de configuration, gardees entre deux lancements."""
import json
import logging
from pathlib import Path

log = logging.getLogger(__name__)


class Prefs:
    def __init__(self, path: Path) -> None:
        self._path = Path(path)
        self._data: dict = {}
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                self._data = data
        except FileNotFoundError:
            pass
        except (OSError, ValueError) as exc:
            log.warning("preferences illisibles (%s), valeurs par defaut", exc)

    def _save(self) -> None:
        tmp = self._path.with_suffix(".tmp")
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            tmp.write_text(json.dumps(self._data, ensure_ascii=False), encoding="utf-8")
            tmp.replace(self._path)
        except OSError:
            log.exception("preferences non enregistrees")

    @property
    def voice(self) -> str | None:
        value = self._data.get("voice")
        return value if isinstance(value, str) else None

    @voice.setter
    def voice(self, value: str | None) -> None:
        self._data["voice"] = value
        self._save()

    @property
    def silent(self) -> bool:
        return self._data.get("silent") is True

    @silent.setter
    def silent(self, value: bool) -> None:
        self._data["silent"] = bool(value)
        self._save()

    @property
    def setup_done(self) -> bool:
        return self._data.get("setup_done") is True

    @setup_done.setter
    def setup_done(self, value: bool) -> None:
        self._data["setup_done"] = bool(value)
        self._save()
