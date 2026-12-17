import re

import pytest

from drvocal.actions import ACTION_NAMES
from drvocal.brain_tools import TOOLS, Known, context_text, to_intent
from drvocal.intent import Intent

KNOWN = Known(projects=["drvocal", "site"], channels=["General"], members=["Paul"],
              apps=["Chrome"], audio_apps=["Spotify"])
MODE_TOOLS = {"mode_russian", "mode_french"}


def test_every_tool_maps_to_a_catalogue_action():
    names = {a.replace(".", "_") for a in ACTION_NAMES}
    for tool in TOOLS:
        if tool["name"] in MODE_TOOLS:  # traites par l'assistant, hors catalogue d'actions
            continue
        assert tool["name"] in names
        assert re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", tool["name"])
        assert tool["input_schema"]["type"] == "object"
        assert tool["description"]
    assert len({t["name"] for t in TOOLS}) == len(TOOLS)


def test_to_intent_volume():
    got = to_intent("spotify_volume", {"step": "up", "amount": 10}, KNOWN)
    assert got == Intent("spotify.volume", {"step": "up", "amount": "10"})


def test_to_intent_drops_unknown_keys():
    got = to_intent("spotify_play", {"query": "queen", "evil": "x"}, KNOWN)
    assert got == Intent("spotify.play", {"query": "queen"})


def test_unknown_tool_refused():
    assert to_intent("rm_rf", {}, KNOWN) == "Je ne sais pas faire ça."


def test_unknown_project_refused():
    got = to_intent("claude_prompt", {"project": "blabla", "prompt": "salut"}, KNOWN)
    assert got == "Je ne trouve pas le projet blabla."


def test_project_case_insensitive():
    got = to_intent("claude_prompt", {"project": "DrVocal", "prompt": "salut"}, KNOWN)
    assert got == Intent("claude.prompt", {"project": "drvocal", "prompt": "salut"})


def test_context_lists_known_names():
    text = context_text(KNOWN)
    assert "Projets Claude : drvocal, site." in text
    assert "Paul" in text and "Chrome" in text and "Spotify" in text
    assert context_text(Known([], [], [], [], [])) == ""


def test_missing_required_key_refused():
    assert to_intent("spotify_play", {}, KNOWN) == "Je n'ai pas compris la demande."
    assert to_intent("spotify_play", {"query": "  "}, KNOWN) == "Je n'ai pas compris la demande."


def test_null_optional_fields_dropped():
    got = to_intent("system_app_volume", {"app": "discord", "level": None, "step": "up"}, KNOWN)
    assert got == Intent("system.app_volume", {"app": "discord", "step": "up"})


def test_round_trip_multi_underscore_action():
    got = to_intent("spotify_add_to_playlist", {"playlist": "rock"}, KNOWN)
    assert got == Intent("spotify.add_to_playlist", {"playlist": "rock"})


@pytest.mark.parametrize("app", ["Spotify", "musique", "la musique"])
def test_spotify_app_volume_goes_to_the_spotify_api(app):
    got = to_intent("system_app_volume", {"app": app, "step": "up", "amount": 10}, KNOWN)
    assert got == Intent("spotify.volume", {"step": "up", "amount": "10"})


def test_spotify_mute_stays_on_system_volume():
    got = to_intent("system_app_volume", {"app": "spotify", "mute": "on"}, KNOWN)
    assert got == Intent("system.app_volume", {"app": "spotify", "mute": "on"})


@pytest.mark.parametrize("name, action", [("mode_russian", "mode.russian"), ("mode_french", "mode.french")])
def test_mode_tools_map_to_mode_intents(name, action):
    assert name in {t["name"] for t in TOOLS}
    assert to_intent(name, {}, KNOWN) == Intent(action, {})
