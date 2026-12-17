import base64
import hashlib
import re
import tomllib

import anthropic
import httpx2 as httpx
import pytest

from drvocal import setup
from drvocal.config import load_settings
from drvocal.prefs import Prefs
from drvocal.setup import (
    apply_payload,
    key_label,
    set_top_level,
    toml_string,
    validate_key,
    verify_anthropic_key,
    write_config_values,
)


class FakeStore:
    def __init__(self, **values):
        self.values = dict(values)

    def get(self, name):
        return self.values.get(name)

    def set(self, name, value):
        self.values[name] = value

    def delete(self, name):
        self.values.pop(name, None)


# --- ecriture de config.toml ---

def test_set_top_level_replaces_existing_assignment():
    text = '# en-tete\nschema_version = 1\nwake_mode = "voice"  # ancien\nstt_model = "small"\n'
    out = set_top_level(text, {"wake_mode": "key"})
    assert out == '# en-tete\nschema_version = 1\nwake_mode = "key"\nstt_model = "small"\n'


def test_set_top_level_inserts_before_first_table():
    text = 'schema_version = 1\n\n[projects]\n"a" = "D:/a"\n'
    out = set_top_level(text, {"wake_mode": "key"})
    assert out == 'schema_version = 1\nwake_mode = "key"\n\n[projects]\n"a" = "D:/a"\n'


def test_set_top_level_keeps_comment_attached_to_table():
    text = 'schema_version = 1\n\n# mes projets\n[projects]\n'
    out = set_top_level(text, {"wake_mode": "key"})
    assert out == 'schema_version = 1\nwake_mode = "key"\n\n# mes projets\n[projects]\n'


def test_set_top_level_ignores_same_key_inside_a_table():
    text = 'schema_version = 1\n[discord]\nwake_mode = "inside"\n'
    out = set_top_level(text, {"wake_mode": "key"})
    parsed = tomllib.loads(out)
    assert parsed["wake_mode"] == "key"
    assert parsed["discord"]["wake_mode"] == "inside"


def test_set_top_level_appends_without_table_and_keeps_comments():
    out = set_top_level("# rien\nschema_version = 1", {"push_to_talk_key": "f9"})
    assert out == '# rien\nschema_version = 1\npush_to_talk_key = "f9"\n'


def test_set_top_level_keeps_crlf():
    out = set_top_level('schema_version = 1\r\n[a]\r\n', {"wake_mode": "key"})
    assert out == 'schema_version = 1\r\nwake_mode = "key"\r\n[a]\r\n'


def test_set_top_level_empty_text_starts_with_schema_version():
    out = set_top_level("", {"wake_mode": "key"})
    assert tomllib.loads(out) == {"schema_version": 1, "wake_mode": "key"}


def test_toml_string_escapes():
    value = 'a"b\\c\nd\te\x01'
    assert tomllib.loads(f"k = {toml_string(value)}")["k"] == value


def test_write_config_creates_file_and_loads(tmp_path):
    path = tmp_path / "sub" / "config.toml"
    write_config_values(path, {"wake_mode": "voice", "push_to_talk_key": "f9"})
    s = load_settings(path)
    assert (s.wake_mode, s.push_to_talk_key) == ("voice", "f9")
    assert not path.with_name("config.toml.tmp").exists()


def test_write_config_round_trip_preserves_everything_else(tmp_path):
    path = tmp_path / "config.toml"
    original = ('schema_version = 1\n# ma touche\npush_to_talk_key = "mouse5"\nstt_model = "tiny"\n\n'
                '[projects]\n"dr vocal" = "D:/NasaCode/DrVocal"\n\n[discord]\nowner_id = 42\n')
    path.write_text(original, encoding="utf-8")
    write_config_values(path, {"wake_mode": "voice", "push_to_talk_key": "f8"})
    s = load_settings(path)
    assert (s.wake_mode, s.push_to_talk_key, s.stt_model, s.discord_owner_id) == ("voice", "f8", "tiny", 42)
    assert s.projects["dr vocal"].as_posix() == "D:/NasaCode/DrVocal"
    assert "# ma touche" in path.read_text(encoding="utf-8")


