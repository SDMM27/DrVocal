# Assistant conversationnel : plan d'implémentation

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Dr Vocal confirme ses actions à voix haute, répond aux questions libres via un modèle Ollama local (avec recherche web Ollama), permet une suite de conversation, un changement de voix et un mode silencieux.

**Architecture:** Les règles de `intent.py` restent prioritaires. Un texte non reconnu passe par un garde-fou « ressemble à une commande », puis par `Brain` (client `/api/chat` d'Ollama, outil `recherche_web` branché sur `WebSearch`). `Assistant` parle via `Speaker` (voix interchangeable à chaud) et ouvre une fenêtre de suite après chaque réponse parlée. Les préférences (voix, silence) sont dans `prefs.json`.

**Tech Stack:** Python 3.12+, asyncio, `urllib.request` (aucune dépendance nouvelle), Piper, sounddevice, pystray, pytest.

**Spec:** `docs/superpowers/specs/2026-12-05-assistant-conversationnel-design.md`

**Prérequis :** le travail non commité de `fix/faux-reveils` (icône `tray.py`, `single_instance.py`) est livré et fusionné dans `feat/dr-vocal` avant de commencer ; la branche de ce plan part de `feat/dr-vocal` à jour.

## Global Constraints

- Commandes connues : aucun appel réseau ni modèle de plus, aucun délai ajouté.
- Réponses du modèle : une ou deux phrases, pas de markdown, pas de listes.
- Aucune action exécutée par le modèle : il ne renvoie que du texte.
- Panne d'Ollama ou de la recherche : jamais d'exception jusqu'à la boucle ; phrase d'excuse (ou son d'échec en silencieux).
- Clé Ollama dans `SecretStore` sous le nom `ollama_api_key`, jamais dans `config.toml` ni dans le journal.
- Réseau sortant nouveau : uniquement `https://ollama.com/api/web_search`, sur demande d'outil du modèle ou d'office pour une question d'actualité (révision acceptée par l'utilisateur, voir la conception).
- Textes UI et commentaires en français sans accents dans le code (style du dépôt), avec accents dans les phrases parlées.
- Vérifications : `uv run ruff check .`, `uv run pyright`, `uv run pytest -m "not slow"`.

## Review Focus

1. Dr Vocal s'entend lui-même : micro ignoré pendant `Speaker.say`, fenêtre de suite ouverte après la fin de la lecture (test Task 6).
2. Ollama arrêté ou modèle absent : `BrainUnavailable` → « Je ne peux pas répondre pour l'instant. » (test Task 4 + Task 6).
3. Clé absente ou refusée (401) / quota (429) : réponse sans recherche, préfixée « Sans pouvoir vérifier, » (test Task 4).
4. Le modèle boucle sur l'outil : au plus 2 recherches, puis réponse forcée sans outils (test Task 4).
5. Voix choisie supprimée du disque entre deux lancements : retour à `tts_voice` de la config, sans crash (test Task 2).

---

### Task 1: Préférences persistantes

**Files:**
- Create: `src/drvocal/prefs.py`
- Test: `tests/test_prefs.py`

**Interfaces:**
- Produces: `Prefs(path: Path)` avec propriétés `voice: str | None` et `silent: bool` (setters qui écrivent aussitôt le fichier JSON, écriture atomique via fichier temporaire + `replace`). Chemin par défaut : `config_dir() / "prefs.json"`.

- [ ] **Step 1: Tests** : `test_defaults` (fichier absent → `voice is None`, `silent is False`) ; `test_roundtrip` (set voice="tom", silent=True, nouvelle instance relit les mêmes valeurs) ; `test_corrupt_file` (contenu `"{pas du json"` → valeurs par défaut, pas d'exception).
- [ ] **Step 2:** `uv run pytest tests/test_prefs.py -v` → FAIL (module absent).
- [ ] **Step 3:** Implémenter `Prefs`.
- [ ] **Step 4:** Tests PASS.
- [ ] **Step 5:** Commit `feat: garder la voix et le mode silencieux entre deux lancements`.

### Task 2: Voix disponibles et changement à chaud

**Files:**
- Create: `src/drvocal/voices.py`
- Modify: `src/drvocal/audio/tts.py`
- Test: `tests/test_voices.py`, `tests/test_tts.py`

**Interfaces:**
- Produces: `list_voices(directory: Path) -> dict[str, Path]` (clé = nom parlé replié en minuscules sans accents, dérivé de `fr_FR-<nom>-<qualite>.onnx` ; si deux qualités pour un même nom, garder `medium`) ; `spoken_name(path: Path) -> str` (« Tom », « Siwis ») ; `resolve_voice(prefs_voice: str | None, voices: dict[str, Path], default: Path) -> Path`.
- Produces dans `Speaker` : `set_voice(path: Path) -> None` (prend effet à la phrase suivante, recharge Piper paresseusement), `voice_path: Path`, `speaking: bool`, `stop() -> None` (coupe la lecture en cours via `sounddevice.stop()` ; injectable comme `play`).

- [ ] **Step 1: Tests** : `test_list_voices` sur un dossier temporaire avec `fr_FR-tom-medium.onnx`, `fr_FR-siwis-low.onnx`, `fr_FR-siwis-medium.onnx`, `notes.txt` → `{"tom": ..tom-medium, "siwis": ..siwis-medium}` ; `test_spoken_name` → `"Tom"` ; `test_resolve_missing_falls_back` (prefs="gilles" absent → `default`) ; `test_set_voice_reloads` (synth factice : après `set_voice`, le synth reçoit le nouveau chemin) ; `test_speaking_flag` (vrai pendant `say`, faux après).
- [ ] **Step 2:** FAIL.
- [ ] **Step 3:** Implémenter. Pour `set_voice` : remettre `self._voice = None` et changer `self._path` sous le verrou.
- [ ] **Step 4:** PASS (`uv run pytest tests/test_voices.py tests/test_tts.py -v`).
- [ ] **Step 5:** Commit `feat: choisir la voix de Dr Vocal parmi les voix Piper installees`.

### Task 3: Recherche web Ollama

**Files:**
- Create: `src/drvocal/websearch.py`
- Create: `tools/set_ollama_key.py` (demande la clé avec `getpass`, l'écrit via `storage.default_store().set("ollama_api_key", ...)`)
- Test: `tests/test_websearch.py`

**Interfaces:**
- Produces: `@dataclass SearchResult(title: str, url: str, content: str)` ; `class WebSearchError(Exception)` ; `class OllamaWebSearch(api_key: str, timeout: float = 8.0, post: Callable[[str, dict, dict, float], dict] | None = None)` avec `async search(query: str, max_results: int = 3) -> list[SearchResult]`. Requête : `POST https://ollama.com/api/web_search`, en-tête `Authorization: Bearer <clé>`, corps `{"query": ..., "max_results": ...}`, lecture de `results[].title/url/content`. `content` tronqué à 1500 caractères par résultat. Appel bloquant via `asyncio.to_thread`. Toute erreur HTTP, réseau, délai ou JSON → `WebSearchError` (message sans la clé).

- [ ] **Step 1: Tests** avec `post` factice : `test_parses_results` ; `test_truncates_content` ; `test_http_401_raises` ; `test_timeout_raises` ; `test_error_message_hides_key` (`"sk-secret" not in str(exc)`).
- [ ] **Step 2:** FAIL. **Step 3:** Implémenter (`urllib.request`). **Step 4:** PASS.
- [ ] **Step 5:** Commit `feat: recherche web Ollama pour les questions libres`.

### Task 4: Cerveau Ollama et contexte de conversation

**Files:**
- Create: `src/drvocal/brain.py`
- Test: `tests/test_brain.py`

**Interfaces:**
- Consumes: `OllamaWebSearch.search`, `SearchResult`, `WebSearchError` (Task 3).
- Produces: `class BrainUnavailable(Exception)` ; `class Conversation(max_turns: int = 5, idle_s: float = 120.0, clock: Callable[[], float] = time.monotonic)` avec `history() -> list[dict]` (vide si inactif depuis plus de `idle_s`), `add(question: str, answer: str) -> None` ; `class OllamaBrain(url: str, model: str, search: OllamaWebSearch | None, timeout: float = 30.0, max_searches: int = 2, chat: Callable[[dict], Awaitable[dict]] | None = None, on_search: Callable[[str], None] | None = None)` avec `async ask(question: str, history: list[dict]) -> str`.
- Comportement : `POST {url}/api/chat` avec `{"model", "messages", "stream": false, "think": false, "tools": [...]}` ; outil `recherche_web(requete: str)` seulement si `search` n'est pas `None`. Boucle : si la réponse contient `tool_calls`, appeler `search`, ajouter un message `role: "tool"` avec les résultats (titre + contenu), relancer ; après `max_searches`, relancer **sans** `tools`. Si une recherche lève `WebSearchError`, envoyer au modèle le message outil « recherche indisponible » et préfixer la réponse finale par « Sans pouvoir vérifier, » (première lettre de la réponse mise en minuscule). `on_search(query)` appelé pour chaque recherche (journal + signal d'attente). Erreur réseau / HTTP / délai vers Ollama → `BrainUnavailable`. Réponse nettoyée : retrait du markdown (`*`, `#`, puces), espaces repliés.
- Prompt système (texte exact) :
  > Tu es Dr Vocal, un assistant vocal français. Réponds en une ou deux phrases courtes, faites pour être lues à voix haute : pas de listes, pas de mise en forme, pas d'émojis. Si la question porte sur l'actualité, un résultat récent, la météo, un prix ou un fait dont tu n'es pas sûr, utilise l'outil recherche_web. Si tu ne sais pas, dis-le simplement. Nous sommes le {date du jour en toutes lettres}.

- [ ] **Step 1: Tests** avec `chat` factice : `test_simple_answer` ; `test_tool_call_then_answer` (1er appel renvoie `tool_calls` avec `{"requete": "PSG score"}`, `search` factice appelé avec `"PSG score"`, 2e appel → texte) ; `test_max_two_searches` (le modèle demande l'outil en boucle → exactement 2 recherches, 3e appel sans clé `tools`) ; `test_search_error_prefix` (réponse commence par « Sans pouvoir vérifier, ») ; `test_no_search_no_tools` (`search=None` → pas de clé `tools`) ; `test_ollama_down_raises` (`chat` lève `OSError` → `BrainUnavailable`) ; `test_strips_markdown` (`"**L'Allemagne** a gagné."` → `"L'Allemagne a gagné."`) ; `test_conversation_expires` (horloge factice : après 121 s, `history() == []`) ; `test_conversation_keeps_last_five`.
- [ ] **Step 2:** FAIL. **Step 3:** Implémenter. **Step 4:** PASS.
- [ ] **Step 5:** Commit `feat: repondre aux questions libres avec un modele Ollama local`.

### Task 5: Règles vocales nouvelles et garde-fou des commandes

**Files:**
- Modify: `src/drvocal/intent.py`
- Test: `tests/test_intent.py`

**Interfaces:**
- Produces: intentions `voice.next` (« change de voix », « autre voix »), `voice.set` avec `args={"name": <nom replié>}` (« prends la voix de Tom », « mets la voix Siwis », « voix Gilles ») — placées **avant** `_PLAY` pour ne pas partir vers Spotify ; `mode.silent` (« tais-toi », « mode silencieux », « silence ») ; `mode.speak` (« reparle », « tu peux parler », « mode parole »). Fonction `looks_like_command(text: str) -> bool` : vrai si le texte replié commence par un de `mets, met, joue, lance, ouvre, envoie, ecris, note, mute, coupe, monte, baisse, augmente, diminue, ajoute, like, va, deplace, importe, arrete, demande`.

- [ ] **Step 1: Tests** : `parse("Prends la voix de Tom")` → `Intent("voice.set", {"name": "tom"})` ; `parse("change de voix")` → `voice.next` ; `parse("tais-toi")` → `mode.silent` ; `parse("reparle")` → `mode.speak` ; `parse("mets Daft Punk")` reste `spotify.play` ; `looks_like_command("envoie bonjour à")` vrai ; `looks_like_command("qui a gagné la coupe du monde")` faux.
- [ ] **Step 2:** FAIL. **Step 3:** Implémenter. **Step 4:** PASS (tous les tests `test_intent.py`).
- [ ] **Step 5:** Commit `feat: regles vocales pour la voix et le mode silencieux`.

### Task 6: Assistant qui parle, répond et écoute la suite

**Files:**
- Modify: `src/drvocal/app.py` (`Assistant.__init__`, `_on_wake`, `_run_action`, `_on_frame`)
- Test: `tests/test_app.py`

**Interfaces:**
- Consumes: `Speaker.say/set_voice/stop/speaking` (Task 2), `list_voices/resolve_voice/spoken_name` (Task 2), `Prefs` (Task 1), `OllamaBrain.ask`, `Conversation`, `BrainUnavailable` (Task 4), `looks_like_command` (Task 5).
- Produces: `Assistant(..., brain: OllamaBrain | None = None, prefs: Prefs | None = None, voices: dict[str, Path] | None = None, follow_up_s: float = 6.0)` ; méthodes publiques pour l'icône : `set_voice(name: str) -> None`, `set_silent(value: bool) -> None`, `silent: bool`. Les intentions `voice.*` et `mode.*` sont traitées dans `Assistant` (elles ont besoin du `Speaker` et des `Prefs`), pas dans le `Catalogue`.
- Comportement :
  - `_run_action` : si `outcome.speak` et pas silencieux → `await speaker.say(outcome.speak)` **au lieu** du son de succès ; sinon son comme aujourd'hui. Le son d'échec est toujours joué, suivi de la phrase si elle existe et pas silencieux.
  - Texte non reconnu : si `looks_like_command` → son d'échec + « Je n'ai pas compris la commande. » ; sinon, si `brain` est `None` ou silencieux → son d'échec (comportement actuel) ; sinon `brain.ask(text, conversation.history())`, journalisé avec `intent=None` et la réponse, puis `say(réponse)`, `conversation.add`. Si la réponse n'est pas revenue après 2 s, jouer une fois « Je cherche. » (un `asyncio.wait_for` sur une tâche, pas d'annulation de la requête). `BrainUnavailable` → « Je ne peux pas répondre pour l'instant. »
  - Fenêtre de suite : après une réponse parlée du cerveau, `ears.listen(...)` avec `no_speech_timeout_ms = follow_up_s * 1000` ; texte de moins de deux mots ou `None` → retour en veille sans son ; sinon traité comme un nouveau texte (règles d'abord). Une suite peut en ouvrir une autre.
  - Écho : `_on_frame` ignore la détection de réveil tant que `speaker.speaking`, sauf réveil par touche qui appelle `speaker.stop()`.
  - `voice.set` inconnu → « Je ne connais pas cette voix. Voix disponibles : Tom, Siwis… » ; `voice.next` → voix suivante dans l'ordre alphabétique, puis « Voici la voix de Tom. » dite avec la nouvelle voix.
- [ ] **Step 1: Tests** (doublures existantes de `test_app.py` + `Speaker` et `brain` factices) : `test_success_speaks_instead_of_sound` ; `test_silent_plays_sound_only` ; `test_free_question_goes_to_brain` ; `test_command_like_text_skips_brain` ; `test_brain_unavailable_apologizes` ; `test_waiting_cue_after_two_seconds` (cerveau lent factice, horloge asyncio) ; `test_follow_up_answers_without_wake` ; `test_follow_up_one_word_ignored` ; `test_wake_ignored_while_speaking` ; `test_voice_set_persists_in_prefs` ; `test_voice_unknown_lists_voices`.
- [ ] **Step 2:** FAIL. **Step 3:** Implémenter. **Step 4:** PASS (`uv run pytest tests/test_app.py -v`).
- [ ] **Step 5:** Commit `feat: Dr Vocal parle, repond aux questions et ecoute la suite`.

### Task 7: Confirmations parlées des actions

**Files:**
- Modify: `src/drvocal/actions_spotify.py`, `src/drvocal/actions_notes.py` si besoin, `src/drvocal/actions_discord.py` (cas `Outcome(True)` sans phrase)
- Test: `tests/test_spotify.py`, `tests/test_discord.py`

**Interfaces:**
- Consumes: `Outcome(ok, speak)` existant.
- Phrases : lecture d'un titre → « Voici <titre> de <artiste>. » ; artiste/album/playlist → « Voici <nom>. » ; pause → « Pause. » ; reprise → « Je reprends. » ; suivant/précédent → aucune phrase (le son suffit, la musique change) ; volume → « Volume à <n>. » ; DJ → « Voici le DJ. ». Les phrases existantes (« Message envoyé. », etc.) restent.
- [ ] **Step 1: Tests** : un test par phrase ci-dessus sur le client Spotify factice existant (`speak == "Voici Get Lucky de Daft Punk."` etc.).
- [ ] **Step 2:** FAIL. **Step 3:** Implémenter (le nom vient de l'élément Spotify résolu : `hit["name"]`, `track["name"]`, `track["artists"][0]["name"]`). **Step 4:** PASS.
- [ ] **Step 5:** Commit `feat: confirmer les actions Spotify a voix haute`.

### Task 8: Configuration, câblage, icône et documentation

**Files:**
- Modify: `src/drvocal/config.py`, `config.example.toml` (ou le modèle existant), `src/drvocal/__main__.py`, `src/drvocal/tray.py`, `README.md`, `docs/superpowers/specs/2026-11-02-dr-vocal-design.md` (anti-objectifs révisés, renvoi vers la nouvelle conception)
- Test: `tests/test_config.py`, `tests/test_tray.py`, `tests/test_main.py`

**Interfaces:**
- Produces dans `Settings` : `brain_enabled: bool = True`, `brain_model: str = "qwen3.5:9b"`, `brain_url: str = "http://localhost:11434"`, `brain_timeout_s: float = 30.0`, `web_search_enabled: bool = True`, `follow_up_s: float = 6.0`.
- `Tray(..., voices: Callable[[], list[tuple[str, bool]]], on_voice: Callable[[str], None], silent: Callable[[], bool], on_silent: Callable[[bool], None])` : sous-menu « Voix » (une entrée cochée par voix) et case « Mode silencieux ».
- `__main__` : construit `Prefs`, `list_voices(models/piper)`, `Speaker(resolve_voice(...))`, `OllamaWebSearch` si clé présente et `web_search_enabled`, `OllamaBrain` si `brain_enabled` ; préchargement du modèle au démarrage (`/api/chat` vide avec `keep_alive`), en tâche de fond, échec journalisé seulement.
- README : section « Discuter avec Dr Vocal » (installer Ollama, `ollama pull qwen3.5:9b`, `uv run python tools/set_ollama_key.py`, phrases vocales, mode silencieux, ce qui sort sur le réseau) ; retirer « Il ne converse pas librement » et « Il ne parle pas par défaut ».
- [ ] **Step 1: Tests** : valeurs par défaut et lecture TOML ; menu de l'icône contient « Voix » et « Mode silencieux » ; `test_main` construit l'assistant sans clé (recherche désactivée) et sans Ollama joignable.
- [ ] **Step 2:** FAIL. **Step 3:** Implémenter. **Step 4:** `uv run ruff check . ; uv run pyright ; uv run pytest -m "not slow"` → tout vert.
- [ ] **Step 5:** Commit `feat: brancher le cerveau, la voix et le mode silencieux dans l'application`.

### Task 9: Mesure en jeu (manuelle, avec l'utilisateur)

- [ ] Lancer Dr Vocal, puis un jeu. Noter : latence d'une question sans recherche, avec recherche, images par seconde avant / pendant une réponse, mémoire vidéo (`nvidia-smi`).
- [ ] Dérouler les critères de réussite de la conception.
- [ ] Si `qwen3.5:9b` gêne le jeu : essayer un modèle plus petit de la même famille, mettre à jour le défaut `brain_model` et le README. Noter les mesures dans la PR.
