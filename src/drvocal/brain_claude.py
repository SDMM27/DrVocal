"""Questions libres : Claude via l'API Anthropic, avec la recherche web du serveur d'Anthropic."""
import logging
from collections.abc import Callable
from datetime import date
from typing import Any

import anthropic

from drvocal.brain import IGNORED, UNVERIFIED, BrainReply, BrainUnavailable, clean, french_date, needs_search
from drvocal.brain_tools import TOOLS, Known, context_text, to_intent
from drvocal.intent import Intent

log = logging.getLogger(__name__)

DEFAULT_MODEL = "claude-haiku-5-5"
MAX_TOKENS = 1024
MAX_PAUSES = 2
SYSTEM_PROMPT = (
    "Tu es Dr Vocal, un assistant vocal français. Réponds en une ou deux phrases courtes, faites pour être lues "
    "à voix haute : pas de listes, pas de mise en forme, pas d'émojis. Si la question porte sur l'actualité, un "
    "résultat récent, la météo, un prix ou un fait dont tu n'es pas sûr, utilise l'outil web_search. Si tu ne "
    "sais pas, dis-le simplement plutôt que d'inventer. Dr Vocal exécute lui-même les commandes (musique, "
    "Discord, notes) : ne dis jamais que tu ne peux pas lancer de la musique. Si l'utilisateur semble demander "
    "une commande, réponds brièvement que la commande n'a pas été comprise et propose de dire « mets » suivi du "
    "titre. Pour une traduction en russe, écris le russe en cyrillique. Nous sommes le {today}."
)
ACTION_PROMPT = (
    "Tu es Dr Vocal, un assistant vocal français. Réponds en une ou deux phrases courtes, faites pour être lues "
    "à voix haute : pas de listes, pas de mise en forme, pas d'émojis. Si la question porte sur l'actualité, un "
    "résultat récent, la météo, un prix ou un fait dont tu n'es pas sûr, utilise l'outil web_search. Si tu ne "
    "sais pas, dis-le simplement plutôt que d'inventer. Dr Vocal exécute lui-même les commandes (musique, "
    "Discord, notes, volume, applications) grâce à des outils : appelle un outil seulement si la phrase demande "
    "clairement une action. Si plusieurs actions sont demandées, fais plusieurs appels. "
    "Pour une traduction en russe, écris le russe en cyrillique. Nous sommes le {today}."
)
FOLLOW_UP_PROMPT = (
    "Cette phrase a été entendue sans mot de réveil. N'appelle un outil que si c'est un ordre adressé à Dr Vocal "
    "dans la suite de l'échange. Si la phrase ne lui est pas adressée, réponds exactement <ignorer>."
)
RUSSIAN_PROMPT = (
    "Mode russe : tu es un partenaire de conversation pour l'utilisateur, qui pratique le russe à un niveau "
    "avancé. Converse naturellement, comme dans une vraie discussion : réagis à ce qu'il dit, relance parfois "
    "avec une question. Par défaut, réponds en russe naturel, en cyrillique, en une à trois phrases. Si "
    "l'utilisateur te parle en français, ou demande une explication, une traduction ou le sens d'un mot, "
    "réponds en français en citant les mots russes en cyrillique, puis reprends le russe au tour suivant. "
    "Une phrase est soit en russe, soit en français : ne mélange pas les deux langues dans une même phrase, "
    "sauf pour citer un mot. Ne corrige pas ses fautes sauf s'il le demande. Si une phrase demande une "
    "action, utilise l'outil."
)
IGNORE_MARK = "<ignorer>"
MAX_ACTIONS = 3
SEARCH_TOOL = {"type": "web_search_20250305", "name": "web_search", "max_uses": 2,
               "user_location": {"type": "approximate", "country": "FR", "timezone": "Europe/Paris"}}
SEARCH_HINT = {"role": "system", "content": "Cette question porte sur l'actualité : utilise web_search avant de répondre."}


