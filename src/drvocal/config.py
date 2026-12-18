"""Chargement des reglages (config.toml) ; les secrets viennent du SecretStore."""
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from drvocal.secrets_store import SecretStore
from drvocal.storage import documents_dir
from drvocal.voices import ONLINE_VOICES, fold

DEFAULT_WAKE_PHRASES = ["dis bolek"]
SCHEMA_VERSION = 1


class ConfigError(Exception):
    """Fichier de configuration illisible ou invalide."""


@dataclass(frozen=True)
class Settings:
    wake_phrases: list[str]
    notes_dir: Path
    projects: dict[str, Path]
    discord_hotkeys: dict[str, str]
    discord_channels: dict[str, int]
    discord_members: dict[str, int]
    spotify_client_id: str
    discord_bot_token: str
    stt_model: str
    stt_device: str
    second_screen_index: int
    synonyms: dict[str, str] = field(default_factory=dict)
    simulated_hotkeys_enabled: bool = False
    discord_owner_id: int = 0
    wake_mode: str = "key"  # "voice" ou "key" : touche tant que le modele vocal n'est pas valide
    push_to_talk_key: str = "mouse5"
    wake_models_dir: Path = Path("models/wake")  # relatif a data_dir() (resolu par l'app)
    wake_threshold: float = 0.9
    wake_verify: bool = True  # transcrit le reveil et exige la phrase avant le bip (~2,5 s de plus)
    tts_voice: Path = Path("models/piper/fr_FR-siwis-medium.onnx")  # idem, relatif a data_dir()
    # voix Piper russe, secours de la voix russe en ligne (hors de models/piper : pas proposee comme voix)
    tts_russian_voice: Path = Path("models/piper_ru/ru_RU-irina-medium.onnx")
    sounds: dict[str, Path] = field(default_factory=dict)
    command_log: bool = True
    stt_hotwords: bool = True
    stt_vocabulary: list[str] = field(default_factory=list)
    claude_command: str | None = None  # chemin de claude.exe ; sinon cherche dans le PATH
    talk: bool = True  # confirmations et reponses parlees (le mode silencieux se change a la voix)
    brain_enabled: bool = True  # questions libres vers le cerveau
    brain_provider: str = "claude"  # "claude" (API Anthropic) ou "ollama" (local)
    claude_model: str = "claude-haiku-5-5"
    anthropic_api_key: str = field(default="", repr=False)  # coffre chiffre (tools/set_anthropic_key.py), jamais dans config.toml
    brain_model: str = "qwen3.5:9b"
    brain_url: str = "http://localhost:11434"
    brain_timeout_s: float = 30.0
    web_search_enabled: bool = True  # recherche web (Claude : serveur Anthropic ; Ollama : seulement avec sa cle)
    ollama_api_key: str = field(default="", repr=False)  # coffre chiffre (tools/set_ollama_key.py), jamais dans config.toml
    follow_up_s: float = 6.0  # ecoute sans mot de reveil apres une reponse
    tts_volume: float = 1.0  # volume de la voix, de 0.0 (muet) a 1.0
    tts_online: bool = True  # voix neuronales Microsoft (edge-tts), repli sur tts_voice sans reseau
    tts_online_voice: str = "vivienne"  # cle de voices.ONLINE_VOICES (nom sans accent, minuscule)


def _as_bool(value: object) -> bool:
    if not isinstance(value, bool):
        raise ValueError(f"booleen attendu, recu {value!r}")
    return value


def _as_str_list(value: object) -> list[str]:
    if not isinstance(value, list):
        raise ValueError(f"liste attendue, recu {value!r}")
    return [str(v).strip() for v in value if str(v).strip()]


def _read_toml(path: Path) -> dict:
    try:
        with path.open("rb") as f:
            return tomllib.load(f)
    except OSError as e:
        raise ConfigError(f"Impossible de lire {path} : {e}") from e
    except tomllib.TOMLDecodeError as e:
        raise ConfigError(f"TOML invalide dans {path} : {e}") from e


def _migrate_0_to_1(data: dict) -> dict:
    return {**data, "schema_version": 1}


MIGRATIONS = {0: _migrate_0_to_1}  # version de depart -> fonction qui produit la suivante


def migrate_config(data: dict) -> dict:
    """Fait passer une config lue a la version courante, pas a pas ; version future : ConfigError."""
    version = data.get("schema_version", 0)
    if isinstance(version, bool) or not isinstance(version, int) or version < 0:
        raise ConfigError(f"schema_version invalide : {version!r}")
    if version > SCHEMA_VERSION:
        raise ConfigError(f"config.toml est en version {version}, ce Dr Vocal ne comprend que jusqu'a la version "
                          f"{SCHEMA_VERSION} : mettez Dr Vocal a jour")
    while version < SCHEMA_VERSION:
        data = MIGRATIONS[version](data)
        version += 1
    return data


