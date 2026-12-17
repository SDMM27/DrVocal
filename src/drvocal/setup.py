"""Assistant de premier lancement et page de reglages de Dr Vocal.

`python -m drvocal.setup` ouvre l'assistant, `python -m drvocal.setup --settings` la page de reglages.
Process a part : la boucle de pywebview est deja prise par le deuxieme ecran du process principal.
Les reglages enregistres ici s'appliquent au prochain lancement de Dr Vocal.

Les fonctions pures (ecriture de config.toml, validation de touche, verification de cle) n'ont pas besoin
de pywebview ; la fenetre n'est importee qu'a l'ouverture.
"""
from __future__ import annotations

import base64
import hashlib
import logging
import re
import subprocess
import sys
import threading
import tomllib
from collections.abc import Callable
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

from drvocal.prefs import Prefs
from drvocal.secrets_store import SecretStore, describe_key, sanitize_key

log = logging.getLogger("drvocal.setup")

_PAGE = Path(__file__).with_name("setup.html")
_MUTEX_NAME = "Local\\DrVocalSetup"
_ERROR_ALREADY_EXISTS = 183
TITLE_WIZARD = "Dr Vocal — configuration"
TITLE_SETTINGS = "Dr Vocal — réglages"
PREVIEW_TEXT = "Bonjour, je suis Dr Vocal."
MIC_RATE = 16000
MIC_GAIN = 8.0  # une voix normale (RMS ~0,05 a 0,2) remplit la jauge
WAKE_MODES = {"key": "key", "wake": "voice"}  # valeur de la page -> wake_mode de config.toml
LINKS = {"anthropic": "https://console.anthropic.com/settings/keys",
         "spotify_dashboard": "https://developer.spotify.com/dashboard"}
_SPOTIFY_ID = re.compile(r"[A-Za-z0-9]{16,64}")

ERR_MIC = "Micro introuvable ou occupé"


# --- page -----------------------------------------------------------------------------------------------

def _page_with_hash() -> str:
    """Page avec le hash du script inline dans la CSP (aucun 'unsafe-inline' pour les scripts)."""
    page = _PAGE.read_text(encoding="utf-8")
    match = re.search(r"<script>(.*?)</script>", page, re.DOTALL)
    if match is None:
        raise RuntimeError("setup.html sans <script>")
    digest = base64.b64encode(hashlib.sha256(match.group(1).encode("utf-8")).digest()).decode()
    return page.replace("__SCRIPT_HASH__", digest)


# --- config.toml ----------------------------------------------------------------------------------------

_TABLE_HEADER = re.compile(r"^\s*\[\[?\s*[A-Za-z0-9_\-\"'. ]+\]\]?\s*(#.*)?$")  # [table] ou [[tableau]], pas une ligne de liste


def toml_string(value: str) -> str:
    """Chaine TOML de base ("...") : antislash, guillemet et caracteres de controle echappes."""
    out = []
    for c in value:
        if c == "\\":
            out.append("\\\\")
        elif c == '"':
            out.append('\\"')
        elif c == "\n":
            out.append("\\n")
        elif c == "\r":
            out.append("\\r")
        elif c == "\t":
            out.append("\\t")
        elif ord(c) < 0x20 or ord(c) == 0x7F:
            out.append(f"\\u{ord(c):04x}")
        else:
            out.append(c)
    return '"' + "".join(out) + '"'


def set_top_level(text: str, values: dict[str, str]) -> str:
    """Fixe des `cle = "valeur"` au niveau racine de `text` en gardant toutes les autres lignes et commentaires.

    Une affectation racine existante (avant le premier `[tableau]`) est remplacee ; sinon la ligne est ajoutee
    juste avant le premier tableau (ou a la fin). Texte vide : demarre par `schema_version = 1`.
    """
    newline = "\r\n" if "\r\n" in text else "\n"
    lines = text.splitlines()
    if not text.strip():
        lines = ["schema_version = 1"]
    header = next((i for i, line in enumerate(lines) if _TABLE_HEADER.match(line)), None)
    first_table = len(lines) if header is None else header
    for key, value in values.items():
        new = f"{key} = {toml_string(value)}"
        pattern = re.compile(rf"^\s*{re.escape(key)}\s*=")
        at = next((i for i in range(first_table) if pattern.match(lines[i])), None)
        if at is not None:
            lines[at] = new
            continue
        pos = first_table
        if header is not None:
            while pos > 0 and lines[pos - 1].lstrip().startswith("#"):
                pos -= 1  # commentaire colle au tableau : il reste avec lui
            while pos > 0 and not lines[pos - 1].strip():
                pos -= 1  # lignes vides de separation : la valeur se place avant elles
        lines.insert(pos, new)
        first_table += 1
    return newline.join(lines) + newline


