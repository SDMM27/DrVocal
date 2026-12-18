"""Assemblage : ecoute du micro, reveil, capture, actions et sons."""
from __future__ import annotations

import asyncio
import logging
import re
import time
import unicodedata
import wave
from collections.abc import AsyncIterator, Awaitable, Callable, Coroutine, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import numpy as np

from drvocal.actions import Catalogue, Outcome
from drvocal.actions_notes import save_note
from drvocal.audio.mic import FRAME_MS, SAMPLE_RATE
from drvocal.audio.vad import capture_utterance
from drvocal.audio.wake import WakeEngine
from drvocal.brain import BrainReply, BrainUnavailable, Conversation
from drvocal.claude_voice import ClaudeVoice
from drvocal.intent import Intent, looks_like_command
from drvocal.voices import Voice, spoken_name

log = logging.getLogger(__name__)

_TRAILING_FRAMES = 2  # trames gardees apres le relachement de la touche
_KEPT_CAPTURES = 20  # diagnostic : nombre de WAV gardes dans captures_dir
_WAKE_TAIL_S = 0.16  # la fin de « vocal » arrive apres le declenchement (mesure du 2026-12-04)


WAIT_CUE_S = 2.0
WAIT_CUE = "Je cherche."
NOT_UNDERSTOOD = "Je n'ai pas compris la commande."
UNAVAILABLE = "Je ne peux pas répondre pour l'instant."
FOLLOW_UP_MIN_WORDS = 2


@dataclass(frozen=True)
class Timings:
    command_silence_ms: int = 700
    command_no_speech_ms: int = 3000
    command_max_ms: int = 15000
    note_silence_ms: int = 2500
    note_no_speech_ms: int = 6000
    note_max_ms: int = 120000
    key_max_ms: int = 15000


def _fold(text: str) -> str:
    decomposed = unicodedata.normalize("NFD", text.lower())
    return "".join(c for c in decomposed if not unicodedata.combining(c))


def _sound(word: str) -> str:
    """Cle phonetique grossiere d'un mot replie : « Bolèque », « Boleck », « Bollec », « Borek » donnent « bolek ».

    Whisper confond r et l sur le mot de reveil (« Borek » pour « bolek », mesure du 2026-12-16).
    """
    word = word.replace("r", "l")
    word = re.sub(r"que$", "k", word)
    word = re.sub(r"(ck|c|q)$", "k", word)
    return re.sub(r"(.)\1", r"\1", word)


def after_wake_phrase(text: str, phrases: Sequence[str]) -> str | None:
    """Ce qui suit la derniere phrase de reveil dans `text`, ou None s'il n'y en a pas.

    Tolerant aux variantes de Whisper (« Salut Docteur Vocal », « Bolèque ») : les mots sont compares
    par leur cle phonetique. Une phrase d'un seul mot est ce mot ; sinon une occurrence est le premier
    mot de la phrase suivi, au plus `len(mots)` mots plus loin, d'un mot commencant par son dernier mot.
    Le reste est pris dans le texte d'origine, sans ponctuation ni espaces en tete.
    """
    words = [(_sound(_fold(m.group())), m.end()) for m in re.finditer(r"\w+", text)]
    end: int | None = None
    for phrase in phrases:
        parts = [_sound(w) for w in _fold(phrase).split()]
        if not parts:
            continue
        for i, (word, word_end) in enumerate(words):
            if word != parts[0] and not (len(parts) == 1 and len(word) <= len(parts[0]) + 1
                                         and word.startswith(parts[0])):
                continue
            if len(parts) == 1:  # « boleki » : Whisper ajoute parfois une syllabe
                if end is None or word_end > end:
                    end = word_end
                continue
            for j in range(i + 1, min(i + len(parts) + 1, len(words))):
                if words[j][0].startswith(parts[-1]):
                    if end is None or words[j][1] > end:
                        end = words[j][1]
                    break
    if end is None:
        return None
    return re.sub(r"^[^\w]+", "", text[end:])


