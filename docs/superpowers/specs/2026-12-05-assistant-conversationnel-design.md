# Dr Vocal assistant conversationnel : conception

Date : 2026-12-05. Statut : validé par l'utilisateur le 2026-12-05 (recherche web ajoutée ensuite, à sa demande).

## Intention

Dr Vocal devient un assistant vocal comme Alexa ou Siri, dans n'importe quelle situation, jeu compris :
- il confirme à voix haute ce qu'il fait (« Voici Bohemian Rhapsody ») ;
- il répond aux questions libres (« qui a gagné la coupe du monde en 2014 ? » → « L'Allemagne, un à zéro contre l'Argentine. ») ;
- on peut enchaîner une courte conversation ;
- on choisit sa voix.

Cela revient sur deux anti-objectifs de la conception d'origine (« il ne converse pas librement », « il ne parle pas par défaut »). Le README et la conception d'origine seront mis à jour en conséquence.

## Objectifs

1. **Confirmations parlées** des actions réussies : Spotify (« Voici <titre> », « Pause », « Volume à 40 »), Discord, notes, Claude. Les échecs gardent le son d'échec et ajoutent une phrase courte quand la cause est connue.
2. **Questions libres** : tout texte que `intent.parse` ne reconnaît pas (aujourd'hui « commande non comprise » + son d'échec) part vers un modèle de langage local, et sa réponse est lue par Piper.
3. **Suite de conversation** : après une réponse parlée, Dr Vocal réécoute une fenêtre de quelques secondes sans mot de réveil. Une phrase entendue dans cette fenêtre continue l'échange (« et en 2018 ? »). Le contexte garde les derniers échanges et s'efface après une période d'inactivité.
4. **Choix de la voix** parmi les voix Piper présentes dans `models/piper` : à la voix (« change de voix », « prends la voix de Tom ») et depuis le menu de l'icône de la barre des tâches (`tray.py`). Le choix est persistant entre deux lancements et s'applique sans redémarrage.
5. **Mode silencieux** activable à la voix (« tais-toi », « reparle ») et depuis l'icône : plus aucune phrase parlée, et les questions libres reçoivent seulement le son d'échec. Les sons courts restent.

## Non-objectifs

- Pas de modèle distant (API Claude, abonnement) dans cette version. Le cerveau est un composant isolé pour qu'un autre fournisseur puisse s'ajouter plus tard sans toucher au reste.
- Pas d'actions déclenchées par le modèle de langage : il ne fait que répondre en texte. Seules les règles de `intent.py` exécutent des actions (le catalogue reste fermé, comme aujourd'hui).
  - **Levé par la conception du 2026-12-17** : Claude Haiku choisit désormais une action du catalogue pour les phrases que les règles ne comprennent pas ; le catalogue reste fermé.
- Pas de lecture complète de pages au-delà de ce que renvoie la recherche, pas de mémoire longue entre les sessions.
- Pas de nouvelle voix téléchargée automatiquement.

## Anti-objectifs (échec même si ça marche)