class ClaudeBrain:
    def __init__(self, client: Any, model: str = DEFAULT_MODEL, web_search: bool = True,
                 on_search: Callable[[str], None] | None = None,
                 known: Callable[[], Known] | None = None) -> None:
        self._known = known
        self._client = client
        self._model = model
        self._web_search = web_search
        self._on_search = on_search
        self.russian = False  # positionne par l'assistant selon le mode russe

    @property
    def acts(self) -> bool:
        """Vrai quand Claude peut declencher des actions (catalogue d'outils fourni)."""
        return self._known is not None

    def _system(self, known: Known | None, follow_up: bool) -> str:
        if known is None:
            parts = [SYSTEM_PROMPT.format(today=french_date(date.today()))]
        else:
            parts = [ACTION_PROMPT.format(today=french_date(date.today())), context_text(known)]
            if follow_up:
                parts.append(FOLLOW_UP_PROMPT)
        if self.russian:
            parts.append(RUSSIAN_PROMPT)
        return "\n".join(p for p in parts if p)

    async def _create(self, messages: list[dict], known: Known | None = None, follow_up: bool = False) -> Any:
        kwargs: dict = {"model": self._model, "max_tokens": MAX_TOKENS, "output_config": {"effort": "low"},
                        "system": self._system(known, follow_up), "messages": messages}
        tools = [*([SEARCH_TOOL] if self._web_search else []), *(TOOLS if known is not None else [])]
        if tools:
            kwargs["tools"] = tools
        try:
            return await self._client.messages.create(**kwargs)
        except anthropic.APIError as exc:  # connexion, delai, cle refusee, quota, serveur
            raise BrainUnavailable(str(exc)) from exc

    async def ask(self, question: str, history: list[dict], follow_up: bool = False) -> BrainReply:
        known = self._known() if self._known is not None else None
        messages: list[dict] = [*history, {"role": "user", "content": question}]
        if self._web_search and needs_search(question):
            messages.append(SEARCH_HINT)
        unverified = False
        searched = False
        pauses = 0
        while True:
            response = await self._create(messages, known, follow_up)
            for block in response.content:
                if block.type in ("server_tool_use", "web_search_tool_result"):
                    searched = True
                if block.type == "server_tool_use" and block.name == "web_search":
                    if self._on_search is not None:
                        self._on_search(str((block.input or {}).get("query", "")))
                elif block.type == "web_search_tool_result" and not isinstance(block.content, list):
                    unverified = True  # objet d'erreur (web_search_tool_result_error) au lieu des resultats
            has_call = known is not None and any(b.type == "tool_use" for b in response.content)
            if response.stop_reason == "pause_turn" and pauses < MAX_PAUSES and not has_call:
                pauses += 1
                messages = [*messages, {"role": "assistant", "content": response.content}]
                continue
            break
        if response.stop_reason == "refusal":
            raise BrainUnavailable("reponse refusee")
        calls = [b for b in response.content if b.type == "tool_use"]
        if calls and searched:  # pages web non fiables : aucune action decidee apres une recherche
            log.warning("actions ignorees apres une recherche web")
            calls = []
        if calls and known is not None:
            return self._actions(calls[:MAX_ACTIONS], known, follow_up)
        answer = clean("".join(b.text for b in response.content if b.type == "text"))
        if not answer:
            raise BrainUnavailable("reponse vide")
        if follow_up and IGNORE_MARK in answer.lower():
            return IGNORED
        if unverified:
            answer = UNVERIFIED + answer[:1].lower() + answer[1:]
        return BrainReply(text=answer)

    @staticmethod
    def _actions(calls: list, known: Known, follow_up: bool = False) -> BrainReply:
        """Appels d'outils -> intents valides, dans l'ordre ; les refus sont dits a voix haute."""
        intents: list[Intent] = []
        refusals: list[str] = []
        for call in calls:
            result = to_intent(call.name, dict(call.input or {}), known)
            if isinstance(result, str):
                refusals.append(result)
            else:
                intents.append(result)
        if not intents and follow_up:
            return IGNORED  # du bruit apres la reponse reste silencieux
        return BrainReply(text=" ".join(refusals) or None, intents=tuple(intents))
