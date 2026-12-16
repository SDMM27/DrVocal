import logging
import subprocess
import sys
from pathlib import Path

from drvocal.__main__ import check, load_config, setup_logging
from drvocal.secrets_store import SecretStore


def test_missing_config_gives_defaults(tmp_path):
    s = load_config(tmp_path, SecretStore(tmp_path / "s"))
    assert s.wake_mode == "key" and s.projects == {}


def test_config_from_directory_and_secrets_from_store(tmp_path):
    (tmp_path / "config.toml").write_text('wake_mode = "voice"\n', encoding="utf-8")
    store = SecretStore(tmp_path / "s")
    store.set("discord_bot_token", "tok")
    s = load_config(tmp_path, store)
    assert (s.wake_mode, s.discord_bot_token) == ("voice", "tok")


def test_debug_log_never_contains_spotify_headers(tmp_path, monkeypatch):
    monkeypatch.setenv("DRVOCAL_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("DRVOCAL_LOG_LEVEL", "DEBUG")
    path = setup_logging()
    try:
        logging.getLogger("drvocal.app").debug("transcription : mets daft punk")
        logging.getLogger("spotipy.client").debug("Headers: {'Authorization': 'Bearer SECRET'}")
        logging.getLogger("urllib3.connectionpool").debug("GET /v1/search?q=daft")
        for h in logging.getLogger().handlers:
            h.flush()
        text = path.read_text(encoding="utf-8")
    finally:
        logging.basicConfig(force=True)
        for h in logging.getLogger().handlers:
            h.close()
    assert path.parent == tmp_path / "logs"
    assert "mets daft punk" in text
    assert "SECRET" not in text and "/v1/search" not in text


def _isolated_env(tmp_path):
    import os
    env = dict(os.environ)
    env.update(DRVOCAL_CONFIG_DIR=str(tmp_path / "cfg"), DRVOCAL_DATA_DIR=str(tmp_path / "data"))
    return env


def test_check_flag_runs_from_any_directory(tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    done = subprocess.run([sys.executable, "-m", "drvocal", "--check"], cwd=work, env=_isolated_env(tmp_path),
                          capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert done.returncode == 0, done.stderr
    assert str(tmp_path / "cfg") in done.stdout and str(tmp_path / "data") in done.stdout
    assert "spotify_token : non" in done.stdout


def test_check_reports_invalid_config(tmp_path, monkeypatch, capsys):
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    (cfg / "config.toml").write_text("schema_version = 99\n", encoding="utf-8")
    monkeypatch.setenv("DRVOCAL_CONFIG_DIR", str(cfg))
    monkeypatch.setenv("DRVOCAL_DATA_DIR", str(tmp_path / "data"))
    assert check() == 1
    assert "invalide" in capsys.readouterr().out


def test_check_never_prints_secret_values(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("DRVOCAL_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.setenv("DRVOCAL_DATA_DIR", str(tmp_path / "data"))
    store = SecretStore(tmp_path / "data" / "secrets")
    store.set("discord_bot_token", "VALEUR-SECRETE")
    assert check(store) == 0
    out = capsys.readouterr().out
    assert "discord_bot_token : oui" in out and "VALEUR-SECRETE" not in out


def _claude_settings(settings, projects):
    from dataclasses import replace

    return replace(settings, projects=projects)


def test_no_claude_voice_without_claude_code(settings, monkeypatch, tmp_path):
    import drvocal.claude_cli as claude_cli
    from drvocal.__main__ import _make_claude_voice

    monkeypatch.setattr(claude_cli, "find_claude", lambda configured: None)
    assert _make_claude_voice(_claude_settings(settings, {"p": tmp_path}), object(), lambda e: None) is None


def test_no_claude_voice_without_valid_project(settings, monkeypatch, tmp_path):
    import drvocal.claude_cli as claude_cli
    from drvocal.__main__ import _make_claude_voice

    monkeypatch.setattr(claude_cli, "find_claude", lambda configured: "claude.exe")
    projects = {"absent": tmp_path / "absent"}
    assert _make_claude_voice(_claude_settings(settings, projects), object(), lambda e: None) is None
    assert _make_claude_voice(_claude_settings(settings, {}), object(), lambda e: None) is None


def test_claude_voice_is_built_and_started_with_valid_projects(settings, monkeypatch, tmp_path):
    import drvocal.claude_cli as claude_cli
    import drvocal.claude_voice as claude_voice
    from drvocal.__main__ import _make_claude_voice

    built = []

    class FakeVoice:
        def __init__(self, cli, registry, projects, notify, error, play):
            built.append((cli, registry, projects, notify, error, play))
            self.started = False

        def start(self):
            self.started = True

    class Player:
        def play(self, name):
            pass

    project = tmp_path / "projet"
    project.mkdir()
    monkeypatch.setenv("DRVOCAL_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(claude_cli, "find_claude", lambda configured: "claude.exe")
    monkeypatch.setattr(claude_voice, "ClaudeVoice", FakeVoice)
    pushed = []
    voice = _make_claude_voice(
        _claude_settings(settings, {"ok": project, "absent": tmp_path / "absent"}), Player(), pushed.append)
    assert isinstance(voice, FakeVoice) and voice.started
    (_, _, projects, notify, error, _), = built
    assert projects == {"ok": project}
    notify("a")
    error("b")
    assert [(e.kind, e.text) for e in pushed] == [("text", "a"), ("error", "b")]


# --- assistant conversationnel : cerveau et menu de l'icone ---

def _settings(**changes):
    from dataclasses import replace

    from drvocal.config import load_settings
    return replace(load_settings(Path("absent.toml"), missing_ok=True), **changes)


def test_brain_without_key_has_no_search():
    from drvocal.__main__ import _make_brain
    brain = _make_brain(_settings(brain_provider="ollama", ollama_api_key=""), on_search=None)
    assert brain is not None and brain._search is None


def test_brain_with_key_searches():
    from drvocal.__main__ import _make_brain
    brain = _make_brain(_settings(brain_provider="ollama", ollama_api_key="k"), on_search=None)
    assert brain is not None and brain._search is not None


def test_claude_brain_with_key():
    from drvocal.__main__ import _make_brain
    from drvocal.brain_claude import ClaudeBrain
    brain = _make_brain(_settings(anthropic_api_key="sk-ant-test"), on_search=None)
    assert isinstance(brain, ClaudeBrain)


def test_claude_brain_without_key_is_unavailable(caplog):
    from drvocal.__main__ import _make_brain
    with caplog.at_level(logging.INFO):
        assert _make_brain(_settings(anthropic_api_key=""), on_search=None) is None
    assert "set_anthropic_key.py" in caplog.text


async def test_warm_up_asks_for_the_small_context(monkeypatch):
    import json
    import urllib.request

    from drvocal.__main__ import _warm_up
    bodies = []

    class Resp:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self):
            return b"{}"

    def fake_urlopen(req, timeout):
        bodies.append(json.loads(req.data))
        return Resp()

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    await _warm_up(_settings(brain_provider="ollama"))
    assert bodies[0]["options"] == {"num_ctx": 4096}


def test_no_brain_when_silent_by_config():
    from drvocal.__main__ import _make_brain
    assert _make_brain(_settings(talk=False), on_search=None) is None
    assert _make_brain(_settings(brain_enabled=False), on_search=None) is None


def test_assistant_menu_drives_assistant_in_loop():
    from drvocal.__main__ import assistant_menu

    class FakeAssistant:
        silent = False
        voice = "siwis"

        def set_voice(self, key):
            self.voice = key

        def set_silent(self, value):
            self.silent = value

        def current_voice(self):
            return self.voice

    slot: list = []
    queued: list = []
    voices = {"siwis": Path("fr_FR-siwis-medium.onnx"), "tom": Path("fr_FR-tom-medium.onnx")}
    voice_menu, silent = assistant_menu(slot, voices, queued.append)
    voice_menu.entries[1].action()  # assistant pas encore cree : rien
    assert queued == []
    slot.append(FakeAssistant())
    voice_menu.entries[1].action()
    silent.action()
    for run in queued:
        run()
    assert slot[0].voice == "tom" and slot[0].silent is True
    assert voice_menu.entries[1].checked() is True and silent.checked() is True


def test_first_run_setup_launches_until_done(tmp_path):
    from drvocal.__main__ import first_run_setup
    from drvocal.prefs import Prefs

    calls = []
    path = tmp_path / "prefs.json"
    assert first_run_setup(path, lambda: calls.append(1)) is True  # fermee sans terminer : revient au prochain lancement
    assert first_run_setup(path, lambda: calls.append(2)) is True
    Prefs(path).setup_done = True
    assert first_run_setup(path, lambda: calls.append(3)) is False
    assert calls == [1, 2]


def test_first_run_setup_failure_never_blocks_startup(tmp_path):
    from drvocal.__main__ import first_run_setup

    def broken():
        raise OSError("pas de pythonw")

    assert first_run_setup(tmp_path / "prefs.json", broken) is True


def _main_stopped_at_config(tmp_path, monkeypatch, launcher):
    import drvocal.__main__ as app
    from drvocal.config import ConfigError

    monkeypatch.setenv("DRVOCAL_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.setenv("DRVOCAL_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(app, "setup_logging", lambda: tmp_path / "log")
    monkeypatch.setattr("drvocal.single_instance.acquire_single_instance", lambda: object())
    monkeypatch.setattr(app, "migrate_from_checkout", lambda store: [])

    def stop(*args, **kwargs):
        raise ConfigError("stop")

    monkeypatch.setattr(app, "load_config", stop)  # on s'arrete avant micro, ecran et icone
    return app.main([], setup_launcher=launcher)


def test_main_runs_setup_before_loading_config_on_first_run(tmp_path, monkeypatch):
    calls = []
    assert _main_stopped_at_config(tmp_path, monkeypatch, lambda: calls.append(1)) == 1
    assert calls == [1]


def test_main_skips_setup_once_done(tmp_path, monkeypatch):
    from drvocal.prefs import Prefs

    (tmp_path / "cfg").mkdir()
    Prefs(tmp_path / "cfg" / "prefs.json").setup_done = True
    calls = []
    assert _main_stopped_at_config(tmp_path, monkeypatch, lambda: calls.append(1)) == 1
    assert calls == []


def test_spotify_not_registered_without_token(tmp_path, monkeypatch):
    """Sans jeton, spotipy ouvrirait le navigateur a chaque lancement : Spotify reste desactive."""
    import drvocal.actions_spotify as spotify
    from drvocal.__main__ import _register_optional

    def boom(*args, **kwargs):
        raise AssertionError("Spotify ne doit pas etre construit sans jeton")

    monkeypatch.setattr(spotify, "build_client", boom)
    settings = load_config(tmp_path, store=SecretStore(tmp_path / "secrets"))
    assert settings.spotify_client_id  # app par defaut
    assert _register_optional(None, settings, None, None, set(), SecretStore(tmp_path / "secrets")) is None
