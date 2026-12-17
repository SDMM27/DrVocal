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
    assert built(AppIndex([tmp_path])).names() == ["editeur", "steam"]


def test_find_tolerates_small_errors(tmp_path):
    shortcuts(tmp_path, "Steam", "Discord")
    assert built(AppIndex([tmp_path])).find("steem") == [tmp_path / "Steam.lnk"]


def built(index):
    index.refresh()
    return index


def run(catalogue, app):
    return asyncio.run(catalogue.run(Intent("system.open_app", {"app": app})))


def test_open_starts_the_shortcut(tmp_path):
    shortcuts(tmp_path, "Steam")
    started = []
    catalogue = Catalogue()
    register_app_launcher(catalogue, built(AppIndex([tmp_path])), started.append)
    outcome = run(catalogue, "steam")
    assert started == [tmp_path / "Steam.lnk"]
    assert outcome.ok and outcome.speak == "J'ouvre Steam."


def test_unknown_app_refuses(tmp_path):
    shortcuts(tmp_path, "Steam")
    started = []
    catalogue = Catalogue()
    register_app_launcher(catalogue, built(AppIndex([tmp_path])), started.append)
    outcome = run(catalogue, "photoshop")
    assert not outcome.ok and outcome.speak == "Je ne trouve pas l'application photoshop."
    assert started == []


def test_same_name_in_two_folders_opens_the_user_copy(tmp_path):
    shared, user = tmp_path / "ProgramData", tmp_path / "AppData"
    shortcuts(shared, "Steam")
    shortcuts(user, "Steam")
    started = []
    catalogue = Catalogue()
    register_app_launcher(catalogue, built(AppIndex([shared, user])), started.append)
    outcome = run(catalogue, "steam")
    assert outcome.ok and started == [user / "Steam.lnk"]


def test_several_different_matches_ask_for_exact_name(tmp_path):
    shortcuts(tmp_path, "Steam", "Steem")
    started = []
    catalogue = Catalogue()
    register_app_launcher(catalogue, built(AppIndex([tmp_path])), started.append)
    outcome = run(catalogue, "steim")
    assert not outcome.ok and outcome.speak == "Plusieurs applications correspondent à steim, dites le nom exact."
    assert started == []


def test_missing_app_arg_is_refused(tmp_path):
    catalogue = Catalogue()
    register_app_launcher(catalogue, built(AppIndex([tmp_path])), lambda p: None)
    outcome = asyncio.run(catalogue.run(Intent("system.open_app", {})))
    assert not outcome.ok and outcome.speak == "Je n'ai pas compris quelle application ouvrir."


def test_stale_index_refreshes_in_background_without_scanning_on_the_caller(tmp_path):
    now = [0.0]
    jobs = []
    shortcuts(tmp_path, "Steam")
    index = AppIndex([tmp_path], refresh_s=600.0, clock=lambda: now[0], spawn=jobs.append)
    index.refresh()
    shortcuts(tmp_path, "Discord")
    now[0] = 100.0
    assert index.names() == ["steam"] and jobs == []
    now[0] = 601.0
    assert index.names() == ["steam"] and len(jobs) == 1  # perime : cache rendu, scan reporte
    assert index.find("discord") == [] and len(jobs) == 1  # un seul rafraichissement a la fois
    jobs[0]()
    assert index.names() == ["discord", "steam"]
    assert index.find("discord") == [tmp_path / "Discord.lnk"]
    assert len(jobs) == 1  # de nouveau frais


def test_unbuilt_index_is_empty_and_schedules_a_build(tmp_path):
    jobs = []
    shortcuts(tmp_path, "Steam")
    index = AppIndex([tmp_path], spawn=jobs.append)
    assert index.names() == [] and len(jobs) == 1
    jobs[0]()
    assert index.names() == ["steam"]


def test_failed_background_refresh_can_be_retried(tmp_path):
    jobs = []
    index = AppIndex([tmp_path / "absent"], spawn=jobs.append)
    index.names()
    jobs[0]()  # rglob sur un dossier absent ne leve pas ; on force l'erreur
    index.refresh = lambda: (_ for _ in ()).throw(OSError("boom"))
    index._built_at = None
    index.names()
    jobs[1]()
    index.names()
    assert len(jobs) == 3
