"""Ouverture d'applications a partir des raccourcis du menu Demarrer."""
from __future__ import annotations

import difflib
import os
import time
from collections.abc import Callable
from pathlib import Path

from drvocal.actions import Catalogue, Outcome
from drvocal.intent import Intent
from drvocal.textfold import fold

START_MENU_DIRS: list[Path] = [
    Path(base) / "Microsoft" / "Windows" / "Start Menu" / "Programs"
    for base in (os.environ.get("ProgramData"), os.environ.get("AppData"))
    if base
]
EXCLUDED = ("uninstall", "desinstall", "readme", "help", "aide")


class AppIndex:
    def __init__(self, dirs: list[Path], refresh_s: float = 600.0, clock: Callable[[], float] = time.monotonic):
        self._dirs = dirs
        self._refresh_s = refresh_s
        self._clock = clock
        self._built_at: float | None = None
        self._entries: dict[str, Path] = {}

    def _entries_now(self) -> dict[str, Path]:
        now = self._clock()
        if self._built_at is None or now - self._built_at > self._refresh_s:
            entries: dict[str, Path] = {}
            for directory in self._dirs:
                for path in sorted(directory.rglob("*.lnk")):
                    key = fold(path.stem)
                    if not any(word in key for word in EXCLUDED):
                        entries[key] = path  # meme nom : le dossier le plus tard dans la liste (AppData) l'emporte
            self._entries, self._built_at = entries, now
        return self._entries

    def names(self) -> list[str]:
        return sorted(self._entries_now())

    def find(self, spoken: str) -> list[Path]:
        entries = self._entries_now()
        wanted = fold(spoken)
        if wanted in entries:
            return [entries[wanted]]
        close = difflib.get_close_matches(wanted, list(entries), n=3, cutoff=0.8)
        return [entries[name] for name in close]


def register_app_launcher(catalogue: Catalogue, index: AppIndex,
                          start: Callable[[Path], None] | None = None) -> None:
    async def open_app(intent: Intent) -> Outcome:
        spoken = intent.args.get("app", "").strip()
        if not spoken:
            return Outcome(False, "Je n'ai pas compris quelle application ouvrir.")
        found = index.find(spoken)
        if not found:
            return Outcome(False, f"Je ne trouve pas l'application {spoken}.")
        if len(found) > 1:
            return Outcome(False, f"Plusieurs applications correspondent à {spoken}, dites le nom exact.")
        launch = start or os.startfile  # os.startfile n'existe que sous Windows : resolu a l'appel
        launch(found[0])
        return Outcome(True, f"J'ouvre {found[0].stem}.")

    catalogue.register("system.open_app", open_app)