def wake_phrase_heard(text: str, phrases: Sequence[str]) -> bool:
    """Vrai si `text` contient une phrase de reveil, ou ses mots sans le premier (« doc vocal », « bolek »).

    Whisper rate souvent le premier mot sur la fenetre du reveil (« c'est le doc vocal », « Dit Borek ») ;
    la fin de la phrase reste rare en conversation (mesures du 2026-12-04 et du 2026-12-16, docs/mesures.md).
    Le detecteur, entraine sur la phrase entiere, exige deja le premier mot.
    """
    tails = [" ".join(p.split()[1:]) for p in phrases if len(p.split()) > 1]
    return after_wake_phrase(text, [*phrases, *tails]) is not None


class Ears:
    """Seul proprietaire du flux micro : les trames vont a l'ecouteur actif, sinon au detecteur de reveil.

    Rien n'est capture ni transcrit hors d'un ecouteur actif.
    """

    def __init__(
        self,
        frames: AsyncIterator[np.ndarray],
        transcribe: Callable[[np.ndarray], str],
        is_speech_factory: Callable[[], Callable[[np.ndarray], bool]],
        captures_dir: Path | None = None,
    ) -> None:
        """`captures_dir` (diagnostic, DEBUG seulement) : chaque ecoute y est gardee en WAV."""
        self._captures_dir = captures_dir
        self._frames = frames
        self._transcribe = transcribe
        self._is_speech_factory = is_speech_factory
        self._queue: asyncio.Queue[np.ndarray | None] | None = None
        self._lock = asyncio.Lock()
        self._closed = False
        self.last_audio: np.ndarray | None = None  # audio de la derniere ecoute (journal des commandes)
        self.last_stt_ms: int | None = None

    async def pump(self, on_frame: Callable[[np.ndarray, bool], None]) -> None:
        """`on_frame(trame, ecoute_en_cours)` voit chaque trame, meme celles qui vont a l'ecouteur."""
        try:
            async for frame in self._frames:
                queue = self._queue
                if queue is not None:
                    queue.put_nowait(frame)
                on_frame(frame, queue is not None)
        finally:
            self._closed = True
            if self._queue is not None:
                self._queue.put_nowait(None)  # flux termine : libere l'ecouteur

    def _open(self) -> asyncio.Queue[np.ndarray | None]:
        self._queue = asyncio.Queue()
        if self._closed:
            self._queue.put_nowait(None)
        return self._queue

    @staticmethod
    async def _drain(queue: asyncio.Queue[np.ndarray | None]) -> AsyncIterator[np.ndarray]:
        while True:
            frame = await queue.get()
            if frame is None:
                return
            yield frame

    async def _text(self, audio: np.ndarray) -> str | None:
        start = time.perf_counter()
        text = await asyncio.to_thread(self._transcribe, audio)
        self.last_stt_ms = round((time.perf_counter() - start) * 1000)
        log.debug("transcription : %s", text)
        return text.strip() or None

    async def listen(self, silence_ms: int, no_speech_timeout_ms: int, max_ms: int) -> str | None:
        async with self._lock:
            self.last_audio, self.last_stt_ms = None, None
            queue = self._open()
            heard: list[np.ndarray] = []

            async def tee() -> AsyncIterator[np.ndarray]:
                async for frame in self._drain(queue):
                    heard.append(frame)
                    yield frame

            try:
                audio = await capture_utterance(
                    tee(), silence_ms, no_speech_timeout_ms, max_ms, is_speech=self._is_speech_factory())
            finally:
                self._queue = None
            self._keep_capture(heard)
            if audio is None:
                peak = max((int(np.abs(f).max()) for f in heard), default=0)
                log.info("aucune parole apres l'ecoute (%d ms, crete %d/32767)", len(heard) * FRAME_MS, peak)
                return None
            self.last_audio = audio
            return await self._text(audio)

    def _keep_capture(self, frames: list[np.ndarray]) -> None:
        if self._captures_dir is None or not frames:
            return
        try:
            self._captures_dir.mkdir(parents=True, exist_ok=True)
            path = self._captures_dir / f"{datetime.now():%Y-%m-%d_%H-%M-%S-%f}.wav"
            with wave.open(str(path), "wb") as w:
                w.setnchannels(1)
                w.setsampwidth(2)
                w.setframerate(SAMPLE_RATE)
                w.writeframes(np.concatenate(frames).astype(np.int16).tobytes())
            for old in sorted(self._captures_dir.glob("*.wav"))[:-_KEPT_CAPTURES]:
                old.unlink()
        except OSError:
            log.exception("capture de diagnostic impossible")

    async def record_while(self, held: Callable[[], bool], max_ms: int, min_ms: int = 300) -> str | None:
        """Enregistre tant que `held()` est vrai (verifie a chaque trame), plus 2 trames de traine."""
        async with self._lock:
            self.last_audio, self.last_stt_ms = None, None
            queue = self._open()
            frames: list[np.ndarray] = []
            held_ms = 0
            tail = 0
            try:
                async for frame in self._drain(queue):
                    frames.append(frame)
                    if held():
                        held_ms += FRAME_MS
                        tail = 0
                    else:
                        tail += 1
                        if tail >= _TRAILING_FRAMES:
                            break
                    if len(frames) * FRAME_MS >= max_ms:
                        break
            finally:
                self._queue = None
            if held_ms < min_ms:
                return None
            self.last_audio = np.concatenate(frames)
            return await self._text(self.last_audio)

    async def wait_for_cancel(self, seconds: float) -> bool:
        text = await self.listen(silence_ms=700, no_speech_timeout_ms=int(seconds * 1000), max_ms=5000)
        return text is not None and "annule" in _fold(text)


