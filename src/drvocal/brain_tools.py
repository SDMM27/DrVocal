"""Catalogue d'actions decrit comme outils Anthropic pour Haiku, et retour vers Intent."""
from __future__ import annotations

from dataclasses import dataclass

from drvocal.intent import Intent
from drvocal.textfold import fold

REFUS_INCONNU = "Je ne sais pas faire ça."
REFUS_INCOMPRIS = "Je n'ai pas compris la demande."


@dataclass(frozen=True)
class Known:
    projects: list[str]
    channels: list[str]
    members: list[str]
    apps: list[str]
    audio_apps: list[str]


def _tool(action: str, description: str, props: dict[str, str | dict] | None = None,
          required: tuple[str, ...] = ()) -> dict:
    properties: dict[str, dict] = {}
    for key, desc in (props or {}).items():
        properties[key] = desc if isinstance(desc, dict) else {"type": "string", "description": desc}
    return {
        "name": action.replace(".", "_"),
        "description": description,
        "input_schema": {"type": "object", "properties": properties, "required": list(required)},
    }


_STEP = {"type": "string", "enum": ["up", "down"], "description": "Monter (up) ou baisser (down) le volume"}
_AMOUNT = "Nombre de points de volume à ajouter ou retirer"
_LEVEL = "Niveau de volume voulu, de 0 à 100"

TOOLS: list[dict] = [
    _tool("spotify.play", "Lancer une musique, un artiste, un album ou une playlist sur Spotify",
          {"query": "Ce qu'il faut jouer"}, ("query",)),
    _tool("spotify.pause", "Mettre la musique en pause"),
    _tool("spotify.resume", "Reprendre la musique après une pause"),
    _tool("spotify.next", "Passer au morceau suivant"),
    _tool("spotify.previous", "Revenir au morceau précédent"),
    _tool("spotify.like", "Ajouter le morceau en cours aux titres aimés"),
    _tool("spotify.dj", "Laisser le DJ Spotify choisir la musique"),
    _tool("spotify.undo", "Annuler la dernière action sur Spotify"),
    _tool("spotify.volume", "Volume de Spotify ou de la musique",
          {"level": _LEVEL, "step": _STEP, "amount": _AMOUNT}),
    _tool("spotify.add_to_playlist", "Ajouter le morceau en cours à une playlist",
          {"playlist": "Nom de la playlist"}, ("playlist",)),
    _tool("discord.mute_self", "Couper ou remettre mon micro sur Discord"),
    _tool("discord.deafen_self", "Me mettre en sourdine ou en sortir sur Discord"),
    _tool("discord.mute_member", "Couper le micro d'une personne sur Discord",
          {"member": "Nom du membre"}, ("member",)),
    _tool("discord.move_self", "Me déplacer dans un autre salon vocal Discord",
          {"channel": "Nom du salon"}, ("channel",)),
    _tool("discord.message", "Envoyer un message dans un salon Discord",
          {"channel": "Nom du salon", "text": "Le message à envoyer"}, ("channel", "text")),
    _tool("claude.prompt", "Lancer une conversation Claude sur un projet de code ou autre",
          {"project": "Nom du projet", "prompt": "La demande de l'utilisateur, mot pour mot"},
          ("project", "prompt")),
    _tool("claude.continue", "Continuer la conversation Claude en cours",
          {"prompt": "La suite de la demande, mot pour mot"}, ("prompt",)),
    _tool("claude.stop", "Arrêter la conversation Claude en cours"),
    _tool("notes.start", "Commencer à prendre des notes"),
    _tool("journal.open", "Ouvrir le journal"),
    _tool("system.app_volume", "Volume d'une autre application : Discord, le jeu, le navigateur",
          {"app": "Nom de l'application", "level": _LEVEL, "step": _STEP, "amount": _AMOUNT,
           "mute": {"type": "string", "enum": ["on", "off"],
                    "description": "Couper (on) ou rétablir (off) le son"}},
          ("app",)),
    _tool("system.open_app", "Ouvrir une application du PC",
          {"app": "Nom de l'application"}, ("app",)),
    _tool("mode.russian", "Passer en mode russe : l'assistant répond en russe pour que l'utilisateur pratique"),
    _tool("mode.french", "Quitter le mode russe et revenir au français"),
]

_SPOTIFY_NAMES = {"spotify", "musique", "la musique"}
_BY_NAME = {t["name"]: t for t in TOOLS}


def context_text(known: Known) -> str:
    lines = []
    for label, names in (
        ("Projets Claude", known.projects),
        ("Salons Discord", known.channels),
        ("Membres Discord", known.members),
        ("Applications", known.apps),
        ("Applications audio", known.audio_apps),
    ):
        if names:
            lines.append(f"{label} : {', '.join(names)}.")
    return "\n".join(lines)


def to_intent(tool_name: str, args: dict, known: Known) -> Intent | str:
    tool = _BY_NAME.get(tool_name)
    if tool is None:
        return REFUS_INCONNU
    action = tool_name.replace("_", ".", 1)  # seul le premier _ devient un point
    allowed = tool["input_schema"]["properties"]
    clean = {
        k: str(v) for k, v in (args or {}).items()
        if k in allowed and v is not None and str(v).strip()
    }
    if any(r not in clean for r in tool["input_schema"]["required"]):
        return REFUS_INCOMPRIS
    if action == "claude.prompt":
        project = clean.get("project", "")
        key = next((p for p in known.projects if fold(p) == fold(project)), None)
        if key is None:
            return f"Je ne trouve pas le projet {project}."
        clean["project"] = key
    if action == "system.app_volume" and "mute" not in clean and fold(clean["app"]) in _SPOTIFY_NAMES:
        # le volume de Spotify reste sur l'API Spotify (le mute n'y a pas d'equivalent)
        return Intent("spotify.volume", {k: v for k, v in clean.items() if k in ("level", "step", "amount")})
    return Intent(action, clean)

