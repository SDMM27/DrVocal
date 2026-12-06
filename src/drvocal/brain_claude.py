"""Questions libres : Claude via l'API Anthropic, avec la recherche web du serveur d'Anthropic."""
import logging
from collections.abc import Callable
from datetime import date
from typing import Any

import anthropic

from drvocal.brain import UNVERIFIED, BrainUnavailable, clean, french_date, needs_search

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
    "titre. Nous sommes le {today}."
)
SEARCH_TOOL = {"type": "web_search_20250305", "name": "web_search", "max_uses": 2,
               "user_location": {"type": "approximate", "country": "FR", "timezone": "Europe/Paris"}}
SEARCH_HINT = {"role": "system", "content": "Cette question porte sur l'actualité : utilise web_search avant de répondre."}


class ClaudeBrain:
    def __init__(self, client: Any, model: str = DEFAULT_MODEL, web_search: bool = True,
                 on_search: Callable[[str], None] | None = None) -> None:
        self._client = client
        self._model = model
        self._web_search = web_search
        self._on_search = on_search

    async def _create(self, messages: list[dict]) -> Any:
        kwargs: dict = {"model": self._model, "max_tokens": MAX_TOKENS, "output_config": {"effort": "low"},
                        "system": SYSTEM_PROMPT.format(today=french_date(date.today())), "messages": messages}
        if self._web_search:
            kwargs["tools"] = [SEARCH_TOOL]
        try:
            return await self._client.messages.create(**kwargs)
        except anthropic.APIError as exc:  # connexion, delai, cle refusee, quota, serveur
            raise BrainUnavailable(str(exc)) from exc

    async def ask(self, question: str, history: list[dict]) -> str:
        messages: list[dict] = [*history, {"role": "user", "content": question}]
        if self._web_search and needs_search(question):
            messages.append(SEARCH_HINT)
        unverified = False
        pauses = 0
        while True:
            response = await self._create(messages)
            for block in response.content:
                if block.type == "server_tool_use" and block.name == "web_search":
                    if self._on_search is not None:
                        self._on_search(str((block.input or {}).get("query", "")))
                elif block.type == "web_search_tool_result" and not isinstance(block.content, list):
                    unverified = True  # objet d'erreur (web_search_tool_result_error) au lieu des resultats
            if response.stop_reason == "pause_turn" and pauses < MAX_PAUSES:
                pauses += 1
                messages = [*messages, {"role": "assistant", "content": response.content}]
                continue
            break
        if response.stop_reason == "refusal":
            raise BrainUnavailable("reponse refusee")
        answer = clean("".join(b.text for b in response.content if b.type == "text"))
        if not answer:
            raise BrainUnavailable("reponse vide")
        if unverified:
            answer = UNVERIFIED + answer[:1].lower() + answer[1:]
        return answer
