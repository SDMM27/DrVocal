# Mode russe et traductions — plan d'implémentation

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** a Russian mode toggled by voice, where Whisper listens in Russian, Haiku answers in Russian and a native Russian voice reads, plus mixed reading so that the Cyrillic part of any answer is spoken by a Russian voice.

**Architecture:**
- One piece of language state lives in `Assistant`, which pushes it to three places: the `Transcriber` (`language`), `ClaudeBrain` (`russian`) and the `Speaker` (`set_russian`).
- Entry, exit and the Russian reflex commands are local rules in `intent.py`. Haiku can also switch the mode, through two new tools that map to `mode.*` intents.
- Mixed reading: `Speaker` splits each sentence into Cyrillic and non-Cyrillic runs and uses a different online voice for each.

**Tech Stack:** Python 3.12, faster-whisper, edge-tts, anthropic SDK, pytest, ruff, uv.

**Spec:** `docs/superpowers/specs/2026-12-17-russe-et-traductions-design.md`

## Global Constraints

- **Code:**
  - Comments and docstrings in French, without accents (the project's style).
  - Text spoken to the user and in prompts keeps accents.
  - English conventional commits.
- **Voices:**
  - Russian voice ids: `ru-RU-SvetlanaNeural` (female), `ru-RU-DmitryNeural` (male).
  - Male French voices: `Rémy` (`fr-FR-RemyMultilingualNeural`) and `Henri` (`fr-FR-HenriNeural`). Every other voice, Piper included, gets Svetlana.
- **Spoken confirmations, exact:**
  - entry: `Давай поговорим по-русски.`
  - exit: `On repasse en français.`
  - exit while already in French: `Je parle déjà français.`
  - entry refused with no brain: `Le mode russe a besoin d'internet.`
- **Language state:**
  - Not persisted in prefs: every start is in French.
  - Wake-phrase verification and the model warm-up always transcribe in `"fr"`.
  - In Russian mode no hotwords are sent to Whisper.
- **Rules:** they match folded text (`intent._fold`: NFD, combining marks removed, so `й`→`и` and `ё`→`е`). Write the Cyrillic patterns in folded form.
- **Haiku prompts:**
  - Russian prompt addition, exact: `Mode russe : l'utilisateur pratique le russe à un niveau avancé. Réponds uniquement en russe naturel, en une à trois phrases. Ne corrige pas ses fautes sauf s'il le demande. Si une phrase demande une action, utilise l'outil.`
  - Translation line added to both `SYSTEM_PROMPT` and `ACTION_PROMPT`, exact: `Pour une traduction en russe, écris le russe en cyrillique.`

## Review Focus

1. A French command outside Russian mode behaves exactly as before. All existing tests stay green, and the music rules are untouched.
2. "passe en russe" or "parlons russe" triggers `mode.russian`, never Spotify, a playlist or an app.
3. Speech with no Cyrillic goes through exactly the old path: one voice and the same cache behaviour.
4. The Russian voice failing offline falls back to Piper like the French online voice does, instead of crashing the speech thread.
5. A Haiku reply that calls `mode_french` while it also returns text: the mode switches first, then the text is spoken in French.

---

### Task 1: Transcription language

**Files:**
- Modify: `src/drvocal/audio/stt.py`
- Modify: `src/drvocal/__main__.py`, for the wake verification only
- Test: `tests/test_stt.py`

**Interfaces:**
- Produces:
  - `Transcriber.language: str`, an attribute set to `"fr"` in `__init__`, which callers change.
  - `Transcriber.transcribe(audio, vocabulary: str | None = None, language: str | None = None) -> str`. The effective language is `language or self.language`.
  - Hotwords are skipped when the effective language is not `"fr"` and `vocabulary` is None.

- [ ] **Step 1: write the failing tests** in `tests/test_stt.py`, following the fake model already used there:
  - `test_transcribe_uses_current_language`: set `language = "ru"`, and the fake model receives `language="ru"`.
  - `test_transcribe_language_argument_wins`: `language="ru"` is set, the call passes `language="fr"`, and the model receives `"fr"`.
  - `test_russian_skips_hotwords`: with a hotwords source and `language = "ru"`, `hotwords` is not in the model kwargs.
- [ ] **Step 2:** `uv run pytest tests/test_stt.py -q` → the new tests FAIL.
- [ ] **Step 3: implement.** The warm-up in `_load` keeps `language="fr"`. In `__main__.py`, `verify_wake` passes `language="fr"`.
- [ ] **Step 4:** `uv run pytest tests/test_stt.py tests/test_main.py -q` → PASS.
- [ ] **Step 5:** commit `feat: let the transcriber listen in another language`.

### Task 2: Mode and Russian reflex rules

**Files:**
- Modify: `src/drvocal/intent.py`
- Test: `tests/test_intent.py`

**Interfaces:**
- Produces:
  - `Intent("mode.russian", {})` and `Intent("mode.french", {})`.
  - Russian reflex rules that map to existing actions.

- [ ] **Step 1: write the failing tests.**
  - Each of these parses to `mode.russian`: « parlons russe », « parle-moi en russe », « mode russe », « passe en russe », « on parle russe », « Parlons russe. ».
  - Each of these parses to `mode.french`: « давай по-французски », « говори по-французски », « хватит по-русски », « выйди из русского режима », « французский режим », « on arrête le russe », « reparle français », « mode français ».
  - Reflexes (spec ruling, adjusted in the plan: there is no "stop speaking" action, see the ruling below):
    - « стоп » and « пауза » → `spotify.pause`;
    - « дальше », « следующий », « следующая » → `spotify.next`;
    - « назад » → `spotify.previous`;
    - « продолжи » → `spotify.resume`;
    - « отмена » → `spotify.undo`.
  - Guards: « mets du russe » is not `mode.russian`. « Привет, как дела? » parses to None.
- [ ] **Step 2:** run them → FAIL.
- [ ] **Step 3: implement.** Put the `mode.russian` and `mode.french` entries in the rules table before the spotify rules. Check that `_clean` keeps Cyrillic letters; if it does not, extend it so it does.
- [ ] **Step 4:** `uv run pytest tests/test_intent.py -q` → PASS (the whole file).
- [ ] **Step 5:** commit `feat: rules to enter and leave Russian mode and Russian reflex commands`.

Ruling: « тихо » is dropped from the reflexes. The only French equivalent is `mode.silent`, which would mute a practice conversation. « стоп » maps to pause, like the French music « stop ».

### Task 3: Russian voice choice and splitting by alphabet

**Files:**
- Modify: `src/drvocal/voices.py`
- Modify: `src/drvocal/audio/tts.py`
- Test: `tests/test_voices.py`, `tests/test_tts.py`

**Interfaces:**
- Produces:
  - `voices.RUSSIAN_VOICES = {"female": "ru-RU-SvetlanaNeural", "male": "ru-RU-DmitryNeural"}`.
  - `voices.russian_voice_for(voice: Voice) -> str`: Dmitry for the Rémy and Henri ids, Svetlana otherwise.
  - `tts.split_scripts(text: str) -> list[tuple[bool, str]]`: runs in order, `True` for Cyrillic. A run starts at its first letter, and punctuation, spaces and digits stay with the preceding run. Empty runs are dropped. `"".join` of the texts equals the input.
  - `Speaker.set_russian(on: bool) -> None` and `Speaker.russian -> bool`.

- [ ] **Step 1: write the failing tests.**
  - `russian_voice_for("fr-FR-RemyMultilingualNeural") == "ru-RU-DmitryNeural"`, and the same for Henri. Vivienne and a Piper `Path` give Svetlana.
  - `split_scripts("En russe, on dit : Привет, как дела ? Voilà.") == [(False, "En russe, on dit : "), (True, "Привет, как дела ? "), (False, "Voilà.")]`.
  - `split_scripts("Bonjour") == [(False, "Bonjour")]`.
  - Speaker with a fake online synth that records `(voice, text)`, with the Vivienne voice:
    - `say("On dit : Привет.")` → the calls are `("fr-FR-VivienneMultilingualNeural", "On dit : ")` and `("ru-RU-SvetlanaNeural", "Привет.")`;
    - after `set_russian(True)`, `say("Привет, Paris.")` → one call with Svetlana and the whole text;
    - text without Cyrillic → a single call with the French voice and the same `cache` flag as before.
  - The Russian online voice raises and a fallback exists → the Piper fallback synth is used, as for the French voice.
- [ ] **Step 2:** run them → FAIL.
- [ ] **Step 3: implement.**
  - `_synth_part(text, cache, voice=None)` uses `voice or self._path`.
  - `_speak_blocking` expands each sentence from `split_sentences` into `(voice, run)` pieces. Russian mode means one piece with the Russian voice. A Piper current voice means no expansion.
  - The pieces are synthesized one ahead, exactly as the sentences are today.
- [ ] **Step 4:** `uv run pytest tests/test_voices.py tests/test_voices_online.py tests/test_tts.py -q` → PASS.
- [ ] **Step 5:** commit `feat: read Cyrillic with a native Russian voice`.

### Task 4: Haiku in Russian mode and the mode tools

**Files:**
- Modify: `src/drvocal/brain_claude.py`
- Modify: `src/drvocal/brain_tools.py`
- Test: `tests/test_brain_claude.py`, `tests/test_brain_tools.py`

**Interfaces:**
- Consumes: `Intent("mode.russian")` and `Intent("mode.french")` from Task 2.
- Produces:
  - `ClaudeBrain.russian: bool`, default False, an attribute set by `Assistant`.
  - Tools `mode_russian` and `mode_french`, with no arguments. `to_intent` maps them to `Intent("mode.russian", {})` and `Intent("mode.french", {})`.

- [ ] **Step 1: write the failing tests.**
  - With `russian = True`, the system prompt sent ends with the exact Russian prompt from Global Constraints. With False, that prompt is absent.
  - Both `SYSTEM_PROMPT` and `ACTION_PROMPT` contain the exact translation line.
  - `to_intent("mode_russian", {}, known)` gives `Intent("mode.russian", {})`, and the same for `mode_french`. Both tools are in `TOOLS`.
  - The existing rule that drops actions after a web search also drops the mode tools.
- [ ] **Step 2:** run them → FAIL.
- [ ] **Step 3: implement.** The Russian prompt is appended in `_system` when `known` is None too.
- [ ] **Step 4:** `uv run pytest tests/test_brain_claude.py tests/test_brain_tools.py -q` → PASS.
- [ ] **Step 5:** commit `feat: Haiku answers in Russian in Russian mode and can switch modes`.

### Task 5: The Assistant drives the mode

**Files:**
- Modify: `src/drvocal/app.py`
- Modify: `src/drvocal/__main__.py`
- Modify: `README.md`, with a short section « Mode russe »
- Test: `tests/test_app.py`, `tests/test_main.py`

**Interfaces:**
- Consumes:
  - `Transcriber.language` (Task 1);
  - `mode.*` intents (Tasks 2 and 4);
  - `Speaker.set_russian` (Task 3), called only if the speaker has it, via `getattr`, because the test fakes may not;
  - `ClaudeBrain.russian` (Task 4).
- Produces:
  - `Assistant(..., set_language: Callable[[str], None] | None = None)`;
  - `Assistant.russian -> bool`.

- [ ] **Step 1: write the failing tests** in `tests/test_app.py`, using the existing FakeBrain and fake speaker:
  - « parlons russe » sets the language to `"ru"`, sets `brain.russian` to True and calls `speaker.set_russian(True)`. The spoken text is the entry phrase.
  - Without a brain, « parlons russe » speaks the refusal phrase and changes nothing.
  - In the mode, « давай по-французски » reverts all three and then speaks the exit phrase, in French.
  - Outside the mode, the exit intent speaks « Je parle déjà français. ».
  - A Haiku reply with intent `mode.french` plus text: the mode is reverted before the text is spoken.
  - `mode.*` intents coming from Haiku go through `_run_setting`, never the catalogue.
- [ ] **Step 2:** run them → FAIL.
- [ ] **Step 3: implement.**
  - The `mode.russian` and `mode.french` branches go in `_run_setting`. Its docstring and the branch on `intent.action.startswith(("voice.", "mode."))` already cover them.
  - `_run_actions` sends `mode.*` intents to `_run_setting`.
  - In `__main__.py`, pass `set_language=lambda lang: setattr(transcriber, "language", lang)`.
  - Network refusal: see the ruling below.
- [ ] **Step 4:** `uv run pytest -q` (the whole suite) → PASS. Then `uv run ruff check src tests` → clean.
- [ ] **Step 5:** commit `feat: switch Dr Vocal into Russian mode by voice`.

Ruling: the spec's refusal « sans réseau » is applied when no brain is configured. There is no cheap network probe. An unreachable network in Russian mode uses the existing « Haiku injoignable » path. Cost if wrong: a failure message instead of a refusal up front.