- Une commande connue (Spotify, etc.) qui devient plus lente ou passe par le modèle.
- Le modèle de langage qui fait chuter le jeu de façon nette (images par seconde, saccades) ou qui empêche faster-whisper de tourner.
- De longues réponses : plus de deux phrases en temps normal.
- Dr Vocal qui se met à parler sans avoir été réveillé (hors fenêtre de suite).
- Une panne d'Ollama qui fait planter Dr Vocal : il doit répondre « je ne peux pas répondre pour l'instant » (ou son d'échec en mode silencieux) et continuer.

## Contraintes

- Windows 11, un utilisateur, français.
- Machine : RTX 4060 8 Go. Ollama 0.40 est installé avec `qwen3.5:9b` (6,6 Go), ce qui laisse peu de mémoire vidéo au jeu et à Whisper. C'est le risque principal de cette version (voir Approches).
- Micro partagé avec Discord : les amis entendent les questions ; la voix de Dr Vocal sort par les haut-parleurs ou le casque, pas dans Discord.
- Le modèle reste local (`localhost` vers Ollama). Seules les recherches web sortent, vers ollama.com : quand le modèle en demande une, ou d'office pour une question d'actualité (voir Recherche web).
- Le code existant : `app.py` (boucle de réveil, `_parse`, `_run_action`), `audio/tts.py` (`Speaker`, voix chargée une fois), `config.py` (`tts_voice`), `tray.py` (icône, encore non commitée sur `fix/faux-reveils`).

## Approches considérées

1. **Claude par API (Haiku)** : 1 à 2 s de réponse, bonne culture générale, quelques centimes par jour, clé API nécessaire.
2. **Claude via l'abonnement (`claude -p`)** : sans coût, mais 4 à 8 s par question et consomme les limites Pro.
3. **Modèle local via Ollama** : gratuit, privé, hors ligne ; partage la carte graphique avec le jeu, culture moindre, pas d'actualité récente.

**Choix de l'utilisateur : modèle local (3), à titre de test.** Le cerveau est isolé derrière une interface simple pour pouvoir passer à l'option 1 si le test déçoit (lenteur, qualité, impact sur le jeu).

## Décisions

- **Routage** : règles d'abord, modèle seulement si `parse` renvoie `None`. Inchangé pour les commandes.
- **Cerveau** : un module `brain.py` avec une interface `async ask(question, history) -> str`, implémenté par un client Ollama HTTP (`/api/chat`, sans dépendance nouvelle si possible : `urllib` ou `httpx` déjà présent). Réglages dans `config.toml` : `brain_enabled`, `brain_model` (défaut `qwen3.5:9b`), `brain_url` (défaut `http://localhost:11434`), délai maximal.
- **Prompt système** : français, réponses d'une ou deux phrases faites pour être lues à voix haute (pas de listes, pas de markdown, nombres écrits pour l'oral), « je ne sais pas » plutôt qu'inventer. Désactiver le mode « réflexion » du modèle s'il en a un, pour la latence.
- **Voix** : le `Speaker` doit pouvoir changer de fichier de voix à chaud. La liste des voix vient des fichiers `*.onnx` de `models/piper` ; leur nom parlé dérive du fichier (`fr_FR-tom-medium` → « Tom »).
- **Persistance des choix** (voix, mode silencieux) : dans le stockage existant (`storage.py`) ou un petit fichier d'état, pas en réécrivant `config.toml`.
- **Journal** : les questions libres et les réponses vont dans le journal existant (`journal.py`), comme les commandes.

## Recherche web

Le modèle local est modeste et ne connaît rien de récent : il peut faire une recherche web pour être plus précis.

- **Moteur choisi par l'utilisateur : la recherche web d'Ollama** (`POST https://ollama.com/api/web_search`, en-tête `Authorization: Bearer <clé>`, corps `{"query", "max_results"}`, réponse : titre, url, contenu par résultat). Écartés : DuckDuckGo via `ddgs` (gratuit, sans clé, mais non officiel et fragile) et Brave Search (clé et carte bancaire).
- **Clé** : compte ollama.com de l'utilisateur, clé rangée avec les autres secrets (`secrets_store.py`), jamais dans `config.toml` ni dans le journal. Sans clé, la recherche est désactivée et le modèle répond seul.
- **Déclenchement d'office (révisé le 2026-12-05, accord de l'utilisateur)** : mesuré sur `qwen3.5:9b`, le modèle n'appelle l'outil que deux fois sur cinq pour un score récent et invente le reste du temps. Une question qui contient un mot d'actualité (hier, aujourd'hui, demain, dernier, récent, actuel, score, résultat, classement, match, joue, météo, température, prix, coûte, cours, actualité…) est donc cherchée avant d'interroger le modèle, et une réponse qui annonce une vérification sans la faire (« je vais vérifier ») est relancée après une recherche. Conséquence acceptée : certaines questions sans rapport avec l'actualité (« le dernier roi de France ») partent aussi vers ollama.com.
- **Déclenchement par le modèle** : pour le reste, c'est le modèle qui décide, par appel d'outil (`tools` de `/api/chat`, un outil `recherche_web(requete)`). Le prompt système l'oriente : chercher pour l'actualité, les résultats récents, la météo, les prix, ou quand il n'est pas sûr ; répondre seul sinon. Au plus une ou deux recherches par question.
- **Fournisseur interchangeable** : la recherche est un composant à part, pour pouvoir passer à un autre moteur sans toucher au cerveau.
- **Limites et pannes** : délai maximal ; en cas d'erreur ou de quota atteint, le modèle répond sans recherche et le dit (« sans pouvoir vérifier, … »).
- **Latence** : une question avec recherche prend plus longtemps (recherche puis second passage du modèle). Un son court ou une phrase (« je cherche ») signale l'attente si elle dépasse environ deux secondes, sauf en mode silencieux.
- **Journal** : les requêtes de recherche envoyées figurent dans le journal, pour que l'utilisateur voie ce qui est sorti.

