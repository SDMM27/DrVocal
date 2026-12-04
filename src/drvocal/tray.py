"""Icone de la zone de notification : ouvrir le journal, ouvrir le dossier des journaux, quitter."""
from __future__ import annotations

import logging
import os
from collections.abc import Callable
from typing import Any

from PIL import Image, ImageDraw

log = logging.getLogger("drvocal")

TITLE = "Dr Vocal"
LABEL_JOURNAL = "Ouvrir le journal"
LABEL_LOGS = "Ouvrir le dossier des journaux"
LABEL_QUIT = "Quitter Dr Vocal"
SIZE = 64

# Entree de menu : (libelle, action), ou None pour un separateur.
MenuSpec = list[tuple[str, Callable[[], None]] | None]


def make_icon_image() -> Image.Image:
    """Disque bleu a liseré blanc avec un micro blanc : lisible sur barre sombre comme claire."""
    image = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.ellipse((2, 2, SIZE - 3, SIZE - 3), fill=(30, 100, 200, 255), outline=(255, 255, 255, 255), width=3)
    white = (255, 255, 255, 255)
    draw.rounded_rectangle((25, 13, 39, 36), radius=7, fill=white)  # capsule du micro
    draw.arc((19, 24, 45, 44), start=0, end=180, fill=white, width=3)  # arceau
    draw.line((32, 44, 32, 51), fill=white, width=3)  # pied
    draw.line((25, 51, 39, 51), fill=white, width=3)  # socle
    return image


def _open_logs() -> None:
    from drvocal.storage import logs_dir

    os.startfile(logs_dir())  # pyright: ignore[reportAttributeAccessIssue]


def _default_open_journal() -> None:
    from drvocal.journal import launch_journal

    launch_journal()


def _pystray_icon(name: str, image: Image.Image, title: str, spec: MenuSpec) -> Any:
    import pystray

    items = [pystray.Menu.SEPARATOR if entry is None else pystray.MenuItem(entry[0], _wrap(entry[1])) for entry in spec]
    return pystray.Icon(name, image, title, pystray.Menu(*items))


def _wrap(action: Callable[[], None]) -> Callable[[Any, Any], None]:
    def handler(icon, item) -> None:
        try:
            action()
        except Exception:
            log.exception("action de l'icone impossible")

    return handler


class Tray:
    """Icone de notification. Un echec de creation est journalise et n'empeche jamais l'assistant de demarrer."""

    def __init__(self, on_quit: Callable[[], None], open_journal: Callable[[], None] | None = None,
                 open_logs: Callable[[], None] | None = None,
                 icon_factory: Callable[[str, Image.Image, str, MenuSpec], Any] = _pystray_icon) -> None:
        self._on_quit = on_quit
        self._open_journal = open_journal or _default_open_journal
        self._open_logs = open_logs or _open_logs
        self._icon_factory = icon_factory
        self._icon: Any = None

    def menu_spec(self) -> MenuSpec:
        return [(LABEL_JOURNAL, self._open_journal), (LABEL_LOGS, self._open_logs), None, (LABEL_QUIT, self.quit)]

    def quit(self) -> None:
        self._on_quit()

    def start(self) -> bool:
        try:
            self._icon = self._icon_factory("drvocal", make_icon_image(), TITLE, self.menu_spec())
            self._icon.run_detached()
        except Exception:
            log.exception("icone de notification indisponible")
            self._icon = None
            return False
        return True

    def stop(self) -> None:
        icon, self._icon = self._icon, None
        if icon is None:
            return
        try:
            icon.stop()
        except Exception:
            log.exception("arret de l'icone impossible")
