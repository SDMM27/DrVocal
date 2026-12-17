from drvocal import tray
from drvocal.tray import Tray


class FakeIcon:
    def __init__(self, name, image, title, spec):
        self.name, self.image, self.title, self.spec = name, image, title, spec
        self.started = self.stopped = False

    def run_detached(self):
        self.started = True

    def stop(self):
        self.stopped = True


def make_tray(**kwargs):
    made: list[FakeIcon] = []

    def factory(*args):
        made.append(FakeIcon(*args))
        return made[-1]

    kwargs.setdefault("open_journal", lambda: None)
    kwargs.setdefault("open_settings", lambda: None)
    kwargs.setdefault("open_logs", lambda: None)
    return Tray(kwargs.pop("on_quit", lambda: None), icon_factory=factory, **kwargs), made


def test_icon_image_is_64x64_rgba():
    image = tray.make_icon_image()
    assert image.size == (64, 64)
    assert image.mode == "RGBA"
    assert image.getpixel((32, 20))[3] == 255  # capsule du micro opaque
    assert image.getpixel((0, 0))[3] == 0  # coin transparent


def test_menu_labels_and_separator():
    t, _ = make_tray()
    labels = [None if entry is None else entry[0] for entry in t.menu_spec()]
    assert labels == ["Réglages…", "Ouvrir le journal", "Ouvrir le dossier des journaux", None, "Quitter Dr Vocal"]


def test_menu_actions_call_callbacks():
    calls = []
    t, _ = make_tray(on_quit=lambda: calls.append("quit"), open_journal=lambda: calls.append("journal"),
                     open_settings=lambda: calls.append("settings"),
                     open_logs=lambda: calls.append("logs"))
    for entry in t.menu_spec():
        if entry is not None:
            entry[1]()
    assert calls == ["settings", "journal", "logs", "quit"]


def test_start_and_stop_use_icon():
    t, made = make_tray()
    assert t.start() is True
    assert made[0].started and made[0].title == "Dr Vocal"
    t.stop()
    assert made[0].stopped
    t.stop()  # idempotent


def test_start_failure_is_not_fatal():
    def broken(*args):
        raise RuntimeError("pas d'interface")

    t = Tray(lambda: None, icon_factory=broken)
    assert t.start() is False
    t.stop()


def test_extra_entries_come_first():
    from drvocal.tray import Check, Submenu
    silent = Check("Mode silencieux", lambda: None, lambda: True)
    voices = Submenu("Voix", [Check("Tom", lambda: None, lambda: False)])
    t, _ = make_tray(extra=[voices, silent])
    spec = t.menu_spec()
    assert spec[:3] == [voices, silent, None]
    assert spec[3][0] == tray.LABEL_SETTINGS


def test_pystray_menu_builds_checks_and_submenus():
    from drvocal.tray import Check, Submenu, _pystray_menu
    chosen = []
    menu = _pystray_menu([Submenu("Voix", [Check("Tom", lambda: chosen.append("tom"), lambda: True)]),
                          Check("Mode silencieux", lambda: None, lambda: 1 / 0), None])
    voix, silent = menu.items[0], menu.items[1]
    tom = voix.submenu.items[0]
    assert tom.checked is True
    tom(None)
    assert chosen == ["tom"]
    assert silent.checked is False  # erreur de lecture : decoche, sans exception


def test_icon_image_scales_for_the_desktop():
    image = tray.make_icon_image(256)
    assert image.size == (256, 256)
    assert image.getpixel((128, 80))[3] == 255  # capsule du micro opaque
    assert image.getpixel((0, 0))[3] == 0
