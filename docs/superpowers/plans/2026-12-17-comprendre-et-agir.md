# Comprendre et agir Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Quand les règles regex ne reconnaissent pas une phrase, Claude Haiku choisit une action du catalogue (appel d'outil) ou répond ; deux nouvelles actions : volume par application et ouverture d'application.

**Architecture:** `intent.parse` reste en première ligne. Sinon `ClaudeBrain.ask` déclare les actions comme outils et renvoie un `BrainReply` (texte et/ou `Intent`s) ; `Assistant._answer` exécute les `Intent`s via `Catalogue.run` comme une commande reconnue. Les nouvelles actions vivent dans `system_audio.py` (Core Audio via pycaw) et `app_launcher.py` (index des raccourcis du menu Démarrer).

**Tech Stack:** Python 3.12, asyncio, `anthropic` (Haiku `claude-haiku-5-5`, tool use + `web_search`), `pycaw` (nouveau, Windows), pytest + pytest-asyncio, ruff.

**Spec:** `docs/superpowers/specs/2026-12-17-comprendre-et-agir-design.md`

## Global Constraints

- Une phrase reconnue par `parse` ne passe jamais par Haiku et ne devient pas plus lente.
- Haiku ne peut produire que des actions de `ACTION_NAMES` ; aucun outil ne prend de commande, de chemin ou d'exécutable libre.
- Pas de confirmation « oui/non » avant une action. Chaque action choisie par Haiku est annoncée en une courte phrase (`Outcome.speak`), sauf mode silencieux.
- Mode silencieux : Haiku est appelé pour les actions ; sons de succès/échec conservés ; aucune phrase parlée.
- Fenêtre de suite (phrase sans mot de réveil) : action seulement si impératif clairement adressé à Dr Vocal ; sinon silence total (ni son ni phrase).
- Nom inconnu (projet, salon, membre, application) : rien n'est exécuté, Dr Vocal dit « Je ne trouve pas … ».
- Au plus trois actions par phrase, exécutées dans l'ordre.
- `OllamaBrain` garde son comportement (texte seul).
- Texte utilisateur en français ; commentaires du code en français sans accents (style existant) ; messages de commit en anglais, conventionnels (`feat:`, `fix:`).
- Vérification : `uv run ruff check .` et `uv run pytest -m "not slow"`.

## Review Focus

1. « lance Daft Punk » / « ouvre Daft Punk » doit toujours jouer de la musique : la règle d'ouverture ne prend que des noms présents dans l'index d'applications (test dans Task 4).
2. « monte le volume de 5 » = Spotify +5, pas une application nommée « 5 » (test dans Task 4).
3. Une conversation entendue dans la fenêtre de suite ne déclenche ni action ni son (test dans Task 7).
4. Haiku invente un projet Claude → « Je ne trouve pas le projet X. », rien n'est lancé (test dans Task 5).
5. « baisse Discord » alors que Discord n'a pas de session audio → « Discord ne joue pas de son en ce moment. » au lieu d'une erreur (test dans Task 2).

---

### Task 1: Volume Spotify relatif d'un nombre de points

**Files:**
- Modify: `src/drvocal/actions_spotify.py:61,710-724` (`volume`)
- Test: `tests/test_spotify.py`

**Interfaces:**
- Produces: `spotify.volume` accepte `{"step": "up"|"down", "amount": "<1-100>"}` ; sans `amount`, le pas reste `VOLUME_STEP` (15). Résultat borné à 0..100.

- [ ] **Step 1: Write the failing tests** `test_volume_up_by_amount` (volume actuel 40, `{"step":"up","amount":"5"}` → `client.volume(45)`), `test_volume_down_by_amount_clamps_at_zero` (actuel 3, `amount` 10 → `volume(0)`), `test_volume_step_without_amount_uses_default` (actuel 40 → 55).
- [ ] **Step 2: Run** `uv run pytest tests/test_spotify.py -k volume -q` — Expected: les deux tests `amount` échouent.
- [ ] **Step 3: Implement** : lire `intent.args.get("amount")`, entier valide sinon `VOLUME_STEP`.
- [ ] **Step 4: Run** la même commande — Expected: PASS.
- [ ] **Step 5: Commit** `feat: let the Spotify volume move by a given amount`