def load_settings(config_path: Path, store: SecretStore | None = None, *, missing_ok: bool = False) -> Settings:
    if missing_ok and not config_path.exists():
        data: dict = {}
    else:
        data = _read_toml(config_path)
    data = migrate_config(data)

    def secret(name: str) -> str:
        return (store.get(name) if store is not None else None) or ""

    from drvocal.audio.push_to_talk import resolve_key  # import tardif : evite un cycle avec actions_hotkeys

    def spotify_client_id() -> str:
        own = secret("spotify_client_id") or str(data.get("spotify_client_id", ""))
        if own:
            return own
        from drvocal.actions_spotify import DEFAULT_SPOTIFY_CLIENT_ID  # import tardif : spotipy est lourd

        return DEFAULT_SPOTIFY_CLIENT_ID  # app Spotify de Dr Vocal, tant que l'utilisateur n'a pas la sienne

    discord = data.get("discord", {})
    try:
        wake_mode = str(data.get("wake_mode", "key")).strip().lower()
        if wake_mode not in ("voice", "key"):
            raise ValueError(f"wake_mode doit valoir 'voice' ou 'key', recu {wake_mode!r}")
        provider = str(data.get("brain_provider", "claude")).strip().lower()
        if provider not in ("claude", "ollama"):
            raise ValueError(f"brain_provider doit valoir 'claude' ou 'ollama', recu {provider!r}")
        volume = float(data.get("tts_volume", 1.0))
        if not 0.0 <= volume <= 1.0:
            raise ValueError(f"tts_volume doit etre entre 0.0 et 1.0, recu {volume!r}")
        online_voice = fold(str(data.get("tts_online_voice", "vivienne")))
        if online_voice not in {fold(name) for name in ONLINE_VOICES}:
            raise ValueError(f"tts_online_voice inconnue : {online_voice!r} "
                             f"(voix : {', '.join(ONLINE_VOICES)})")
        key = str(data.get("push_to_talk_key", "mouse5")).strip().lower()
        if resolve_key(key) is None:
            raise ValueError(f"push_to_talk_key inconnue : {key!r}")
        return Settings(
            wake_phrases=[str(p).strip().lower() for p in data.get("wake_phrases", DEFAULT_WAKE_PHRASES)],
            notes_dir=Path(data.get("notes_dir", documents_dir() / "NOTES")),
            projects={str(k).strip().lower(): Path(v) for k, v in data.get("projects", {}).items()},
            discord_hotkeys={str(k): str(v) for k, v in discord.get("hotkeys", {}).items()},
            discord_channels={str(k): int(v) for k, v in discord.get("channels", {}).items()},
            discord_members={str(k): int(v) for k, v in discord.get("members", {}).items()},
            spotify_client_id=spotify_client_id(),
            discord_bot_token=secret("discord_bot_token"),
            stt_model=str(data.get("stt_model", "small")),
            stt_device=str(data.get("stt_device", "cpu")),
            second_screen_index=int(data.get("second_screen_index", 1)),
            synonyms={str(k).strip().lower(): str(v).strip().lower()
                      for k, v in data.get("synonyms", {}).items()},
            simulated_hotkeys_enabled=_as_bool(data.get("simulated_hotkeys_enabled", False)),
            discord_owner_id=int(discord.get("owner_id", 0)),
            wake_mode=wake_mode,
            push_to_talk_key=key,
            wake_models_dir=Path(data.get("wake_models_dir", "models/wake")),
            wake_threshold=float(data.get("wake_threshold", 0.9)),
            wake_verify=bool(data.get("wake_verify", True)),
            tts_voice=Path(data.get("tts_voice", "models/piper/fr_FR-siwis-medium.onnx")),
            tts_russian_voice=Path(data.get("tts_russian_voice", "models/piper_ru/ru_RU-irina-medium.onnx")),
            sounds={str(k): Path(v) for k, v in data.get("sounds", {}).items()},
            command_log=_as_bool(data.get("command_log", True)),
            stt_hotwords=_as_bool(data.get("stt_hotwords", True)),
            stt_vocabulary=_as_str_list(data.get("stt_vocabulary", [])),
            claude_command=str(data["claude_command"]).strip() or None if "claude_command" in data else None,
            talk=_as_bool(data.get("talk", True)),
            brain_enabled=_as_bool(data.get("brain_enabled", True)),
            brain_provider=provider,
            claude_model=str(data.get("claude_model", "claude-haiku-5-5")).strip(),
            anthropic_api_key=secret("anthropic_api_key"),
            brain_model=str(data.get("brain_model", "qwen3.5:9b")).strip(),
            brain_url=str(data.get("brain_url", "http://localhost:11434")).strip(),
            brain_timeout_s=float(data.get("brain_timeout_s", 30.0)),
            web_search_enabled=_as_bool(data.get("web_search_enabled", True)),
            ollama_api_key=secret("ollama_api_key"),
            follow_up_s=float(data.get("follow_up_s", 6.0)),
            tts_volume=volume,
            tts_online=_as_bool(data.get("tts_online", True)),
            tts_online_voice=online_voice,
        )
    except (TypeError, ValueError, AttributeError) as e:
        raise ConfigError(f"Valeur invalide dans {config_path} : {e}") from e
