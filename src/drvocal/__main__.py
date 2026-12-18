"""Point d'entree : `python -m drvocal`."""
from __future__ import annotations

import asyncio
import io
import logging
import os
import sys
import threading
from collections.abc import Callable
from logging.handlers import RotatingFileHandler
from pathlib import Path

from drvocal.app_launcher import START_MENU_DIRS, AppIndex, register_app_launcher
from drvocal.brain_tools import Known
from drvocal.config import ConfigError, Settings, load_settings
from drvocal.secrets_store import SecretStore
from drvocal.storage import (
    config_dir,
    data_dir,
    default_store,
    documents_dir,
    legacy_root,
    logs_dir,
    migrate_legacy,
    resolve_data_path,
)
from drvocal.voices import Voice

log = logging.getLogger("drvocal")
QUIET_LOGGERS = ("spotipy", "urllib3", "httpcore", "httpcore2", "httpx", "httpx2", "discord", "asyncio")


def setup_logging() -> Path:
    """Journal fichier tournant (1 Mo x 3). Les transcriptions ne sont ecrites qu'en DEBUG."""
    path = logs_dir() / "drvocal.log"
    handler = RotatingFileHandler(path, maxBytes=1_000_000, backupCount=3, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s : %(message)s"))
    level = getattr(logging, os.environ.get("DRVOCAL_LOG_LEVEL", "INFO").upper(), logging.INFO)
    logging.basicConfig(level=level, handlers=[handler], force=True)
    for noisy in QUIET_LOGGERS:  # en DEBUG, spotipy ecrit le jeton d'acces (en-tete Authorization)
        logging.getLogger(noisy).setLevel(max(level, logging.INFO))
    return path


def load_config(directory: Path | None = None, store: SecretStore | None = None) -> Settings:
    """config.toml dans config_dir() et secrets du SecretStore ; config absente : reglages par defaut."""
    path = (directory or config_dir()) / "config.toml"
    if not path.exists():
        log.warning("config.toml absent (%s), reglages par defaut", path)
    return load_settings(path, store if store is not None else default_store(), missing_ok=True)


def _rooted(path: Path) -> Path:
    return resolve_data_path(path, legacy_root())


def migrate_from_checkout(store: SecretStore) -> list[str]:
    """Premier lancement depuis un checkout : importe config, secrets et jeton Spotify vers les dossiers utilisateur."""
    root = legacy_root()
    return migrate_legacy(root, config_dir(), store) if root is not None else []


def _make_brain(settings: Settings, on_search, app_index: AppIndex | None = None):
    """Cerveau des questions libres (Claude ou Ollama) ; None si desactive, sans voix ou sans cle Claude."""
    if not (settings.talk and settings.brain_enabled):
        return None
    if settings.brain_provider == "claude":
        return _make_claude_brain(settings, on_search, app_index)
    from drvocal.brain import OllamaBrain
    from drvocal.websearch import OllamaWebSearch

    search = None
    if settings.web_search_enabled and settings.ollama_api_key:
        search = OllamaWebSearch(settings.ollama_api_key)
    elif settings.web_search_enabled:
        log.info("recherche web desactivee : aucune cle Ollama (tools/set_ollama_key.py)")
    log.info("questions libres : %s sur %s, recherche web %s", settings.brain_model, settings.brain_url,
             "active" if search else "inactive")
    return OllamaBrain(settings.brain_url, settings.brain_model, search, timeout=settings.brain_timeout_s,
                       on_search=on_search)


def _known_factory(settings: Settings, app_index: AppIndex | None) -> Callable[[], Known]:
    def audio_apps() -> list[str]:
        if sys.platform != "win32":
            return []
        try:
            from drvocal.system_audio import list_sessions

            return [s.process for s in list_sessions()]
        except Exception:  # pycaw absent ou erreur COM : pas de liste, jamais fatal
            log.exception("sessions audio illisibles")
            return []

    def known() -> Known:
        return Known(projects=list(settings.projects), channels=list(settings.discord_channels),
                     members=list(settings.discord_members),
                     apps=app_index.names() if app_index is not None else [], audio_apps=audio_apps())

    return known


def _make_claude_brain(settings: Settings, on_search, app_index: AppIndex | None = None):
    if not settings.anthropic_api_key:
        log.info("questions libres indisponibles : aucune cle Anthropic (tools/set_anthropic_key.py)")
        return None
    from anthropic import AsyncAnthropic

    from drvocal.brain_claude import ClaudeBrain

    client = AsyncAnthropic(api_key=settings.anthropic_api_key, timeout=settings.brain_timeout_s, max_retries=1)
    log.info("questions libres : %s (Anthropic), recherche web %s", settings.claude_model,
             "active" if settings.web_search_enabled else "inactive")
    return ClaudeBrain(client, settings.claude_model, settings.web_search_enabled, on_search=on_search,
                       known=_known_factory(settings, app_index))


async def _warm_up(settings: Settings) -> None:
    """Charge le modele dans Ollama au demarrage, pour que la premiere question n'attende pas ; jamais fatal."""
    import json
    import urllib.request

    from drvocal.brain import OLLAMA_OPTIONS

    def blocking() -> None:
        body = json.dumps({"model": settings.brain_model, "messages": [], "keep_alive": "30m",
                           "options": OLLAMA_OPTIONS}).encode()
        req = urllib.request.Request(f"{settings.brain_url.rstrip('/')}/api/chat", data=body, method="POST",
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=120) as resp:
            resp.read()

    try:
        await asyncio.to_thread(blocking)
        log.info("modele %s charge", settings.brain_model)
    except Exception as exc:
        log.warning("Ollama injoignable ou modele %s absent (%s) : questions libres indisponibles",
                    settings.brain_model, exc)


def voice_controls(settings: Settings):
    """Preferences gardees, voix Piper installees (dossier de tts_voice) et voix en ligne si tts_online."""
    from drvocal.prefs import Prefs
    from drvocal.voices import list_voices

    return Prefs(config_dir() / "prefs.json"), list_voices(_rooted(settings.tts_voice).parent, settings.tts_online)


def assistant_menu(slot: list, voices: dict[str, Voice], call) -> list:
    """Entrees de l'icone : voix et mode silencieux, appliquees dans la boucle asyncio (`call`)."""
    from drvocal.tray import Check, Submenu
    from drvocal.voices import spoken_name

    def choose(key: str):
        def run() -> None:
            if slot:
                call(lambda: slot[0].set_voice(key))
        return run

    def toggle_silent() -> None:
        if slot:
            call(lambda: slot[0].set_silent(not slot[0].silent))

    entries: list = []
    if voices:
        entries.append(Submenu("Voix", [Check(spoken_name(path), choose(key),
                                              lambda key=key: bool(slot) and slot[0].current_voice() == key)
                                        for key, path in sorted(voices.items())]))
    entries.append(Check("Mode silencieux", toggle_silent, lambda: bool(slot) and slot[0].silent))
    return entries


async def amain(settings: Settings, screen, prefs=None, voices: dict[str, Voice] | None = None,
                slot: list | None = None) -> None:
    from drvocal.actions import Catalogue
    from drvocal.app import (
        Assistant,
        Ears,
        Timings,
        register_claude,
        register_notes,
    )
    from drvocal.audio.mic import MicStream
    from drvocal.audio.push_to_talk import KeyTrigger
    from drvocal.audio.sounds import SoundPlayer
    from drvocal.audio.stt import Transcriber
    from drvocal.audio.tts import Speaker, edge_synth
    from drvocal.audio.vad import SileroVAD
    from drvocal.events import SessionEvent
    from drvocal.intent import parse
    from drvocal.journal import register_journal

    loop = asyncio.get_running_loop()
    timings = Timings()
    player = SoundPlayer({k: _rooted(v) for k, v in settings.sounds.items()})
    from drvocal.voices import resolve_voice

    voices = voices or {}
    piper_voice = _rooted(settings.tts_voice)
    default_voice = voices.get(settings.tts_online_voice, piper_voice) if settings.tts_online else piper_voice
    speaker = Speaker(resolve_voice(prefs.voice if prefs is not None else None, voices, default_voice),
                      volume=settings.tts_volume, fallback=piper_voice,
                      online=edge_synth(data_dir() / "cache" / "voix"),
                      russian_fallback=_rooted(settings.tts_russian_voice))
    vad = SileroVAD()

    def fresh_vad():
        vad.reset()  # un seul ecouteur a la fois (verrou de Ears) : on reutilise le modele charge
        return vad

    from drvocal.vocabulary import make_hotwords

    spotify_library: list = []  # rempli par _register_optional, apres la creation du Transcriber

    def spotify_names() -> list[str]:
        return spotify_library[0].vocabulary() if spotify_library else []  # ne bloque jamais sur le reseau

    hotwords = make_hotwords(settings, spotify_names) if settings.stt_hotwords else None
    transcriber = Transcriber(settings.stt_model, settings.stt_device, hotwords=hotwords)
    captures = None
    if log.isEnabledFor(logging.DEBUG):  # diagnostic : ce que le micro a capte apres chaque reveil
        captures = data_dir() / "captures"
    ears = Ears(MicStream().frames(), transcriber.transcribe, fresh_vad, captures)

    command_log = event_log = on_rejected = None
    if settings.command_log:
        from drvocal.command_log import CommandLog

        journal = CommandLog(data_dir() / "commands")
        command_log = journal.record
        event_log = journal.record_event
        on_rejected = lambda score: journal.record_event("wake_rejected", score=round(float(score), 2))  # noqa: E731

    mode = settings.wake_mode
    models = sorted(_rooted(settings.wake_models_dir).glob("*.onnx")) if mode == "voice" else []
    if mode == "voice" and not models:
        log.error("aucun modele de reveil dans %s, repli sur la touche", _rooted(settings.wake_models_dir))
        mode = "key"
    if mode == "voice":
        from drvocal.audio.vad import speech_confirmer
        from drvocal.audio.wake import WakeDetector

        # Detecteur de parole a part (celui d'Ears sert pendant l'ecoute) ; ne tourne qu'au reveil.
        detector = WakeDetector(models, settings.wake_threshold, confirm=speech_confirmer(),
                                on_rejected=on_rejected)

        def capture_command():
            return ears.listen(timings.command_silence_ms, timings.command_no_speech_ms, timings.command_max_ms)
    else:
        trigger = detector = KeyTrigger(settings.push_to_talk_key)

        def capture_command():
            return ears.record_while(trigger.held, timings.key_max_ms)
    log.info("mode de reveil : %s", mode)
    wake_vocabulary = ", ".join(settings.wake_phrases)
    verify_wake = ((lambda audio: transcriber.transcribe(audio, vocabulary=wake_vocabulary, language="fr"))
                   if mode == "voice" and settings.wake_verify else None)

    def push(event: SessionEvent) -> None:
        screen.push(event)
        screen.show()  # n'active jamais la fenetre

    catalogue = Catalogue()
    register_notes(catalogue, ears, settings.notes_dir, player, timings)
    register_journal(catalogue)
    app_index = AppIndex(START_MENU_DIRS)  # vide hors Windows : les dossiers n'existent pas
    try:
        app_index.refresh()  # une fois au demarrage ; ensuite le rafraichissement se fait en arriere-plan
    except OSError:
        log.exception("index des applications impossible a construire, il reste vide")
    if sys.platform == "win32":
        from drvocal.system_audio import register_system_audio

        register_system_audio(catalogue)
        register_app_launcher(catalogue, app_index)
    store = default_store()

    voice = _make_claude_voice(settings, player, push)
    register_claude(catalogue, voice)

    background: set[asyncio.Task] = set()
    library = _register_optional(catalogue, settings, ears, speaker, background, store)
    if library is not None:
        spotify_library.append(library)

    async def preload_stt() -> None:
        try:
            await asyncio.to_thread(transcriber.preload)  # sinon la premiere commande attend ~20 s
        except Exception:
            log.exception("prechargement de la transcription impossible")

    preload = loop.create_task(preload_stt())
    background.add(preload)
    preload.add_done_callback(background.discard)

    def on_search(query: str) -> None:
        log.info("recherche web : %s", query)  # ce qui sort sur le reseau reste visible
        if event_log is not None:
            try:
                event_log("web_search", query=query)
            except Exception:
                log.exception("journal des evenements en erreur")

    brain = _make_brain(settings, on_search, app_index)
    if brain is not None and settings.brain_provider == "ollama":  # rien a charger pour Claude
        warm = loop.create_task(_warm_up(settings))
        background.add(warm)
        warm.add_done_callback(background.discard)
    follow_up_ms = int(settings.follow_up_s * 1000)

    def capture_follow_up():
        return ears.listen(timings.command_silence_ms, follow_up_ms, timings.command_max_ms)

    assistant = Assistant(ears, detector, capture_command, lambda text: parse(text, settings, app_index.names()),
                          catalogue, player, speaker, notify=lambda text: push(SessionEvent("text", text)),
                          command_log=command_log, event_log=event_log,
                          wake_phrases=settings.wake_phrases if mode == "voice" else (),
                          verify_wake=verify_wake, talk=settings.talk, brain=brain, prefs=prefs, voices=voices,
                          capture_follow_up=capture_follow_up if mode == "voice" and follow_up_ms > 0 else None,
                          set_language=lambda lang: setattr(transcriber, "language", lang))
    if slot is not None:
        slot.append(assistant)
    try:
        await assistant.run()
    finally:
        if voice is not None:
            await voice.close()
        for task in background:
            task.cancel()


def _make_claude_voice(settings: Settings, player, push):
    """Controleur Claude Code, ou None (Claude Code absent ou aucun projet valide)."""
    from drvocal.claude_cli import ClaudeCli, find_claude
    from drvocal.claude_registry import Registry
    from drvocal.claude_voice import ClaudeVoice
    from drvocal.events import SessionEvent
    from drvocal.projects import validate_project_root

    exe = find_claude(settings.claude_command)
    if exe is None:
        log.info("Claude Code introuvable : commandes Claude désactivées")
        return None
    projects: dict[str, Path] = {}
    for name, path in settings.projects.items():
        reason = validate_project_root(path)
        if reason:
            log.warning("projet Claude %r ignoré : %s", name, reason)
        else:
            projects[name] = path
    if not projects:
        log.info("aucun projet Claude valide : commandes Claude désactivées")
        return None
    voice = ClaudeVoice(
        ClaudeCli(exe), Registry(data_dir() / "claude_sessions.json"), projects,
        notify=lambda text: push(SessionEvent("text", text)),
        error=lambda text: push(SessionEvent("error", text)),
        play=player.play)
    voice.start()
    return voice


def _register_optional(catalogue, settings: Settings, ears, speaker, background: set, store: SecretStore):
    """Spotify, Discord, raccourcis : un echec au demarrage est journalise et ignore.

    Renvoie la bibliotheque Spotify (ou None) pour le vocabulaire de transcription.
    """
    library = None
    if settings.spotify_client_id and not store.get("spotify_token"):
        log.info("Spotify non connecte (Reglages > Spotify)")  # sans jeton, spotipy ouvrirait le navigateur a chaque lancement
    elif settings.spotify_client_id:
        try:
            from drvocal.actions_spotify import SecretStoreCacheHandler, build_client, register_spotify
            from drvocal.spotify_aliases import Aliases

            client = build_client(settings.spotify_client_id, SecretStoreCacheHandler(store))
            library = register_spotify(catalogue, client, aliases=Aliases(data_dir() / "spotify_aliases.json"))
        except Exception:
            log.exception("Spotify indisponible")
    if settings.discord_bot_token and settings.discord_owner_id:
        try:
            from drvocal.actions_discord import make_client, register_discord, run_bot

            client = make_client()
            register_discord(catalogue, client, settings, speak=speaker.say, wait_cancel=ears.wait_for_cancel,
                             owner_id=settings.discord_owner_id,
                             register_self_voice=not settings.simulated_hotkeys_enabled)

            async def bot() -> None:
                try:
                    await run_bot(settings.discord_bot_token, client)
                except Exception as exc:
                    log.error("bot Discord arrete (%s)", type(exc).__name__)  # jamais le jeton

            task = asyncio.get_running_loop().create_task(bot())
            background.add(task)
            task.add_done_callback(background.discard)
        except Exception:
            log.exception("Discord indisponible")
    if settings.simulated_hotkeys_enabled:
        try:
            from drvocal.actions_hotkeys import register_hotkeys, send_keys

            register_hotkeys(catalogue, send_keys, settings)
        except Exception:
            log.exception("raccourcis clavier indisponibles")
    return library


SECRET_NAMES = ("spotify_client_id", "spotify_token", "discord_bot_token")


def check(store: SecretStore | None = None) -> int:
    """`--check` : affiche emplacements et presence des secrets (jamais leurs valeurs), ne demarre rien."""
    store = store if store is not None else default_store()
    try:
        settings = load_config(store=store)
    except ConfigError as exc:
        print(f"Configuration invalide : {exc}")
        return 1

    def yes(flag: bool) -> str:
        return "oui" if flag else "non"

    cfg = config_dir() / "config.toml"
    print(f"Configuration : {cfg} ({'trouvée' if cfg.exists() else 'absente, réglages par défaut'})")
    print(f"Données : {data_dir()}")
    print(f"Journaux : {logs_dir()}")
    print(f"Notes : {settings.notes_dir}")
    print(f"Documents : {documents_dir()}")
    print("Secrets :")
    for name in SECRET_NAMES:
        print(f"  {name} : {yes(store.get(name) is not None)}")
    wake = _rooted(settings.wake_models_dir)
    print(f"Modèles de réveil ({wake}) : {yes(wake.is_dir() and any(wake.glob('*.onnx')))}")
    print(f"Voix Piper ({_rooted(settings.tts_voice)}) : {yes(_rooted(settings.tts_voice).exists())}")
    root = legacy_root()
    if root is not None:
        old = [n for n in ("config.toml", "secrets.toml", ".spotify-cache") if (root / n).exists()]
        if old:
            print(f"Anciens fichiers du dépôt à migrer au prochain lancement : {', '.join(old)}")
    return 0


def first_run_setup(prefs_path: Path, launcher: Callable[[], None] | None = None) -> bool:
    """Premier lancement : ouvre l'assistant et attend sa fermeture. True si on l'a lance.

    Fenetre fermee sans terminer : Dr Vocal demarre quand meme (reglages par defaut) et l'assistant revient
    au lancement suivant, car `setup_done` reste faux. Un echec d'ouverture est journalise, jamais fatal.
    """
    from drvocal.prefs import Prefs

    if Prefs(prefs_path).setup_done:
        return False
    if launcher is None:
        from drvocal.setup import run_setup_and_wait

        launcher = run_setup_and_wait
    try:
        launcher()
    except Exception:
        log.exception("assistant de configuration impossible a ouvrir")
    return True


def main(argv: list[str] | None = None, setup_launcher: Callable[[], None] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if "--check" in args:  # ne migre rien et ne touche ni micro ni fenetre
        for stream in (sys.stdout, sys.stderr):
            if isinstance(stream, io.TextIOWrapper):
                stream.reconfigure(encoding="utf-8", errors="replace")
        return check()
    log_path = setup_logging()
    from drvocal.single_instance import acquire_single_instance

    instance = acquire_single_instance()  # garde le mutex vivant jusqu'a la fin du process
    if instance is None:
        log.info("deja lance")
        return 0
    store = default_store()
    try:
        migrate_from_checkout(store)
        first_run_setup(config_dir() / "prefs.json", setup_launcher)  # avant la config : l'assistant l'ecrit
        settings = load_config(store=store)
    except ConfigError as exc:
        log.error("configuration invalide : %s", exc)
        return 1
    log.info("demarrage (journal : %s)", log_path)

    from drvocal.screen import SecondScreen

    screen = SecondScreen(settings.second_screen_index)
    loop = asyncio.new_event_loop()
    main_task: list[asyncio.Task] = []
    prefs, voices = voice_controls(settings)
    slot: list = []  # l'assistant, une fois cree dans la boucle : l'icone le pilote

    def worker() -> None:
        asyncio.set_event_loop(loop)
        task = loop.create_task(amain(settings, screen, prefs, voices, slot))
        main_task.append(task)
        try:
            loop.run_until_complete(task)
        except asyncio.CancelledError:
            pass
        except Exception:
            log.exception("arret inattendu")
        finally:
            loop.close()
            try:
                screen.close()  # debloque screen.run() si la boucle s'arrete seule
            except Exception:
                log.exception("fermeture de l'ecran impossible")

    thread = threading.Thread(target=worker, name="drvocal-loop", daemon=True)
    thread.start()

    def quit_app() -> None:
        if main_task and not loop.is_closed():
            loop.call_soon_threadsafe(main_task[0].cancel)
        try:
            screen.close()  # debloque screen.run()
        except Exception:
            log.exception("fermeture de l'ecran impossible")

    from drvocal.tray import Tray

    def in_loop(action) -> None:
        if not loop.is_closed():
            loop.call_soon_threadsafe(action)

    tray = Tray(quit_app, extra=assistant_menu(slot, voices, in_loop))
    tray.start()  # un echec est journalise, jamais fatal
    try:
        screen.run()  # bloquant, thread principal
    except KeyboardInterrupt:
        pass
    finally:
        tray.stop()
        if main_task and not loop.is_closed():
            loop.call_soon_threadsafe(main_task[0].cancel)
        thread.join(timeout=5)
        log.info("arret")
    return 0


if __name__ == "__main__":
    sys.exit(main())
