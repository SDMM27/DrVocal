import asyncio

from drvocal.actions import Catalogue
from drvocal.app_launcher import AppIndex, register_app_launcher
from drvocal.intent import Intent


def shortcuts(root, *names):
    for name in names:
        path = root / f"{name}.lnk"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("")


def test_index_lists_shortcuts_without_uninstallers(tmp_path):
    shortcuts(tmp_path, "Steam", "Désinstaller Steam", "Uninstall Foo", "Readme", "Aide Bar", "Sub/Éditeur")
    assert AppIndex([tmp_path]).names() == ["editeur", "steam"]


def test_find_tolerates_small_errors(tmp_path):
    shortcuts(tmp_path, "Steam", "Discord")
    assert AppIndex([tmp_path]).find("steem") == [tmp_path / "Steam.lnk"]


def run(catalogue, app):
    return asyncio.run(catalogue.run(Intent("system.open_app", {"app": app})))


def test_open_starts_the_shortcut(tmp_path):
    shortcuts(tmp_path, "Steam")
    started = []
    catalogue = Catalogue()
    register_app_launcher(catalogue, AppIndex([tmp_path]), started.append)
    outcome = run(catalogue, "steam")
    assert started == [tmp_path / "Steam.lnk"]
    assert outcome.ok and outcome.speak == "J'ouvre Steam."


def test_unknown_app_refuses(tmp_path):
    shortcuts(tmp_path, "Steam")
    started = []
    catalogue = Catalogue()
    register_app_launcher(catalogue, AppIndex([tmp_path]), started.append)
    outcome = run(catalogue, "photoshop")
    assert not outcome.ok and outcome.speak == "Je ne trouve pas l'application photoshop."
    assert started == []


def test_same_name_in_two_folders_opens_the_user_copy(tmp_path):
    shared, user = tmp_path / "ProgramData", tmp_path / "AppData"
    shortcuts(shared, "Steam")
    shortcuts(user, "Steam")
    started = []
    catalogue = Catalogue()
    register_app_launcher(catalogue, AppIndex([shared, user]), started.append)
    outcome = run(catalogue, "steam")
    assert outcome.ok and started == [user / "Steam.lnk"]


def test_several_different_matches_ask_for_exact_name(tmp_path):
    shortcuts(tmp_path, "Steam", "Steem")
    started = []
    catalogue = Catalogue()
    register_app_launcher(catalogue, AppIndex([tmp_path]), started.append)
    outcome = run(catalogue, "steim")
    assert not outcome.ok and outcome.speak == "Plusieurs applications correspondent à steim, dites le nom exact."
    assert started == []


def test_missing_app_arg_is_refused(tmp_path):
    catalogue = Catalogue()
    register_app_launcher(catalogue, AppIndex([tmp_path]), lambda p: None)
    outcome = asyncio.run(catalogue.run(Intent("system.open_app", {})))
    assert not outcome.ok and outcome.speak == "Je n'ai pas compris quelle application ouvrir."


def test_index_refreshes_after_delay(tmp_path):
    now = [0.0]
    shortcuts(tmp_path, "Steam")
    index = AppIndex([tmp_path], refresh_s=600.0, clock=lambda: now[0])
    assert index.names() == ["steam"]
    shortcuts(tmp_path, "Discord")
    now[0] = 100.0
    assert index.names() == ["steam"]
    now[0] = 601.0
    assert index.names() == ["discord", "steam"]