def write_config_values(path: Path, values: dict[str, str]) -> None:
    """Met a jour config.toml (cree si absent) de facon atomique ; ValueError si le resultat n'est pas du TOML."""
    try:
        old = path.read_bytes().decode("utf-8")
    except FileNotFoundError:
        old = ""
    new = set_top_level(old, values)
    try:
        tomllib.loads(new)
    except tomllib.TOMLDecodeError as exc:
        raise ValueError("config.toml illisible") from exc
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(new.encode("utf-8"))
    tmp.replace(path)


# --- touche d'activation ----------------------------------------------------------------------------------

_KEY_LABELS = {"space": "Espace", "enter": "Entrée", "tab": "Tab", "esc": "Échap", "escape": "Échap",
               "backspace": "Retour arrière", "insert": "Inser", "delete": "Suppr", "home": "Début", "end": "Fin",
               "pageup": "Page précédente", "pagedown": "Page suivante", "left": "Flèche gauche", "up": "Flèche haut",
               "right": "Flèche droite", "down": "Flèche bas"}


def key_label(name: str) -> str:
    name = name.strip().lower()
    if re.fullmatch(r"mouse\d", name):
        return f"Souris {name[-1]}"
    return _KEY_LABELS.get(name) or name.upper()


def validate_key(raw: object) -> dict:
    """Valide une touche ou un bouton de souris pour le mode « touche » : {ok, name, label} ou {ok, error}."""
    from drvocal.audio.push_to_talk import resolve_key

    name = raw.strip().lower() if isinstance(raw, str) else ""
    if name in ("mouse1", "mouse2"):
        return {"ok": False, "error": "Le clic gauche et le clic droit servent à tout le reste : choisis un autre bouton."}
    if not name or resolve_key(name) is None:
        return {"ok": False, "error": "Cette touche n'est pas prise en charge. Essaie une lettre, une touche F1 à F24 "
                                      "ou un bouton de souris (milieu, latéraux)."}
    return {"ok": True, "name": name, "label": key_label(name)}


# --- cle Anthropic ----------------------------------------------------------------------------------------

def _anthropic_client(key: str) -> Any:
    import anthropic

    return anthropic.Anthropic(api_key=key, timeout=10)


def verify_anthropic_key(raw: object, client_factory: Callable[[str], Any] = _anthropic_client) -> dict:
    """Appelle l'API avec la cle (liste de modeles, sans cout) ; la cle n'est jamais journalisee."""
    import anthropic

    key = sanitize_key(raw) if isinstance(raw, str) else ""
    if not key:
        return {"ok": False, "error": "Colle d'abord ta clé."}
    try:
        client_factory(key).models.list(limit=1)
    except (anthropic.AuthenticationError, anthropic.PermissionDeniedError):
        return {"ok": False, "error": "Clé refusée. Vérifie que tu l'as copiée en entier."}
    except anthropic.APIConnectionError:  # inclut le delai depasse
        return {"ok": False, "error": "Pas de connexion à Internet."}
    except Exception as exc:
        log.warning("verification de la cle Anthropic impossible (%s)", type(exc).__name__)
        return {"ok": False, "error": "Vérification impossible pour le moment."}
    return {"ok": True}


# --- enregistrement ---------------------------------------------------------------------------------------

ANTHROPIC_SECRET = "anthropic_api_key"


