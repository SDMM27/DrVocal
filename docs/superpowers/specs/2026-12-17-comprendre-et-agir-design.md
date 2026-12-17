# Dr Vocal comprend les phrases libres et agit : conception

Date : 2026-12-17. Statut : validé par l'utilisateur le 2026-12-17.

## Intention

L'utilisateur veut un assistant « comme Jarvis » : il parle normalement, Dr Vocal comprend et exécute, sans formule imposée ni reformulation. Aujourd'hui, une phrase hors des règles regex de `intent.py` reçoit au mieux « dites « mets » suivi du titre ». Le journal des commandes le montre : « Tu peux monter le volume de 5 », « Ajoute 5 au volume », « Mais le volume à 47 » échouent alors que l'action existe.

Ce que l'utilisateur veut pouvoir faire à la voix :
- régler le volume de Spotify **et d'autres applications** (Discord, le jeu, le navigateur…) ;
- Discord : se mettre en sourdine, couper son micro, couper le micro de quelqu'un (existe déjà) ;
- lancer une conversation Claude sur un projet de code ou autre (existe déjà : `claude.prompt`) ;
- ouvrir des applications ;
- poser des questions d'actualité ou qui demandent internet (existe déjà : Haiku avec `web_search`).

## Objectifs

1. **Phrases libres comprises** : quand les règles ne reconnaissent pas la phrase, Claude Haiku choisit une action du catalogue et ses paramètres (appel d'outil). Si aucune action ne convient, il répond à la question comme aujourd'hui (recherche web comprise).
2. **Volume par application** : nouvelle action `system.app_volume` (application, niveau absolu ou pas relatif, ou muet). « Monte Discord de 10 », « baisse le jeu », « coupe le son de Chrome ».
3. **Ouvrir une application** : nouvelle action `system.open_app` (nom parlé). « Ouvre Steam », « lance Discord ».
4. Ces deux actions reçoivent aussi des règles regex pour les tournures les plus courantes, afin de rester instantanées.

## Non-objectifs

- Pas de commande libre sur le PC (PowerShell, fichiers, éteindre, fermer des applications) : Haiku ne peut appeler que les actions du catalogue fermé (`actions.py`).
- Pas de parole et traduction en russe dans cette version : projet suivant (Whisper multilingue, voix Piper russe).
- Pas de nouvelle action Discord ou Spotify au-delà de l'existant.
- Pas de confirmation demandée avant une action (souhait « sans que j'aie à faire quoi que ce soit »).

## Anti-objectifs (échec même si ça marche)

- Une commande déjà reconnue par les règles qui devient plus lente ou passe par Haiku.
- Haiku qui déclenche une action sur une phrase qui n'en demandait pas (conversation Discord entendue dans la fenêtre de suite, question).
- Une action lancée avec des paramètres inventés (salon, membre, projet qui n'existent pas) sans que l'utilisateur l'entende.
- Une panne d'API qui bloque Dr Vocal : son d'échec + phrase courte, puis il continue.

## Contraintes

- Windows 11, français, un utilisateur. Cerveau : Claude Haiku via API (`brain_claude.py`, `claude-haiku-5-5`), choisi contre Ollama le 2026-12-06 (saccades en jeu). Le fournisseur Ollama reste présent mais n'apprend pas le choix d'actions dans cette version (il garde le comportement actuel : réponse texte seulement).
- Haiku ne voit que le texte transcrit (Whisper `small`, français) : les erreurs de transcription (« Mais » pour « Mets ») font partie de ce qu'il doit rattraper.
- Latence ajoutée acceptée : environ une seconde, uniquement sur les phrases non reconnues par les règles.

## Approches considérées

1. **Règles d'abord, Haiku en renfort avec les actions comme outils** — retenue par l'utilisateur. Instantané pour les commandes connues, rattrape le reste, catalogue fermé conservé.
2. **Haiku pour tout** : plus simple et uniforme, mais +1 s et un appel payant sur chaque commande, et plus rien sans internet. Écartée.
3. **Enrichir les règles à la main** : gratuit et instantané, mais c'est la méthode actuelle et elle ne rattrape jamais toutes les tournures. Écartée (sauf pour les tournures les plus fréquentes des deux nouvelles actions).

## Décisions

- **Routage** (`app.py`, `_handle` / `_answer`) : `parse` d'abord, inchangé. Si `None`, la phrase part vers le cerveau, **y compris quand `looks_like_command` est vrai** (aujourd'hui ces phrases sont refusées d'office : c'est précisément elles qu'il faut rattraper). Mode silencieux : le cerveau est appelé quand même pour les actions, mais aucune réponse parlée.
- **Interface du cerveau** : `ask` peut renvoyer soit un texte, soit une `Intent`. L'`Intent` passe par `Catalogue.run`, exactement comme une commande reconnue par les règles (même journal, mêmes sons, même confirmation parlée). Le nom d'action renvoyé est vérifié contre `ACTION_NAMES` ; hors catalogue → traité comme non compris.
- **Outils déclarés à Haiku** : un outil par action utile en langage naturel (Spotify lecture/pause/suivant/volume/like/ajout playlist, Discord sourdine/micro/membre/message/salon, Claude prompt/continue/stop, notes, journal, volume d'application, ouvrir une application), avec un schéma de paramètres simple. Les listes connues sont données en contexte pour éviter les inventions : noms des salons et membres Discord connus, projets Claude (`projects.py`), applications ouvrables, applications qui jouent du son au moment de la demande. Plus `web_search` comme aujourd'hui.
- **Choix du modèle face au doute** : le prompt système demande de n'appeler une action que si la phrase est clairement une demande ; sinon répondre. Dans la fenêtre de suite (phrase entendue sans mot de réveil), un appel d'action n'est accepté que si la phrase s'adresse visiblement à Dr Vocal — à défaut, on ignore sans son (même règle qu'aujourd'hui pour les commandes non comprises en suite).
- **Volume par application** : API Core Audio de Windows (sessions audio par processus), via `pycaw` (nouvelle dépendance, Windows seulement). Correspondance nom parlé → processus par un petit dictionnaire (« le jeu » = la session audio active qui n'est ni Discord, ni Spotify, ni le navigateur ; « Discord » = `Discord.exe`…), puis recherche floue sur le nom d'exécutable et le nom affiché. Spotify : continue de passer par l'API Spotify (`spotify.volume`) quand l'utilisateur dit « Spotify » ou « la musique ».
- **Ouvrir une application** : index des raccourcis du menu Démarrer (`%ProgramData%` et `%AppData%\Microsoft\Windows\Start Menu\Programs`, fichiers `.lnk`), construit au lancement et rafraîchi périodiquement ; recherche floue sur le nom ; lancement par `os.startfile`. Ne lance que ce qui figure dans l'index (pas de chemin ou commande arbitraire).
- **Confirmation parlée** : chaque action lancée par Haiku est annoncée en une courte phrase (« Discord à 40 % », « J'ouvre Steam », « Je lance Claude sur DrVocal »), pour que l'utilisateur entende ce qui a été compris.
- **Journal** : les phrases routées par Haiku sont marquées comme telles (champ en plus dans `commands.jsonl`), pour mesurer ce que les règles ratent et ajouter des règles aux tournures fréquentes.

## Décisions après relecture (choix de l'assistant, à corriger si besoin)

- **Paramètres validés en dur** : un salon, un membre, un projet ou une application absent des listes connues (après recherche floue) n'est pas exécuté ; Dr Vocal dit « je ne trouve pas <nom> ». La confirmation parlée ne suffit pas seule.
- **Fenêtre de suite** : Haiku reçoit l'indication que la phrase a été entendue sans mot de réveil, avec l'historique de l'échange. Il n'appelle une action que pour un impératif clairement adressé à Dr Vocal dans la continuité de l'échange (« monte encore de 5 ») ; sinon il ne fait rien et Dr Vocal se tait (pas de son d'échec). Le risque résiduel (conversation Discord) est accepté et mesuré via le journal.
- **Mode silencieux** : les sons de succès et d'échec restent, les phrases parlées (confirmations comprises) sont supprimées. API injoignable : son d'échec seul.
- **Appel à Haiku** : un seul appel (plus les reprises `pause_turn` existantes). Les outils d'action et `web_search` sont déclarés ensemble. Si la réponse contient un appel d'action, la première action est exécutée et le texte éventuel est ignoré ; plusieurs actions dans une phrase (« coupe mon micro et mets du Daft Punk ») : on exécute dans l'ordre, au plus trois. Pas d'aller-retour `tool_result` : le résultat de l'action est annoncé par Dr Vocal, pas par Haiku.

- **Pas de confirmation** (décision de l'utilisateur, 2026-12-17) : même `claude.prompt`, `discord.message` et `discord.mute_member` choisis par Haiku partent sans « oui » préalable. Risque accepté : une phrase mal comprise s'exécute ; la confirmation parlée et la validation des noms le limitent.

## Laissé au constructeur

- Le format exact du retour de `ask` (union, petit objet résultat).
- La liste précise des alias d'applications et le seuil de la recherche floue.
- Les mots exacts des confirmations parlées.
- Le découpage en tâches et en PR.