class Assistant:
    """Boucle principale : reveil, son, capture, parse, action en tache de fond, son de resultat.

    Redire le mot de reveil (ou rappuyer sur la touche) pendant l'ecoute ou la transcription
    d'une commande l'abandonne et en ecoute une nouvelle. Avec `wake_phrases` (mode vocal), le mot de
    reveil dit en pleine phrase n'interrompt plus l'enregistrement : apres transcription, on garde ce
    qui suit la derniere phrase de reveil retrouvee (rien apres : on reecoute), et a defaut toute la
    phrase (le nom peut faire partie de la commande). Pendant la transcription, il relance toujours.
    """

    def __init__(
        self,
        ears: Ears,
        detector: WakeEngine,
        capture_command: Callable[[], Awaitable[str | None]],
        parse: Callable[[str], Intent | None],
        catalogue: Catalogue,
        player: Any,
        speaker: Any,
        notify: Callable[[str], None] | None = None,
        command_log: Callable[..., None] | None = None,
        event_log: Callable[..., None] | None = None,
        wake_phrases: Sequence[str] = (),
        verify_wake: Callable[[np.ndarray], str] | None = None,
        talk: bool = False,
        brain: Any = None,
        prefs: Any = None,
        voices: dict[str, Voice] | None = None,
        capture_follow_up: Callable[[], Awaitable[str | None]] | None = None,
        conversation: Conversation | None = None,
        wait_cue_s: float = WAIT_CUE_S,
        set_language: Callable[[str], None] | None = None,
    ) -> None:
        self._ears = ears
        self._detector = detector
        self._capture = capture_command
        self._parse = parse
        self._catalogue = catalogue
        self._player = player
        self._speaker = speaker
        self._talk = talk  # faux : comportement d'origine, aucune phrase parlee
        self._brain = brain  # questions libres ; None : son d'echec comme avant
        self._brain_acts = getattr(brain, "acts", False)  # un cerveau qui agit recoit aussi les phrases de commande
        self._prefs = prefs
        self._silent = bool(prefs.silent) if prefs is not None else False
        self._voices = dict(voices or {})
        self._capture_follow_up = capture_follow_up  # fenetre de suite sans mot de reveil (mode voix)
        self._conversation = conversation or Conversation()
        self._wait_cue_s = wait_cue_s
        self._set_language = set_language  # langue d'ecoute du transcripteur ; None : inchangee
        self._russian = False  # mode russe, jamais conserve dans les preferences
        self._notify = notify
        self._command_log = command_log
        self._event_log = event_log
        self._wake_phrases = tuple(wake_phrases)
        self._verify_wake = verify_wake  # transcrit la fenetre du reveil : la phrase doit y etre
        self._waking = False
        self._rewoke = False  # reveil entendu pendant l'enregistrement, a verifier apres transcription
        self._restart = asyncio.Event()
        self._tasks: set[asyncio.Task] = set()

    @property
    def russian(self) -> bool:
        return self._russian

    def _apply_russian(self, on: bool) -> None:
        """Bascule ecoute, cerveau et voix ensemble."""
        self._russian = on
        if self._set_language is not None:
            self._set_language("fr,ru" if on else "fr")  # mode russe : chaque phrase en russe ou en francais
        if self._brain is not None:
            self._brain.russian = on
        set_russian = getattr(self._speaker, "set_russian", None)
        if set_russian is not None:
            set_russian(on)

    async def run(self) -> None:
        await self._ears.pump(self._on_frame)

    def _spawn(self, coro: Coroutine[Any, Any, None]) -> None:
        task = asyncio.get_running_loop().create_task(coro)
        self._tasks.add(task)  # reference forte jusqu'a la fin
        task.add_done_callback(self._tasks.discard)

    def _on_frame(self, frame: np.ndarray, listening: bool = False) -> None:
        if listening and not self._waking:
            return  # une action ecoute (note, question de Claude) : le mot de reveil n'y fait rien
        try:
            woke = self._detector.process(frame)
        except Exception:
            log.exception("detecteur de reveil en erreur")
            return
        if not woke:
            return
        if getattr(self._speaker, "speaking", False):
            # Dr Vocal parle : le mot de reveil peut venir de sa propre voix, on l'ignore ; la touche coupe la voix.
            if not self._wake_phrases:
                self._speaker.stop()
            return
        if self._waking:
            if listening and self._wake_phrases:
                if not self._rewoke:
                    log.info("reveil en pleine phrase : verification apres transcription")
                self._rewoke = True
            else:
                self._restart.set()
        else:
            self._waking = True
            self._spawn(self._on_wake())

    async def _capture_or_restart(self) -> tuple[str | None, bool]:
        """(texte, False) ; ou (None, True) si le mot de reveil revient avant la fin."""
        self._restart.clear()
        self._rewoke = False
        capture = asyncio.ensure_future(self._capture())
        restart = asyncio.ensure_future(self._restart.wait())
        try:
            done, _ = await asyncio.wait({capture, restart}, return_when=asyncio.FIRST_COMPLETED)
        except BaseException:
            capture.cancel()
            raise
        finally:
            restart.cancel()
        if capture in done:
            return capture.result(), False
        capture.cancel()  # une transcription deja lancee finit dans son thread, ignoree
        await asyncio.wait({capture})  # libere l'ecoute avant d'en ouvrir une autre
        if not capture.cancelled() and capture.exception() is not None:
            log.debug("commande abandonnee en erreur : %r", capture.exception())
        return None, True

    async def _wake_confirmed(self) -> bool:
        """Vrai sans verification ; sinon la phrase de reveil doit s'entendre dans la fenetre du reveil."""
        window_of = getattr(self._detector, "window", None)
        if self._verify_wake is None or not self._wake_phrases or window_of is None:
            return True
        await asyncio.sleep(_WAKE_TAIL_S)
        window = window_of()
        if window is None:
            return True
        try:
            text = await asyncio.to_thread(self._verify_wake, window)
        except Exception:
            log.exception("verification du reveil en erreur, reveil accepte")
            return True
        if wake_phrase_heard(text, self._wake_phrases):
            return True
        log.info("reveil ecarte : phrase non entendue")
        log.debug("fenetre du reveil transcrite : %r", text)  # conversation privee : pas en INFO
        await self._journal_event("wake_unverified", text=text)
        return False

    async def _on_wake(self) -> None:
        try:
            if not await self._wake_confirmed():
                return  # faux reveil : retour en veille, sans son
            self._player.play("wake")
            while True:
                text, restarted = await self._capture_or_restart()
                if not restarted and text is not None and self._rewoke:
                    rest = after_wake_phrase(text, self._wake_phrases)
                    if rest is None:
                        log.info("reveil en pleine phrase ignore")
                    elif rest:
                        text = rest
                    else:
                        restarted = True
                if not restarted:
                    break
                log.info("commande recommencee")
                self._player.play("wake")
            if text is None:
                await self._journal_event("no_speech")
                return  # faux reveil : retour en veille, sans son
            await self._handle(text)
        except Exception:
            log.exception("echec pendant le traitement d'un reveil")
        finally:
            self._waking = False

    @property
    def silent(self) -> bool:
        return self._silent

    def set_silent(self, value: bool) -> None:
        self._silent = bool(value)
        if self._prefs is not None:
            self._prefs.silent = self._silent

    def current_voice(self) -> str | None:
        current = getattr(self._speaker, "voice_path", None)
        return next((key for key, path in self._voices.items() if path == current), None)

    def set_voice(self, key: str) -> bool:
        path = self._voices.get(key)
        if path is None:
            return False
        self._speaker.set_voice(path)
        if self._prefs is not None:
            self._prefs.voice = key
        return True

    async def _speak(self, text: str | None) -> bool:
        """Vrai si la phrase a ete dite ; faux sans voix (mode d'origine, silencieux, phrase vide)."""
        if not text or not self._talk or self._silent:
            return False
        await self._speaker.say(text)
        return True

    async def _handle(self, text: str) -> None:
        """Regles d'abord ; sinon question libre, puis fenetre de suite tant que la conversation continue."""
        follow_up = False
        while True:
            # copie tout de suite : une action Discord reecoute plus tard et ecraserait ces attributs
            audio, stt_ms = self._ears.last_audio, self._ears.last_stt_ms
            intent = self._parse(text)
            if intent is not None:
                if intent.action.startswith(("voice.", "mode.")):
                    await self._run_setting(intent, text, audio, stt_ms)
                else:
                    self._spawn(self._run_action(intent, text, audio, stt_ms))
                return
            if not await self._answer(text, audio, stt_ms, follow_up) or self._capture_follow_up is None:
                return
            follow = await self._capture_follow_up()
            if follow is not None and self._wake_phrases:
                # "Docteur Vocal, mets Daft Punk" dans la fenetre : la phrase de reveil n'est pas la commande
                rest = after_wake_phrase(follow, self._wake_phrases)
                if rest == "":
                    self._player.play("wake")
                    rest = await self._capture()
                    if rest is None:
                        return  # reveil seul, rien ensuite : retour en veille, sans son
                follow = follow if rest is None else rest
            # un mot isole (bruit, "euh") ne relance pas le modele ; une commande courte ("pause") passe
            if follow is None or (len(follow.split()) < FOLLOW_UP_MIN_WORDS and self._parse(follow) is None):
                log.info("fin de la conversation")
                return
            text, follow_up = follow, True

    async def _answer(self, text: str, audio: np.ndarray | None, stt_ms: int | None, follow_up: bool = False) -> bool:
        """Repond a une phrase non reconnue ; vrai si une reponse a ete dite."""
        acts = self._brain_acts
        if not acts and follow_up and looks_like_command(text):
            log.info("fenetre de suite : commande non comprise, ignoree")  # bruit ou conversation : sans son
            return False
        if self._brain is None or (not acts and (not self._talk or self._silent or looks_like_command(text))):
            log.info("commande non comprise")
            await self._journal(text, None, None, audio, stt_ms, None)
            self._player.play("failure")
            if self._brain is not None and looks_like_command(text):
                await self._speak(NOT_UNDERSTOOD)
            return False
        via = "haiku" if acts else None
        start = time.perf_counter()
        history = self._conversation.history()
        ask = self._brain.ask(text, history, follow_up=follow_up) if acts else self._brain.ask(text, history)
        task = asyncio.ensure_future(ask)
        done, _ = await asyncio.wait({task}, timeout=self._wait_cue_s)
        if not done and not (acts and follow_up):
            await self._speak(WAIT_CUE)
        try:
            answer = await task
        except Exception as exc:
            if isinstance(exc, BrainUnavailable):
                log.warning("modele de langage indisponible : %s", exc)
            else:
                log.exception("question libre en erreur")
            await self._journal(text, None, False, audio, stt_ms, round((time.perf_counter() - start) * 1000), via=via)
            if not (acts and follow_up):  # fenetre de suite : le bruit reste silencieux
                self._player.play("failure")
                await self._speak(UNAVAILABLE)
            return False
        reply = answer if isinstance(answer, BrainReply) else BrainReply(text=answer)
        elapsed = round((time.perf_counter() - start) * 1000)
        if reply.intents:
            self._spawn(self._run_actions(reply, text, audio, stt_ms))  # comme les regles : ne bloque pas le reveil
            return False  # pas de fenetre de suite apres une action
        if not reply.text:
            log.info("phrase ignoree")
            await self._journal(text, None, None, audio, stt_ms, elapsed, via=via)
            return False
        if acts and (not self._talk or self._silent):
            await self._journal(text, None, True, audio, stt_ms, elapsed, reply.text, via=via)
            self._player.play("failure")  # comme une question libre en mode silencieux
            return False
        self._conversation.add(text, reply.text)
        await self._journal(text, None, True, audio, stt_ms, elapsed, reply.text, via=via)
        return await self._speak(reply.text)

    async def _run_actions(self, reply: BrainReply, text: str, audio: np.ndarray | None,
                           stt_ms: int | None) -> None:
        for intent in reply.intents:  # dans l'ordre
            if intent.action.startswith("mode."):
                await self._run_setting(intent, text, audio, stt_ms)  # jamais le catalogue
            else:
                await self._run_action(intent, text, audio, stt_ms, via="haiku")
        await self._speak(reply.text)

    async def _run_setting(self, intent: Intent, text: str, audio: np.ndarray | None, stt_ms: int | None) -> None:
        """Voix, mode silencieux et mode russe : regles propres a l'assistant, hors du catalogue d'actions."""
        ok, reply = True, None
        if intent.action == "mode.silent":
            self.set_silent(True)
        elif intent.action == "mode.speak":
            self.set_silent(False)
            reply = "Je reparle."
        elif intent.action == "mode.russian":
            if self._brain is None:
                ok, reply = False, "Le mode russe a besoin d'internet."  # sans cerveau, pas de conversation
            else:
                self._apply_russian(True)  # d'abord la bascule : la phrase est lue par la voix russe
                reply = "Давай поговорим по-русски."
        elif intent.action == "mode.french":
            if self._russian:
                self._apply_russian(False)  # d'abord le retour : la phrase est lue par la voix francaise
                reply = "On repasse en français."
            else:
                reply = "Je parle déjà français."
        else:
            keys = sorted(self._voices)
            if intent.action == "voice.next" and keys:
                current = getattr(self._speaker, "voice_path", None)
                index = next((i for i, k in enumerate(keys) if self._voices[k] == current), -1)
                key: str | None = keys[(index + 1) % len(keys)]
            else:
                key = intent.args.get("name")
            if key and self.set_voice(key):
                reply = f"Voici la voix de {spoken_name(self._voices[key])}."
            else:
                ok = False
                names = ", ".join(spoken_name(self._voices[k]) for k in keys)
                reply = f"Je ne connais pas cette voix. Voix disponibles : {names}." if names else "Aucune voix installée."
        await self._journal(text, intent, ok, audio, stt_ms, 0, reply)
        if not ok:
            self._player.play("failure")
            await self._speak(reply)
        elif not await self._speak(reply):
            self._player.play("success")

    async def _journal(self, text: str, intent: Intent | None, ok: bool | None, audio: np.ndarray | None,
                       stt_ms: int | None, action_ms: int | None, reply: str | None = None,
                       via: str | None = None) -> None:
        if self._command_log is None:
            return
        extra = {"reply": reply} if reply is not None else {}
        if via is not None:
            extra["via"] = via
        try:
            await asyncio.to_thread(self._command_log, text, intent, ok, audio, stt_ms, action_ms, **extra)
        except Exception:
            log.exception("journal des commandes en erreur")

    async def _journal_event(self, kind: str, **fields: object) -> None:
        if self._event_log is None:
            return
        try:
            await asyncio.to_thread(self._event_log, kind, **fields)
        except Exception:
            log.exception("journal des evenements en erreur")

    async def _run_action(self, intent: Intent, text: str = "", audio: np.ndarray | None = None,
                          stt_ms: int | None = None, via: str | None = None) -> None:
        start = time.perf_counter()
        try:
            outcome = await self._catalogue.run(intent)
        except Exception:
            log.exception("action %s en erreur", intent.action)
            outcome = Outcome(False)
        action_ms = round((time.perf_counter() - start) * 1000)
        await self._journal(text, intent, outcome.ok, audio, stt_ms, action_ms, outcome.speak, via=via)
        if not outcome.ok:
            self._player.play("failure")
            await self._speak(outcome.speak)
        elif not await self._speak(outcome.speak):
            self._player.play("success")  # la phrase parlee remplace le son de succes
        if outcome.speak:
            log.info("%s : %s", intent.action, outcome.speak)
            if self._notify is not None:
                try:
                    self._notify(outcome.speak)
                except Exception:
                    log.exception("notification impossible")