def apply_payload(payload: object, *, config_path: Path, prefs: Prefs, store: SecretStore, voice_keys: set[str],
                  done: bool = False) -> dict:
    """Valide puis ecrit les choix de la page ; rien n'est ecrit si un champ est invalide."""
    if not isinstance(payload, dict):
        return {"ok": False, "error": "Données invalides."}
    page_mode = payload.get("wake_mode", "key")
    if page_mode not in WAKE_MODES:
        return {"ok": False, "error": "Mode d'activation inconnu."}
    values = {"wake_mode": WAKE_MODES[page_mode]}
    if payload.get("push_to_talk_key"):
        checked = validate_key(payload["push_to_talk_key"])
        if not checked["ok"]:
            return checked
        values["push_to_talk_key"] = checked["name"]
    voice = payload.get("voice")
    if voice is not None and voice not in voice_keys:
        return {"ok": False, "error": "Voix inconnue."}
    key = payload.get("anthropic_key")
    key = sanitize_key(key) if isinstance(key, str) else ""
    try:
        write_config_values(config_path, values)
        if voice is not None:
            prefs.voice = voice
        if key:
            store.set(ANTHROPIC_SECRET, key)
        elif payload.get("anthropic_remove") is True:
            store.delete(ANTHROPIC_SECRET)
        if done:
            prefs.setup_done = True
    except (OSError, ValueError) as exc:
        log.warning("enregistrement des reglages impossible (%s)", type(exc).__name__)
        return {"ok": False, "error": "Enregistrement impossible : vérifie que tu peux écrire dans le dossier de configuration."}
    return {"ok": True}


# --- processus ----------------------------------------------------------------------------------------------

def _command(settings: bool) -> tuple[list[str], Path | None]:
    exe = Path(sys.executable).with_name("pythonw.exe")
    if not exe.exists():
        exe = Path(sys.executable)
    root = Path(__file__).resolve().parents[2]
    cmd = [str(exe), "-m", "drvocal.setup"] + (["--settings"] if settings else [])
    return cmd, root if root.is_dir() else None


def launch_setup(settings: bool = False) -> None:
    """Ouvre la page de reglages dans un processus detache (sans console) ; leve OSError si impossible."""
    cmd, cwd = _command(settings)
    flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP  # pyright: ignore[reportAttributeAccessIssue]
    subprocess.Popen(cmd, cwd=cwd, creationflags=flags, close_fds=True)


def run_setup_and_wait() -> None:
    """Premier lancement : ouvre l'assistant et attend sa fermeture ; leve OSError si impossible."""
    cmd, cwd = _command(False)
    subprocess.run(cmd, cwd=cwd, check=False)


# --- fenetre ------------------------------------------------------------------------------------------------

def _already_open() -> bool:
    """Instance unique : mutex nomme Windows, garde ouvert jusqu'a la fin du processus."""
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.restype = wintypes.HANDLE
    kernel32.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
    kernel32.CreateMutexW(None, False, _MUTEX_NAME)
    return ctypes.get_last_error() == _ERROR_ALREADY_EXISTS



def _stop_playback() -> None:
    """Coupe l'apercu en cours de lecture."""
    try:
        import sounddevice as sd

        sd.stop()
    except Exception:
        log.debug("arret de la lecture impossible", exc_info=True)

