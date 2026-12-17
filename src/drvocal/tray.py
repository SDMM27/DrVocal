"""Icone de la zone de notification : voix, mode silencieux, reglages, journal, dossier des journaux, quitter."""
from __future__ import annotations

import logging
import os
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from PIL import Image, ImageDraw

log = logging.getLogger("drvocal")

TITLE = "Dr Vocal"
LABEL_SETTINGS = "Réglages…"
LABEL_JOURNAL = "Ouvrir le journal"
LABEL_LOGS = "Ouvrir le dossier des journaux"
LABEL_QUIT = "Quitter Dr Vocal"
SIZE = 64

@dataclass(frozen=True)
class Check:
    """Entree cochable : `checked` est relu a chaque ouverture du menu."""
    label: str
    action: Callable[[], None]
    checked: Callable[[], bool]


@dataclass(frozen=True)
class Submenu:
    label: str
    entries: list[Any]  # MenuSpec


# Entree de menu : (libelle, action), Check, Submenu, ou None pour un separateur.
MenuSpec = list[tuple[str, Callable[[], None]] | Check | Submenu | None]


def make_icon_image(size: int = SIZE) -> Image.Image:
    """Disque bleu a liseré blanc avec un micro blanc : lisible sur barre sombre comme claire.

    Dessine sur une grille de 64 px mise a l'echelle de `size` (icone du bureau : 256 px).
    """
    k = size / SIZE

    def box(*values: float) -> tuple[float, ...]:
        return tuple(v * k for v in values)

    def width(value: int) -> int:
        return max(1, round(value * k))

    image = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.ellipse(box(2, 2, SIZE - 3, SIZE - 3), fill=(30, 100, 200, 255), outline=(255, 255, 255, 255),
                 width=width(3))
    white = (255, 255, 255, 255)
    draw.rounded_rectangle(box(25, 13, 39, 36), radius=7 * k, fill=white)  # capsule du micro
    draw.arc(box(19, 24, 45, 44), start=0, end=180, fill=white, width=width(3))  # arceau
    draw.line(box(32, 44, 32, 51), fill=white, width=width(3))  # pied
    draw.line(box(25, 51, 39, 51), fill=white, width=width(3))  # socle
    return image


def _open_logs() -> None:
    from drvocal.storage import logs_dir

    os.startfile(logs_dir())  # pyright: ignore[reportAttributeAccessIssue]


def _default_open_settings() -> None:
    from drvocal.setup import launch_setup

    launch_setup(settings=True)


def _default_open_journal() -> None:
    from drvocal.journal import launch_journal

    launch_journal()


def _pystray_icon(name: str, image: Image.Image, title: str, spec: MenuSpec) -> Any:
    import pystray

    return pystray.Icon(name, image, title, _pystray_menu(spec))


def _pystray_menu(spec: MenuSpec) -> Any:
    import pystray

    def item(entry):
        if entry is None:
            return pystray.Menu.SEPARATOR
        if isinstance(entry, Submenu):
            return pystray.MenuItem(entry.label, _pystray_menu(entry.entries))
        if isinstance(entry, Check):
            checked = entry.checked
            return pystray.MenuItem(entry.label, _wrap(entry.action), checked=lambda _item: _safe(checked))
        return pystray.MenuItem(entry[0], _wrap(entry[1]))

    return pystray.Menu(*[item(e) for e in spec])


def _safe(checked: Callable[[], bool]) -> bool:
    try:
        return bool(checked())
    except Exception:
        log.exception("etat du menu illisible")
        return False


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
                 open_settings: Callable[[], None] | None = None, open_logs: Callable[[], None] | None = None,
                 icon_factory: Callable[[str, Image.Image, str, MenuSpec], Any] = _pystray_icon,
                 extra: MenuSpec | None = None) -> None:
        self._on_quit = on_quit
        self._open_journal = open_journal or _default_open_journal
        self._open_settings = open_settings or _default_open_settings
        self._open_logs = open_logs or _open_logs
        self._icon_factory = icon_factory
        self._extra = list(extra or [])  # entrees de l'assistant (voix, mode silencieux), avant le journal
        self._icon: Any = None

    def menu_spec(self) -> MenuSpec:
        head: MenuSpec = [*self._extra, None] if self._extra else []
        return [*head, (LABEL_SETTINGS, self._open_settings), (LABEL_JOURNAL, self._open_journal),
                (LABEL_LOGS, self._open_logs), None, (LABEL_QUIT, self.quit)]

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