### Task 2: Volume par application (`system.app_volume`)

**Files:**
- Create: `src/drvocal/system_audio.py`
- Modify: `src/drvocal/actions.py` (ajouter `"system.app_volume"` à `ACTION_NAMES`), `src/drvocal/__main__.py` (enregistrement), `pyproject.toml` (`uv add "pycaw; sys_platform == 'win32'"`)
- Test: `tests/test_system_audio.py`

**Interfaces:**
- Produces:
  - `@dataclass class AppAudio: process: str` (nom d'exécutable sans `.exe`, minuscules) `; display: str; get_volume: Callable[[], int]; set_volume: Callable[[int], None]; set_mute: Callable[[bool], None]`
  - `list_sessions() -> list[AppAudio]` (pycaw `AudioUtilities.GetAllSessions`, `ISimpleAudioVolume` ; ignore les sessions sans processus)
  - `resolve(spoken: str, sessions: list[AppAudio]) -> list[AppAudio]`
  - `target_level(current: int, level: int | None, step: str | None, amount: int | None) -> int`
  - `register_system_audio(catalogue: Catalogue, sessions: Callable[[], list[AppAudio]] = list_sessions) -> None`
  - Args de l'intent : `app` (obligatoire), et un de `level` / `step` (+ `amount` facultatif) / `mute` (`"on"`|`"off"`).
- Règles de `resolve` : comparaison sur texte replié (minuscules, sans accents). Alias : `ALIASES = {"discord": "discord", "le navigateur": ("chrome","msedge","firefox","opera","brave"), "chrome": "chrome", "edge": "msedge", "firefox": "firefox", "steam": "steamwebhelper"}`. « le jeu » / « mon jeu » / « jeu » = sessions dont le processus n'est pas dans `NOT_GAME = {"discord","spotify","chrome","msedge","firefox","opera","brave","steamwebhelper","python","pythonw","drvocal","explorer"}`. Sinon correspondance exacte puis `difflib.get_close_matches(cutoff=0.75)` sur `process` et `display`. Pas de pas par défaut autre que 15.

- [ ] **Step 1: Write the failing tests** (sessions factices, sans pycaw) :
  - `test_resolve_alias_discord` → la session `discord`.
  - `test_resolve_game_is_the_non_app_session` : sessions `discord`, `chrome`, `valorant` → `[valorant]`.
  - `test_target_level_clamps` : `target_level(95,None,"up",10) == 100` ; `target_level(40,30,None,None) == 30`.
  - `test_handler_sets_volume_and_speaks` : `{"app":"discord","level":"40"}` → `set_volume(40)`, `Outcome(True, "Discord à 40 %.")`.
  - `test_handler_mutes` : `{"app":"chrome","mute":"on"}` → `set_mute(True)`, `ok`.
  - `test_unknown_app_has_no_session` : `{"app":"discord"}` sans session Discord → `Outcome(False, "Discord ne joue pas de son en ce moment.")`.
  - `test_two_games_refuses` : deux sessions non exclues + « le jeu » → `Outcome(False, "Plusieurs jeux jouent du son, dites son nom.")`.
- [ ] **Step 2: Run** `uv run pytest tests/test_system_audio.py -q` — Expected: FAIL (module absent).
- [ ] **Step 3: Implement** `system_audio.py` ; importer pycaw paresseusement dans `list_sessions` (les tests ne l'importent pas). Ajouter le nom à `ACTION_NAMES`, appeler `register_system_audio(catalogue)` dans `__main__.py` à côté des autres `register_*` (Windows seulement : `sys.platform == "win32"`).
- [ ] **Step 4: Run** `uv run pytest tests/test_system_audio.py tests/test_actions.py -q && uv run ruff check .` — Expected: PASS.
- [ ] **Step 5: Commit** `feat: set the volume of any application by voice`

### Task 3: Ouvrir une application (`system.open_app`)

**Files:**
- Create: `src/drvocal/app_launcher.py`
- Modify: `src/drvocal/actions.py` (`"system.open_app"`), `src/drvocal/__main__.py`
- Test: `tests/test_app_launcher.py`

**Interfaces:**
- Produces:
  - `START_MENU_DIRS: list[Path]` = `%ProgramData%\Microsoft\Windows\Start Menu\Programs` et `%AppData%\Microsoft\Windows\Start Menu\Programs`
  - `class AppIndex: __init__(self, dirs: list[Path], refresh_s: float = 600.0, clock=time.monotonic)`; `names() -> list[str]` (noms repliés, triés) ; `find(spoken: str) -> list[Path]` (exact replié, sinon `difflib` cutoff 0.8). Index = `*.lnk` récursif, clé = nom de fichier sans extension replié ; exclut les noms contenant `uninstall`, `desinstall`, `readme`, `help`, `aide`. Reconstruit à la demande si plus vieux que `refresh_s`.
  - `register_app_launcher(catalogue: Catalogue, index: AppIndex, start: Callable[[Path], None] = os.startfile) -> None` ; arg `app`.
- Messages : succès `Outcome(True, "J'ouvre <Nom affiché>.")` ; absent `Outcome(False, "Je ne trouve pas l'application <app>.")` ; plusieurs `Outcome(False, "Plusieurs applications correspondent à <app>, dites le nom exact.")`.

- [ ] **Step 1: Write the failing tests** (`tmp_path` avec faux `.lnk`) : `test_index_lists_shortcuts_without_uninstallers`, `test_find_tolerates_small_errors` (« stime » → `Steam.lnk`), `test_open_starts_the_shortcut` (le `start` factice reçoit le chemin), `test_unknown_app_refuses`, `test_index_refreshes_after_delay` (horloge factice, nouveau raccourci vu après 601 s).
- [ ] **Step 2: Run** `uv run pytest tests/test_app_launcher.py -q` — Expected: FAIL.
- [ ] **Step 3: Implement** ; dans `__main__.py`, créer un `AppIndex(START_MENU_DIRS)` unique (réutilisé par Tasks 4 et 5) et l'enregistrer.
- [ ] **Step 4: Run** `uv run pytest tests/test_app_launcher.py tests/test_actions.py -q && uv run ruff check .` — Expected: PASS.
- [ ] **Step 5: Commit** `feat: open an application from the Start menu by voice`

### Task 4: Règles regex pour les tournures courantes

**Files:**
- Modify: `src/drvocal/intent.py` (`parse`, nouvelles règles avant `_PLAY` et avant `_VOLUME*`), `src/drvocal/__main__.py:281` (`lambda text: parse(text, settings, app_index.names())`)
- Test: `tests/test_intent.py`

**Interfaces:**
- Consumes: `AppIndex.names()` (Task 3).
- Produces: `parse(text: str, settings: Settings, apps: Collection[str] = ()) -> Intent | None`.

- [ ] **Step 1: Write the failing tests** (`apps=("steam","discord")`) :
  - « ouvre Steam » → `Intent("system.open_app", {"app": "Steam"})` ; « lance discord » idem.
  - « lance Daft Punk » → `spotify.play` (inchangé) ; « ouvre Steam » avec `apps=()` → `spotify.play` (inchangé).
  - « mets le son de Discord à 40 » → `system.app_volume {"app":"Discord","level":"40"}`.
  - « baisse le son du jeu » → `{"app":"jeu","step":"down"}` ; « monte Discord de 10 » → `{"app":"Discord","step":"up","amount":"10"}`.
  - « coupe le son de Chrome » → `{"app":"Chrome","mute":"on"}`.
  - « monte le volume de 5 » → `spotify.volume {"step":"up","amount":"5"}` ; « monte le volume » → `{"step":"up"}` (inchangé) ; « baisse le son de Spotify » et « baisse la musique » → `spotify.volume {"step":"down"}`.
  - « tu peux monter le volume de 5 » → `spotify.volume {"step":"up","amount":"5"}` (ligne du journal réel).
- [ ] **Step 2: Run** `uv run pytest tests/test_intent.py -q` — Expected: les nouveaux tests échouent, les anciens passent.
- [ ] **Step 3: Implement** : règle d'ouverture `^(?:ouvre|lance|demarre)(?:~moi)? (?:l'application |le logiciel )?(.+)$` seulement si le nom replié est dans `apps` ; règle volume d'application dont la cible n'est ni un nombre, ni `spotify`, ni `la musique`, ni vide ; étendre `_POLITE_PLAY` (préfixe poli) aux verbes de volume. Les tests existants de `test_intent.py` doivent tous rester verts.
- [ ] **Step 4: Run** `uv run pytest tests/test_intent.py tests/test_eval_voice.py -q -m "not slow"` — Expected: PASS.
- [ ] **Step 5: Commit** `feat: recognise common app volume and open-app phrasings`

### Task 5: Outils d'action pour Haiku (`brain_tools.py`)

**Files:**
- Create: `src/drvocal/brain_tools.py`
- Test: `tests/test_brain_tools.py`

**Interfaces:**
- Produces:
  - `@dataclass(frozen=True) class Known: projects: list[str]; channels: list[str]; members: list[str]; apps: list[str]; audio_apps: list[str]`
  - `TOOLS: list[dict]` — format Anthropic `{"name","description","input_schema"}` ; nom d'outil = nom d'action avec `.` → `_` (ex. `system_app_volume`). Propriétés toutes `string` sauf mention :
    | action | propriétés (obligatoires en gras) |
    |---|---|
    | spotify.play | **query** |
    | spotify.pause / resume / next / previous / like / dj / undo | — |
    | spotify.volume | level, step (`up`/`down`), amount |
    | spotify.add_to_playlist | **playlist** |
    | discord.mute_self / deafen_self | — |
    | discord.mute_member | **member** |
    | discord.move_self | **channel** |
    | discord.message | **channel**, **text** |
    | claude.prompt | **project**, **prompt** |
    | claude.continue | **prompt** |
    | claude.stop | — |
    | notes.start, journal.open | — |
    | system.app_volume | **app**, level, step, amount, mute (`on`/`off`) |
    | system.open_app | **app** |
    Descriptions en français, une phrase, qui disent quand l'utiliser (ex. `spotify.volume` : « Volume de Spotify ou de la musique » ; `system.app_volume` : « Volume d'une autre application : Discord, le jeu, le navigateur »). `claude.prompt.prompt` : « la demande de l'utilisateur, mot pour mot ».
  - `context_text(known: Known) -> str` : une ligne par liste non vide (« Projets Claude : a, b. »…), à ajouter au prompt système.
  - `to_intent(tool_name: str, args: dict, known: Known) -> Intent | str` : `str` = phrase de refus. Rejette (refus « Je ne sais pas faire ça. ») un nom d'outil inconnu ; ne garde que les clés du schéma, converties en `str` ; `claude.prompt` dont le projet replié n'est pas dans `known.projects` → « Je ne trouve pas le projet <project>. » (projet ramené à sa clé connue sinon). Salons, membres et applications : validés par leurs propres handlers (déjà « Je ne trouve pas … »).

- [ ] **Step 1: Write the failing tests** : `test_every_tool_maps_to_a_catalogue_action` (chaque `name` ↔ un élément de `ACTION_NAMES`), `test_to_intent_volume`, `test_to_intent_drops_unknown_keys`, `test_unknown_tool_refused`, `test_unknown_project_refused` (« Je ne trouve pas le projet blabla. »), `test_project_case_insensitive` (« DrVocal » → clé `drvocal`), `test_context_lists_known_names`.
- [ ] **Step 2: Run** `uv run pytest tests/test_brain_tools.py -q` — Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** même commande + `uv run ruff check .` — Expected: PASS.
- [ ] **Step 5: Commit** `feat: describe the action catalogue as tools for Claude`

### Task 6: `ClaudeBrain` choisit des actions

**Files:**
- Modify: `src/drvocal/brain.py` (ajout de `BrainReply`), `src/drvocal/brain_claude.py`, `src/drvocal/__main__.py:82-95` (`_make_claude_brain` passe `known`)
- Test: `tests/test_brain_claude.py`

**Interfaces:**
- Consumes: `TOOLS`, `Known`, `context_text`, `to_intent` (Task 5).
- Produces:
  - `brain.py` : `@dataclass(frozen=True) class BrainReply: text: str | None = None; intents: tuple[Intent, ...] = ()` ; `IGNORED = BrainReply()`.
  - `ClaudeBrain.__init__(..., known: Callable[[], Known] | None = None)` ; `None` = comportement actuel sans outils d'action.
  - `ClaudeBrain.ask(question: str, history: list[dict], follow_up: bool = False) -> BrainReply`.
- Comportement :
  - outils = `[SEARCH_TOOL, *TOOLS]` ; prompt système = prompt actuel sans la consigne « réponds que la commande n'a pas été comprise », plus : appelle un outil seulement si la phrase demande clairement une action ; plusieurs actions demandées → plusieurs appels ; `context_text(known())`.
  - `follow_up=True` ajoute : « Cette phrase a été entendue sans mot de réveil. N'appelle un outil que si c'est un ordre adressé à Dr Vocal dans la suite de l'échange. Si la phrase ne lui est pas adressée, réponds exactement <ignorer>. » ; réponse texte `<ignorer>` → `IGNORED`.
  - Blocs `tool_use` (pas `server_tool_use`) : `to_intent` sur chacun, au plus 3 ; intents valides dans l'ordre ; refus éventuels joints dans `text` ; texte du modèle ignoré quand au moins un `tool_use` est présent. Pas d'aller-retour `tool_result`. Si `stop_reason == "tool_use"`, on s'arrête là.
  - Sans `tool_use` : `BrainReply(text=answer)` (logique actuelle : `clean`, `UNVERIFIED`, `pause_turn`).
  - `OllamaBrain.ask` inchangé (renvoie `str`) ; l'app accepte les deux (Task 7).

- [ ] **Step 1: Write the failing tests** (`FakeClient` existant, ajouter un helper `_tool(name, input)` de type `tool_use`) :
  - `test_tool_call_becomes_intent` : `system_app_volume {"app":"discord","level":"40"}` → `BrainReply(intents=(Intent("system.app_volume", {...}),))`.
  - `test_tools_are_declared` : la requête contient `web_search` et `system_open_app`.
  - `test_three_actions_max` : 4 `tool_use` → 3 intents.
  - `test_unknown_project_spoken` : `claude_prompt {"project":"blabla","prompt":"x"}` → `text == "Je ne trouve pas le projet blabla."`, `intents == ()`.
  - `test_follow_up_ignore` : réponse `<ignorer>` avec `follow_up=True` → `IGNORED` ; et le prompt système contient la consigne de suite.
  - `test_text_answer_unchanged` : les tests existants, adaptés à `.text`.
- [ ] **Step 2: Run** `uv run pytest tests/test_brain_claude.py -q` — Expected: FAIL.
- [ ] **Step 3: Implement** ; dans `__main__.py`, `known` construit `Known(projects=list(settings.projects), channels=list(settings.discord_channels), members=list(settings.discord_members), apps=app_index.names(), audio_apps=[s.process for s in list_sessions()])` (protégé par `try/except` : liste vide en cas d'erreur pycaw).
- [ ] **Step 4: Run** `uv run pytest tests/test_brain_claude.py tests/test_main.py -q && uv run ruff check .` — Expected: PASS.
- [ ] **Step 5: Commit** `feat: let Claude pick an action when the rules do not understand`

### Task 7: L'assistant exécute les actions choisies par Haiku

**Files:**
- Modify: `src/drvocal/app.py` (`_answer` vers 466-497, `_journal`), `src/drvocal/command_log.py` (`record(..., via: str | None = None)` → champ `"via"` dans la ligne JSON si non nul)
- Test: `tests/test_app.py`, `tests/test_command_log.py`

**Interfaces:**
- Consumes: `BrainReply`, `IGNORED` (Task 6).
- Produces: comportement de `_answer(text, audio, stt_ms, follow_up)` :
  - `looks_like_command` n'empêche plus l'appel au cerveau quand celui-ci est un `ClaudeBrain` avec actions (attribut `self._brain_acts = getattr(brain, "acts", False)` ; `ClaudeBrain.acts` vrai si `known` fourni). Sans cerveau qui agit : comportement actuel conservé.
  - Mode silencieux ou `talk=False` : le cerveau est appelé si `acts` ; ses textes ne sont pas dits.
  - Réponse `str` (Ollama) → traitée comme `BrainReply(text=…)`.
  - `IGNORED` → retour `False`, aucun son, aucune phrase, journal avec `ok=None`.
  - `intents` → pour chacun, dans l'ordre, `await self._run_action(intent, text, audio, stt_ms, via="haiku")` (attendu, pas `_spawn`, pour garder l'ordre) ; puis `text` éventuel dit ; retour `False` (pas de fenêtre de suite après une action).
  - Texte seul → comportement actuel (conversation, fenêtre de suite).
  - `self._brain.ask(text, history, follow_up=follow_up)` seulement si le cerveau accepte `follow_up` (`acts`) ; sinon appel actuel à deux arguments.
  - `_run_action(..., via: str | None = None)` transmet `via` à `_journal` → `CommandLog.record`.

- [ ] **Step 1: Write the failing tests** (étendre `FakeBrain` avec `acts=True` et `follow_ups` enregistrés) :
  - `test_brain_action_runs_through_catalogue` : « tu peux monter Discord un peu » → `BrainReply(intents=(Intent("system.app_volume", ...),))` ; `FakeCatalogue` a reçu l'intent ; `speaker.said` contient son `Outcome.speak`.
  - `test_command_like_text_goes_to_acting_brain` : « envoie bonjour à personne » avec `acts=True` → le cerveau est interrogé (remplace l'attente de `test_command_like_text_skips_brain` pour ce cas ; l'ancien test reste vrai avec `acts=False`).
  - `test_silent_mode_still_acts` : `prefs.silent=True` → l'action s'exécute, `player.played` finit par `"success"`, `speaker.said == []`.
  - `test_follow_up_ignored_is_silent` : 2ᵉ phrase en fenêtre de suite → `IGNORED` ; aucun son ajouté, rien dit ; `follow_up=True` transmis.
  - `test_actions_run_in_order` : deux intents → ordre d'appel du catalogue respecté.
  - `test_log_marks_haiku` (`test_command_log.py`) : `record(..., via="haiku")` écrit `"via": "haiku"` ; sans `via`, pas de clé.
- [ ] **Step 2: Run** `uv run pytest tests/test_app.py tests/test_command_log.py -q` — Expected: les nouveaux tests échouent.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `uv run ruff check . && uv run pytest -m "not slow" -q` — Expected: toute la suite PASS.
- [ ] **Step 5: Update docs** : README (nouvelles commandes « ouvre … », « mets le son de Discord à 40 », phrases libres comprises par Haiku) et note dans `docs/superpowers/specs/2026-12-05-assistant-conversationnel-design.md` que l'anti-objectif « pas d'actions déclenchées par le modèle » est levé par la conception du 2026-12-17.
- [ ] **Step 6: Commit** `feat: run the actions Claude picks for free-form sentences`

### Vérification finale (manuelle, Windows, avec la clé Anthropic)

- [ ] Dire : « tu peux monter le volume de 5 », « mets le son de Discord à 30 », « ouvre Steam », « coupe mon micro », « lance Claude sur DrVocal pour corriger le README », « qui a gagné le match du PSG hier ». Chaque phrase agit ou répond ; `commands.jsonl` marque `"via": "haiku"` pour celles hors règles.
- [ ] Vérifier qu'une phrase reconnue par les règles (« pause ») ne déclenche aucun appel API (journal sans `via`).