## Décisions complémentaires (après relecture ; choix de l'assistant, à corriger si besoin)

- **Écho** : le micro est ignoré pendant que Dr Vocal parle ; la fenêtre de suite démarre à la fin de la lecture. Pas d'interruption de la voix en cours (« barge-in ») dans cette version : les réponses sont courtes. Un nouveau réveil (mot ou touche) pendant la lecture coupe la voix.
- **Filtre de la fenêtre de suite** : on accepte une phrase si Silero détecte de la parole et si la transcription fait au moins deux mots ; sinon retour en veille sans son. Pas d'appel au modèle pour juger si la phrase est adressée à Dr Vocal (trop lent). Le risque de répondre à une conversation Discord est accepté pour le test et sera noté.
- **Commandes mal entendues** : si le texte non reconnu commence par un verbe de commande du catalogue (mets, joue, lance, envoie, écris, note, mute, coupe, monte, baisse…), pas de modèle : son d'échec + « je n'ai pas compris la commande ». Le reste va au modèle.
- **Confirmations** : `Outcome.speak` existe déjà ; chaque gestionnaire le remplit (Spotify connaît le titre résolu). La phrase parlée remplace le son de succès ; en mode silencieux, le son de succès revient.
- **Mode silencieux** : coupe toutes les phrases (confirmations, réponses, excuses) ; les sons courts restent ; les questions libres ne partent pas au modèle.
- **Mémoire vidéo** : le plan comporte une étape de mesure en jeu (latence, images par seconde, `nvidia-smi`). Si `qwen3.5:9b` gêne le jeu, le défaut devient un modèle plus petit de la même famille (choisi d'après la mesure), le cerveau restant activé.

## Laissé au constructeur

- Durée exacte de la fenêtre de suite (proposition : 6 s) et du contexte (proposition : 5 échanges, effacés après 2 min).
- Gestion de la mémoire vidéo d'Ollama (`keep_alive`, déchargement après inactivité, préchargement au démarrage) : mesurer et choisir. Documenter dans le README l'option d'un modèle plus petit si le jeu en souffre.
- Texte exact des confirmations par action.
- Formulations vocales exactes pour la voix et le mode silencieux, dans le style des règles actuelles de `intent.py`.
- Si la fenêtre de suite entend du bruit ou une conversation Discord sans rapport, l'ignorer sans son d'échec (comme un faux réveil).

## Critères de réussite (test manuel)

- « Mets Daft Punk » → musique + « Voici Daft Punk », sans délai supplémentaire perceptible.
- « Qui a gagné la coupe du monde 2014 ? » → réponse juste, parlée, en quelques secondes ; puis « et en 2018 ? » sans mot de réveil → « La France ».
- « Prends la voix de Tom » → la phrase suivante est dite avec cette voix, et elle reste après un redémarrage.
- Ollama arrêté → phrase d'excuse, Dr Vocal continue.
- « Qui a gagné le dernier match du PSG ? » → recherche web, réponse juste ; clé absente ou invalide → réponse sans recherche, signalée.
- En jeu, mesure de la latence et de l'effet sur les images par seconde, notée dans la PR.
