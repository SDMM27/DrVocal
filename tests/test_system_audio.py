from drvocal.actions import Catalogue, Outcome
from drvocal.intent import Intent
from drvocal.system_audio import AppAudio, register_system_audio, resolve, target_level


def fake(process: str, display: str = "", volume: int = 50):
    state = {"volume": volume, "set": [], "mute": []}
    app = AppAudio(process, display or process, lambda: state["volume"],
                   lambda v: state["set"].append(v), lambda m: state["mute"].append(m))
    return app, state


def test_resolve_alias_discord():
    discord, _ = fake("discord")
    chrome, _ = fake("chrome")
    assert resolve("Discord", [chrome, discord]) == [discord]


def test_resolve_game_is_the_non_app_session():
    discord, _ = fake("discord")
    chrome, _ = fake("chrome")
    valorant, _ = fake("valorant")
    assert resolve("le jeu", [discord, chrome, valorant]) == [valorant]


def test_target_level_clamps():
    assert target_level(95, None, "up", 10) == 100
    assert target_level(40, 30, None, None) == 30


async def run(sessions, args):
    cat = Catalogue()
    register_system_audio(cat, lambda: sessions)
    return await cat.run(Intent("system.app_volume", args))


async def test_handler_sets_volume_and_speaks():
    app, state = fake("discord")
    assert await run([app], {"app": "discord", "level": "40"}) == Outcome(True, "Discord à 40 %.")
    assert state["set"] == [40]


async def test_handler_mutes():
    app, state = fake("chrome")
    assert (await run([app], {"app": "chrome", "mute": "on"})).ok is True
    assert state["mute"] == [True]


async def test_unknown_app_has_no_session():
    chrome, _ = fake("chrome")
    assert await run([chrome], {"app": "discord"}) == Outcome(False, "Discord ne joue pas de son en ce moment.")


async def test_two_games_refuses():
    a, _ = fake("valorant")
    b, _ = fake("minecraft")
    assert await run([a, b], {"app": "le jeu", "level": "20"}) == Outcome(
        False, "Plusieurs jeux jouent du son, dites son nom.")


async def test_relative_step_and_bad_level():
    app, state = fake("discord", volume=50)
    assert (await run([app], {"app": "discord", "step": "down"})).ok
    assert state["set"] == [35]
    assert await run([app], {"app": "discord", "level": "x"}) == Outcome(False, "Je n'ai pas compris le volume.")