class _Bridge:
    """Seul objet expose a la page : chaque methode renvoie un dict et ne laisse jamais passer d'exception.

    Tout l'etat est dans des attributs prives (pywebview expose les attributs publics).
    """

    def __init__(self, settings_mode: bool, config_dir: Path, data_dir: Path, store: SecretStore) -> None:
        self._settings_mode = settings_mode
        self._config_path = config_dir / "config.toml"
        self._prefs = Prefs(config_dir / "prefs.json")
        self._data_dir = data_dir
        self._store = store
        self._lock = threading.Lock()
        self._window: Any = None
        self._stream: Any = None
        self._level = 0.0
        self._preview: dict = {"state": "idle", "error": ""}
        self._preview_gen = 0  # chaque lecture a son numero : une nouvelle coupe l'ancienne
        self._spotify: dict = {"state": "idle", "error": "", "name": ""}

    def _attach(self, window: Any) -> None:
        self._window = window
        try:
            window.events.closed += self._shutdown
        except Exception:
            log.exception("abonnement a la fermeture impossible")

    def _shutdown(self) -> None:
        self._stop_mic()

    # -- reglages courants

    def _load_settings(self):
        from drvocal.config import ConfigError, load_settings

        try:
            return load_settings(self._config_path, self._store, missing_ok=True)
        except ConfigError:
            return None  # config illisible : les valeurs par defaut servent a l'affichage

    def _voices(self) -> tuple[dict, str | None]:
        """Voix proposees (cle -> Voice) et cle de la voix par defaut de l'application."""
        from drvocal.storage import legacy_root, resolve_data_path
        from drvocal.voices import fold, list_voices

        settings = self._load_settings()
        piper = Path(settings.tts_voice if settings else "models/piper/fr_FR-siwis-medium.onnx")
        online = settings.tts_online if settings else True
        voices = list_voices(resolve_data_path(piper, legacy_root()).parent, online)
        default = fold(settings.tts_online_voice if settings else "vivienne") if online else None
        if default not in voices:
            local = fold(piper.stem.split("-")[1]) if "-" in piper.stem else None
            default = local if local in voices else next(iter(voices), None)
        return voices, default

    def mode(self) -> dict:
        return {"ok": True, "mode": "settings" if self._settings_mode else "wizard"}

    def state(self) -> dict:
        try:
            from drvocal.actions_spotify import DEFAULT_SPOTIFY_CLIENT_ID, REDIRECT_URI
            from drvocal.voices import ONLINE_VOICES, fold, spoken_name

            settings = self._load_settings()
            voices, default = self._voices()
            online_order = [fold(n) for n in ONLINE_VOICES]
            ordered = [k for k in online_order if k in voices] + sorted(k for k in voices if k not in online_order)
            current = self._prefs.voice if self._prefs.voice in voices else default
            key = settings.push_to_talk_key if settings else "mouse5"
            token = self._store.get("spotify_token")
            existing = self._store.get(ANTHROPIC_SECRET)
            return {
                "ok": True, "mode": "settings" if self._settings_mode else "wizard",
                "voices": [{"key": k, "name": spoken_name(voices[k]), "online": isinstance(voices[k], str), "default": k == default}
                           for k in ordered],
                "voice": current,
                "wake_mode": "wake" if settings and settings.wake_mode == "voice" else "key",
                "push_to_talk_key": key, "key_label": key_label(key),
                "spotify_default": bool(DEFAULT_SPOTIFY_CLIENT_ID), "redirect_uri": REDIRECT_URI,
                "spotify_connected": bool(token), "spotify_name": (self._store.get("spotify_display_name") or "") if token else "",
                "anthropic": describe_key(existing) if existing else "",
            }
        except Exception:
            log.exception("lecture des reglages impossible")
            return {"ok": False, "error": "Lecture des réglages impossible."}

    # -- micro

    def mic_start(self) -> dict:
        with self._lock:
            if self._stream is not None:
                return {"ok": True}
            try:
                import sounddevice as sd

                def on_audio(indata, frames, time, status) -> None:
                    rms = float((indata.astype("float64") ** 2).mean() ** 0.5)
                    self._level = min(1.0, rms * MIC_GAIN)

                stream = sd.InputStream(samplerate=MIC_RATE, channels=1, dtype="float32", callback=on_audio)
                stream.start()
            except Exception as exc:
                log.warning("micro inaccessible (%s)", exc)
                return {"ok": False, "error": ERR_MIC}
            self._stream = stream
            return {"ok": True}

    def mic_level(self) -> dict:
        if self._stream is None:
            return {"ok": False, "error": ERR_MIC}
        return {"ok": True, "level": self._level}

    def mic_stop(self) -> dict:
        self._stop_mic()
        return {"ok": True}

    def _stop_mic(self) -> None:
        with self._lock:
            stream, self._stream = self._stream, None
            self._level = 0.0
        if stream is not None:
            try:
                stream.stop()
                stream.close()
            except Exception:
                log.exception("arret du micro impossible")

    # -- voix

    def preview_voice(self, key) -> dict:
        try:
            voices, _ = self._voices()
            voice = voices.get(key) if isinstance(key, str) else None
            if voice is None:
                return {"ok": False, "error": "Voix inconnue."}
            with self._lock:
                interrupt = self._preview["state"] == "playing"
                self._preview_gen += 1
                gen = self._preview_gen
                self._preview = {"state": "playing", "error": ""}
            if interrupt:
                _stop_playback()
            threading.Thread(target=self._speak, args=(voice, gen), name="drvocal-preview", daemon=True).start()
            return {"ok": True}
        except Exception:
            log.exception("lecture de la voix impossible")
            return {"ok": False, "error": "Lecture impossible."}

    def _speak(self, voice, gen: int) -> None:
        import asyncio

        from drvocal.audio.tts import Speaker, edge_synth

        failure: list[str] = []
        played: list[bool] = []
        cached = edge_synth(self._data_dir / "cache" / "voix")

        def online(voice_id, text, cache=True):
            try:
                return cached(voice_id, text, cache=cache)
            except Exception as exc:
                log.warning("voix en ligne indisponible (%s)", exc)
                failure.append("Voix en ligne indisponible : vérifie ta connexion Internet.")
                raise

        def play(audio, rate) -> None:
            import sounddevice as sd

            played.append(True)
            if gen != self._preview_gen:  # une autre voix a ete choisie pendant la synthese
                return
            sd.play(audio, rate)
            sd.wait()

        error = ""
        try:
            asyncio.run(Speaker(voice, play=play, online=online).say(PREVIEW_TEXT))  # Speaker.say avale les erreurs
            if not played:
                error = failure[0] if failure else "Impossible de lire cette voix."
        except Exception:
            log.exception("lecture de la voix impossible")
            error = "Impossible de lire cette voix."
        with self._lock:
            if gen == self._preview_gen:
                self._preview = {"state": "error" if error else "idle", "error": error}

    def preview_stop(self) -> dict:
        with self._lock:
            self._preview_gen += 1
            self._preview = {"state": "idle", "error": ""}
        _stop_playback()
        return {"ok": True}

    def preview_status(self) -> dict:
        return {"ok": True, **self._preview}

    # -- touche

    def check_key(self, name) -> dict:
        try:
            return validate_key(name)
        except Exception:
            log.exception("validation de la touche impossible")
            return {"ok": False, "error": "Touche invalide."}

    # -- liens

    def open_link(self, name) -> dict:
        url = LINKS.get(name) if isinstance(name, str) else None
        if url is None:
            return {"ok": False, "error": "Lien inconnu."}
        try:
            import webbrowser

            webbrowser.open(url)
        except Exception:
            log.exception("ouverture du lien impossible")
            return {"ok": False, "error": "Impossible d'ouvrir le navigateur."}
        return {"ok": True}

    # -- Spotify

    def spotify_connect(self, client_id="") -> dict:
        try:
            from drvocal.actions_spotify import DEFAULT_SPOTIFY_CLIENT_ID

            with self._lock:
                if self._spotify["state"] == "connecting":
                    return {"ok": False, "error": "Une connexion est déjà en cours."}
                own = client_id.strip() if isinstance(client_id, str) else ""
                if own and not _SPOTIFY_ID.fullmatch(own):
                    return {"ok": False, "error": "Ce Client ID ne ressemble pas à celui d'une app Spotify."}
                effective = own or DEFAULT_SPOTIFY_CLIENT_ID
                if not effective:
                    return {"ok": False, "error": "Renseigne le Client ID de ta propre app Spotify."}
                current = self._load_settings()  # meme ordre que Dr Vocal : coffre, config.toml, app par defaut
                previous = current.spotify_client_id if current is not None else DEFAULT_SPOTIFY_CLIENT_ID
                if own:
                    self._store.set("spotify_client_id", own)
                else:
                    self._store.delete("spotify_client_id")  # l'app de Dr Vocal reprend la main
                if previous != effective:
                    self._store.delete("spotify_token")  # le jeton d'une autre app ne sert plus
                    self._store.delete("spotify_display_name")
                self._spotify = {"state": "connecting", "error": "", "name": ""}
            threading.Thread(target=self._spotify_login, args=(effective,), name="drvocal-spotify", daemon=True).start()
            return {"ok": True}
        except Exception:
            log.exception("connexion Spotify impossible")
            return {"ok": False, "error": "Connexion Spotify impossible."}

    def _spotify_login(self, client_id: str) -> None:
        from spotipy import SpotifyException

        result = {"state": "ok", "error": "", "name": ""}
        try:
            from drvocal.actions_spotify import SecretStoreCacheHandler, build_client

            user = build_client(client_id, SecretStoreCacheHandler(self._store)).current_user() or {}
            name = str(user.get("display_name") or user.get("id") or "")
            result["name"] = name
            if name:
                self._store.set("spotify_display_name", name)
        except SpotifyException as exc:
            log.warning("connexion Spotify refusee (HTTP %s)", exc.http_status)
            result = {"state": "error", "name": "", "error": (
                "Accès refusé : ton compte n'est pas autorisé sur cette app Spotify (ou il n'est pas Premium)."
                if exc.http_status == 403 else "Connexion Spotify impossible ou interrompue.")}
        except Exception as exc:
            log.warning("connexion Spotify impossible (%s)", type(exc).__name__)
            result = {"state": "error", "name": "", "error": "Connexion Spotify impossible ou interrompue."}
        with self._lock:
            self._spotify = result

    def spotify_status(self) -> dict:
        with self._lock:
            status = dict(self._spotify)
        connected = status["state"] == "ok" or (status["state"] == "idle" and bool(self._store.get("spotify_token")))
        return {"ok": True, **status, "connected": connected}

    def spotify_disconnect(self) -> dict:
        try:
            self._store.delete("spotify_token")
            self._store.delete("spotify_display_name")
            with self._lock:
                self._spotify = {"state": "idle", "error": "", "name": ""}
            return {"ok": True}
        except Exception:
            log.exception("deconnexion Spotify impossible")
            return {"ok": False, "error": "Impossible de déconnecter Spotify."}

    # -- cle Anthropic

    def verify_anthropic(self, key) -> dict:
        try:
            return verify_anthropic_key(key)
        except Exception:
            log.exception("verification de la cle impossible")
            return {"ok": False, "error": "Vérification impossible pour le moment."}

    # -- fin

    def save(self, payload) -> dict:
        return self._apply(payload, done=False)

    def finish(self, payload) -> dict:
        result = self._apply(payload, done=True)
        if result["ok"]:
            self.close_window()
        return result

    def _apply(self, payload, done: bool) -> dict:
        try:
            voices, _ = self._voices()
            return apply_payload(payload, config_path=self._config_path, prefs=self._prefs, store=self._store,
                                 voice_keys=set(voices), done=done)
        except Exception:
            log.exception("enregistrement impossible")
            return {"ok": False, "error": "Enregistrement impossible."}

    def close_window(self) -> dict:
        try:
            if self._window is not None:
                self._window.destroy()
        except Exception:
            log.exception("fermeture de la fenetre impossible")
        return {"ok": True}


def _setup_logging() -> None:
    from drvocal.storage import logs_dir

    handler = RotatingFileHandler(logs_dir() / "setup.log", maxBytes=200_000, backupCount=1, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s : %(message)s"))
    logging.basicConfig(level=logging.INFO, handlers=[handler], force=True)
    for noisy in ("spotipy", "urllib3", "httpcore", "httpx", "anthropic"):
        logging.getLogger(noisy).setLevel(logging.WARNING)  # jamais d'en-tete d'autorisation ni de cle dans le journal


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    settings_mode = "--settings" in args
    _setup_logging()
    if _already_open():
        return 0
    import webview  # import tardif : lourd, et inutile pour les tests

    from drvocal.storage import config_dir, data_dir, default_store

    bridge = _Bridge(settings_mode, config_dir(), data_dir(), default_store())
    window = webview.create_window(
        TITLE_SETTINGS if settings_mode else TITLE_WIZARD,
        html=_page_with_hash(), js_api=bridge, width=940, height=680, min_size=(640, 520), resizable=True,
    )
    bridge._attach(window)
    try:
        webview.start()
    finally:
        bridge._shutdown()
    return 0


if __name__ == "__main__":
    sys.exit(main())
