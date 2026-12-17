# Russe et traductions — conception

Date : 2026-12-17. Statut : validé par l'utilisateur le 2026-12-17.

## Intention

L'utilisateur parle russe à un niveau avancé. Il veut :

1. **pratiquer** : tenir une vraie conversation en russe avec Dr Vocal ;
2. **traduire** : « comment on dit … en russe ? » depuis le français, et l'inverse pendant la pratique.

Réussite : il dit « parlons russe », puis converse naturellement en russe, et revient au français d'une phrase. Ses commandes françaises restent aussi fiables qu'aujourd'hui en dehors du mode.

## Buts, non-buts, anti-buts

- **Buts** :
  - un mode russe activé et coupé à la voix ;
  - en mode russe, Whisper écoute en russe, Haiku répond en russe et une voix russe native lit ;
  - les mots russes d'une réponse française (traduction) sont prononcés par une voix russe.
- **Non-buts** :
  - détecter la langue phrase par phrase (approche B écartée) ;
  - une voix russe hors ligne (Piper) ;
  - corriger les fautes sans demande ;
  - d'autres langues que le russe.
- **Anti-buts** : une commande française mal comprise hors du mode russe, et un mode russe qui s'active tout seul.

## Approches

- **A — mode russe explicite (choisie par l'utilisateur)** : fiable, le français reste intact. Coût : en mode russe, une commande dite en français n'est pas comprise.
- **B — détection de langue par phrase** : la plus fluide, mais Whisper se trompe sur les phrases courtes (« pause », « suivant ») et ces erreurs déclencheraient des commandes de travers.
- **C — français par défaut, bascule seulement si la détection est très sûre** : plus souple que A, mais plus complexe et plus long à régler.

## Constats mesurés (17/12, machine de l'utilisateur, RTX 4060)

- **Whisper `small`, `language="ru"`** : sur 5 phrases russes lues par une voix Microsoft, 4 sont transcrites sans faute et la cinquième a une seule terminaison fausse. Environ 0,3 s par phrase. On garde donc le modèle actuel, et aucun téléchargement n'est nécessaire. C'est une voix de synthèse et une vraie voix sera moins nette, mais rien n'indique un modèle trop faible.
- **Voix en ligne** :
  - `fr-FR-VivienneMultilingualNeural` ne renvoie **aucun son** pour un texte cyrillique.
  - `ru-RU-SvetlanaNeural` et `ru-RU-DmitryNeural` fonctionnent.
  - Une traduction lue par la voix française actuelle serait donc muette ou fausse : il faut changer de voix sur le cyrillique.

## Conception

### Entrer et sortir du mode

- **Entrée**, règle française dans `intent.py` (action `mode.russian`) : « parlons russe », « parle-moi en russe », « mode russe », « passe en russe », « on parle russe ». Haiku a aussi l'outil, pour les autres tournures.
- **Ordre des règles** : les règles d'entrée passent avant les règles de musique, pour que « passe en russe » ne parte pas vers Spotify.
- **Refus** : sans Haiku (désactivé, sans clé) ou sans réseau, l'entrée est refusée en français : « Le mode russe a besoin d'internet. » *Mon choix.*
- **Sortie** (action `mode.french`) :
  - règles explicites sur le texte russe transcrit : « давай по-французски », « говори по-французски », « хватит по-русски », « выйди из русского режима », « французский режим ». « стоп » seul ne fait **pas** sortir du mode (voir les commandes réflexes ci-dessous). *Mon choix.*
  - une phrase française transcrite en alphabet latin : « on arrête le russe », « reparle français », « mode français » ;
  - Haiku a aussi l'outil.
- **Confirmation dite** : à l'entrée « Давай поговорим по-русски. » (voix russe), à la sortie « On repasse en français. » (voix française).
- **Persistance** : le mode dure jusqu'à la sortie ou au redémarrage de Dr Vocal. Il n'est pas enregistré dans les préférences, pour que Dr Vocal redémarre toujours en français. *Mon choix.*

### Pendant le mode russe

- **Écoute** : `transcribe` reçoit la langue courante (`"fr"` ou `"ru"`) au lieu du `"fr"` codé en dur. Le vocabulaire français (noms de projets, salons) n'est pas envoyé en mode russe.
- **Réveil et suite** : la phrase de réveil reste la même, et sa vérification reste en français (comme le préchauffage du modèle). La fenêtre de suite reste ouverte après chaque réponse, comme aujourd'hui, donc la conversation s'enchaîne sans redire le mot de réveil. Seule la transcription des phrases passe en russe.
- **Règles** : les règles françaises passent toujours en premier. Elles ne reconnaissent pas le cyrillique.
- **Commandes réflexes en russe** : des règles locales, sans Haiku ni réseau, envoient « стоп » et « тихо » (arrêter de parler), « пауза », « дальше » / « следующий » et « отмена » vers les mêmes actions que leurs équivalents français. *Mon choix.* Le reste part vers Haiku.
- **Haiku** : un ajout au prompt système. « Mode russe : l'utilisateur pratique le russe à un niveau avancé. Réponds uniquement en russe naturel, une à trois phrases. Ne corrige pas ses fautes sauf s'il le demande. Si une phrase demande une action, utilise l'outil. » L'historique de conversation est gardé.
- **Commandes** : une commande dite en russe (« сделай громче », « поставь музыку ») est traduite en action par Haiku, avec les mêmes outils et les mêmes garde-fous que le chantier précédent.
- **Voix** : toute la réponse est lue par une voix russe. Svetlana si la voix française choisie est féminine (Vivienne, Denise ou toute voix Piper), Dmitri si elle est masculine (Rémy, Henri). Les voix russes ne sont pas ajoutées au choix des voix ni à l'aperçu. Leur cache disque fonctionne comme celui des autres voix en ligne. *Mon choix.*
- **Affichage** : rien n'est ajouté à l'écran ni au journal dans ce chantier. *Mon choix.*
- **Sans internet** : Haiku et la voix russe ont besoin du réseau. Sans réseau, c'est le comportement actuel quand Haiku est injoignable, avec la voix française de secours. Pas de voix Piper russe.

### Traductions, hors du mode russe

- Aucune règle n'est ajoutée : « comment on dit … en russe ? » va déjà vers Haiku.
- Le prompt reçoit une phrase de plus : « Pour une traduction en russe, écris le russe en cyrillique. »
- **Lecture mixte** : elle s'applique à toute réponse, pas seulement aux traductions. Le texte à dire est découpé en segments cyrilliques et non cyrilliques. Un segment cyrillique commence à la première lettre cyrillique. La ponctuation, les espaces et les chiffres restent avec le segment qui les précède. Les segments cyrilliques sont lus par la voix russe, le reste par la voix française courante, dans l'ordre et sans pause ajoutée. Cela ne vaut que pour les voix en ligne. Avec Piper, le cyrillique est lu tel quel, en comptant sur la voix de secours.
- **Sens inverse** (russe vers français) : en mode russe, « как сказать по-французски … ? ». Haiku répond en russe avec le mot français, et la lecture mixte lit le mot français avec la voix française.

## Ce qui reste au constructeur

- Les noms exacts (état de langue dans `Assistant`, paramètre de `transcribe`), le découpage du texte par alphabet et la place des règles.
- Les tests : règles d'entrée et de sortie, langue passée à Whisper, prompt en mode russe, choix de la voix russe, découpage mixte, confirmations.