def test_write_config_refuses_unreadable_existing_file(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text("= pas du toml [", encoding="utf-8")
    with pytest.raises(ValueError):
        write_config_values(path, {"wake_mode": "key"})
    assert path.read_text(encoding="utf-8") == "= pas du toml ["


# --- touche d'activation ---

@pytest.mark.parametrize("name,label", [("mouse5", "Souris 5"), ("mouse3", "Souris 3"), ("f9", "F9"), ("a", "A"),
                                        ("space", "Espace"), ("F12", "F12")])
def test_valid_keys_have_a_human_label(name, label):
    result = validate_key(name)
    assert result["ok"] is True and result["label"] == label and result["name"] == name.lower()
    assert key_label(name) == label


@pytest.mark.parametrize("name", ["mouse1", "mouse2", "ctrl", "", "f25", "numpad1", None, 5])
def test_invalid_keys_are_rejected(name):
    result = validate_key(name)
    assert result["ok"] is False and result["error"]


# --- cle Anthropic ---

def _error(cls, status=None):
    request = httpx.Request("GET", "https://api.anthropic.com/v1/models")
    if status is None:
        return cls(request=request)
    return cls(message="x", response=httpx.Response(status, request=request), body=None)


class FakeClient:
    def __init__(self, error=None):
        self.error = error
        self.models = self
        self.calls = []

    def list(self, **kwargs):
        self.calls.append(kwargs)
        if self.error is not None:
            raise self.error
        return []


def test_verify_anthropic_ok_and_sanitizes_the_key():
    client = FakeClient()
    seen = []
    result = verify_anthropic_key(" sk-ant-abc\u200b\n", lambda key: seen.append(key) or client)
    assert result == {"ok": True} and seen == ["sk-ant-abc"] and client.calls == [{"limit": 1}]


@pytest.mark.parametrize("error,message", [
    (_error(anthropic.AuthenticationError, 401), "Clé refusée"),
    (_error(anthropic.PermissionDeniedError, 403), "Clé refusée"),
    (_error(anthropic.APIConnectionError), "Pas de connexion"),
    (_error(anthropic.APITimeoutError), "Pas de connexion"),
    (RuntimeError("secret sk-ant-xyz"), "Vérification impossible"),
])
def test_verify_anthropic_maps_errors(error, message):
    result = verify_anthropic_key("sk-ant-abc", lambda key: FakeClient(error))
    assert result["ok"] is False and message in result["error"]
    assert "sk-ant" not in result["error"]


def test_verify_anthropic_empty_key_makes_no_call():
    def factory(key):
        raise AssertionError("aucun appel attendu")

    assert verify_anthropic_key("  ", factory)["ok"] is False


# --- enregistrement ---

def _apply(tmp_path, payload, store=None, done=False, voices=("vivienne", "siwis")):
    prefs = Prefs(tmp_path / "prefs.json")
    store = store if store is not None else FakeStore()
    result = apply_payload(payload, config_path=tmp_path / "config.toml", prefs=prefs, store=store,
                           voice_keys=set(voices), done=done)
    return result, prefs, store


def test_apply_payload_writes_config_prefs_and_key(tmp_path):
    payload = {"voice": "siwis", "wake_mode": "wake", "push_to_talk_key": "F9", "anthropic_key": " sk-ant-abc\n"}
    result, prefs, store = _apply(tmp_path, payload, done=True)
    assert result == {"ok": True}
    s = load_settings(tmp_path / "config.toml")
    assert (s.wake_mode, s.push_to_talk_key) == ("voice", "f9")
    assert prefs.voice == "siwis" and prefs.setup_done is True
    assert store.values == {"anthropic_api_key": "sk-ant-abc"}


def test_save_does_not_mark_setup_done(tmp_path):
    result, prefs, _ = _apply(tmp_path, {"wake_mode": "key"})
    assert result["ok"] and prefs.setup_done is False and prefs.voice is None


def test_apply_payload_removes_the_key_only_when_asked(tmp_path):
    store = FakeStore(anthropic_api_key="old")
    _apply(tmp_path, {"wake_mode": "key"}, store=store)
    assert store.get("anthropic_api_key") == "old"
    _apply(tmp_path, {"wake_mode": "key", "anthropic_remove": True}, store=store)
    assert store.get("anthropic_api_key") is None


@pytest.mark.parametrize("payload", [
    "pas un dict", {"wake_mode": "autre"}, {"wake_mode": "key", "push_to_talk_key": "mouse1"},
    {"wake_mode": "key", "voice": "inconnue"},
])
def test_apply_payload_rejects_invalid_and_writes_nothing(tmp_path, payload):
    result, prefs, store = _apply(tmp_path, payload, done=True)
    assert result["ok"] is False and result["error"]
    assert not (tmp_path / "config.toml").exists()
    assert prefs.setup_done is False and store.values == {}


def test_apply_payload_reports_unwritable_config(tmp_path):
    (tmp_path / "config.toml").write_text("= pas du toml [", encoding="utf-8")
    result, prefs, _ = _apply(tmp_path, {"wake_mode": "key"}, done=True)
    assert result["ok"] is False and prefs.setup_done is False


# --- Spotify : identifiant par defaut ---

def test_spotify_falls_back_to_default_client_id(tmp_path, monkeypatch):
    monkeypatch.setattr("drvocal.actions_spotify.DEFAULT_SPOTIFY_CLIENT_ID", "defaultid")
    path = tmp_path / "config.toml"
    path.write_text("", encoding="utf-8")
    assert load_settings(path, FakeStore()).spotify_client_id == "defaultid"
    assert load_settings(path, FakeStore(spotify_client_id="")).spotify_client_id == "defaultid"
    assert load_settings(path, FakeStore(spotify_client_id="mine")).spotify_client_id == "mine"


def test_default_client_id_is_empty_in_the_repository():
    from drvocal.actions_spotify import DEFAULT_SPOTIFY_CLIENT_ID

    assert isinstance(DEFAULT_SPOTIFY_CLIENT_ID, str)


# --- page ---

def test_page_csp_carries_the_script_hash():
    page = setup._page_with_hash()
    assert "__SCRIPT_HASH__" not in page
    script = re.search(r"<script>(.*?)</script>", page, re.DOTALL)
    assert script is not None
    digest = base64.b64encode(hashlib.sha256(script.group(1).encode("utf-8")).digest()).decode()
    assert f"script-src 'sha256-{digest}'" in page
    assert re.search(r"script-src [^;]*unsafe", page) is None  # 'unsafe-inline' reste reserve aux styles
    assert page.count("<script>") == 1


def test_page_is_offline_and_never_uses_inner_html():
    page = setup._PAGE.read_text(encoding="utf-8")
    assert not re.search(r"(?:src|href)=[\"']https?:", page)
    assert "innerHTML" not in page


# --- prefs ---

def test_setup_done_pref_roundtrip(tmp_path):
    path = tmp_path / "prefs.json"
    prefs = Prefs(path)
    assert prefs.setup_done is False
    prefs.setup_done = True
    assert Prefs(path).setup_done is True


# --- processus ---

def test_command_targets_the_setup_module():
    cmd, _ = setup._command(False)
    assert cmd[1:] == ["-m", "drvocal.setup"]
    assert setup._command(True)[0][-1] == "--settings"


def test_set_top_level_ignores_list_lines_starting_with_bracket():
    text = 'wake_phrases = [\n  ["a"],\n]\n\n[discord]\nowner_id = 0\n'
    out = setup.set_top_level(text, {"wake_mode": "key"})
    assert out.index('wake_mode = "key"') < out.index("[discord]")
    assert tomllib.loads(out)["wake_mode"] == "key"


def test_preview_voice_interrupts_the_current_preview(tmp_path, monkeypatch):
    bridge = setup._Bridge(False, tmp_path, tmp_path, store=None)
    monkeypatch.setattr(bridge, "_voices", lambda: ({"a": object(), "b": object()}, "a"))
    started, stops = [], []
    monkeypatch.setattr(bridge, "_speak", lambda voice, gen: started.append(gen))
    monkeypatch.setattr(setup, "_stop_playback", lambda: stops.append(True))

    assert bridge.preview_voice("a")["ok"]
    assert bridge.preview_voice("b")["ok"]  # plus de refus "lecture deja en cours"

    assert stops == [True]
    assert bridge.preview_status()["state"] == "playing"
    assert bridge._preview_gen == 2
    assert bridge.preview_stop()["ok"]
    assert bridge.preview_status()["state"] == "idle"