def register_notes(
    catalogue: Catalogue,
    ears: Ears,
    notes_dir: Path,
    player: Any,
    timings: Timings,
    now: Callable[[], datetime] = datetime.now,
) -> None:
    async def start(_: Intent) -> Outcome:
        player.play("wake")  # debut de dictee
        text = await ears.listen(timings.note_silence_ms, timings.note_no_speech_ms, timings.note_max_ms)
        if text is None:
            return Outcome(False)
        await asyncio.to_thread(save_note, text, notes_dir, now())
        return Outcome(True)

    catalogue.register("notes.start", start)


def register_claude(catalogue: Catalogue, voice: ClaudeVoice | None) -> None:
    """Facultatif : sans Claude Code (voice is None), aucune action Claude n'est enregistree."""
    if voice is None:
        return

    async def prompt(intent: Intent) -> Outcome:
        return Outcome(await voice.prompt(intent.args.get("project", ""), intent.args["prompt"]))

    async def proceed(intent: Intent) -> Outcome:
        return Outcome(await voice.proceed(intent.args["prompt"]))

    async def stop(_: Intent) -> Outcome:
        return Outcome(await voice.stop())

    async def import_all(_: Intent) -> Outcome:
        return Outcome(await voice.import_all())

    catalogue.register("claude.prompt", prompt)
    catalogue.register("claude.continue", proceed)
    catalogue.register("claude.stop", stop)
    catalogue.register("claude.import", import_all)
