"""Questions libres : modele de langage local (Ollama), avec recherche web facultative par appel d'outil."""
import asyncio
import json
import logging
import re
import time
import urllib.request
from collections.abc import Awaitable, Callable
from datetime import date

from drvocal.websearch import OllamaWebSearch, SearchResult, WebSearchError

log = logging.getLogger(__name__)

Chat = Callable[[dict], Awaitable[dict]]

TOOL_NAME = "recherche_web"
UNVERIFIED = "Sans pouvoir vérifier, "
SYSTEM_PROMPT = (
    "Tu es Dr Vocal, un assistant vocal français. Réponds en une ou deux phrases courtes, faites pour être lues "
    "à voix haute : pas de listes, pas de mise en forme, pas d'émojis. Si la question porte sur l'actualité, un "
    "résultat récent, la météo, un prix ou un fait dont tu n'es pas sûr, utilise l'outil recherche_web. Si tu ne "
    "sais pas, dis-le simplement. Nous sommes le {today}."
)
TOOL = {
    "type": "function",
    "function": {
        "name": TOOL_NAME,
        "description": "Cherche sur internet des informations récentes ou à vérifier.",
        "parameters": {
            "type": "object",
            "properties": {"requete": {"type": "string", "description": "La recherche à faire, en quelques mots."}},
            "required": ["requete"],
        },
    },
}
_MONTHS = ("janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre",
           "novembre", "décembre")
_MARKUP = re.compile(r"[*_#`]+|^\s*(?:[-•]|\d+[.)])\s+", re.MULTILINE)


class BrainUnavailable(Exception):
    pass


def french_date(day: date) -> str:
    return f"{'1er' if day.day == 1 else day.day} {_MONTHS[day.month - 1]} {day.year}"


def clean(text: str) -> str:
    return " ".join(_MARKUP.sub("", text).split())


class Conversation:
    """Derniers echanges, oublies apres une periode sans question."""

    def __init__(self, max_turns: int = 5, idle_s: float = 120.0, clock: Callable[[], float] = time.monotonic) -> None:
        self._max = max_turns
        self._idle = idle_s
        self._clock = clock
        self._turns: list[tuple[str, str]] = []
        self._last = 0.0

    def history(self) -> list[dict]:
        if self._turns and self._clock() - self._last > self._idle:
            self._turns.clear()
        out: list[dict] = []
        for question, answer in self._turns:
            out += [{"role": "user", "content": question}, {"role": "assistant", "content": answer}]
        return out

    def add(self, question: str, answer: str) -> None:
        self.history()  # purge un contexte perime avant d'ajouter
        self._turns = [*self._turns, (question, answer)][-self._max:]
        self._last = self._clock()


def _http_chat(url: str, timeout: float) -> Chat:
    def blocking(body: dict) -> dict:
        req = urllib.request.Request(f"{url.rstrip('/')}/api/chat", data=json.dumps(body).encode(), method="POST",
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))

    async def chat(body: dict) -> dict:
        return await asyncio.to_thread(blocking, body)

    return chat


def _format(results: list[SearchResult]) -> str:
    if not results:
        return "Aucun résultat."
    return "\n\n".join(f"{r.title}\n{r.content}" for r in results)


class OllamaBrain:
    def __init__(self, url: str, model: str, search: OllamaWebSearch | None, timeout: float = 30.0,
                 max_searches: int = 2, chat: Chat | None = None,
                 on_search: Callable[[str], None] | None = None) -> None:
        self._model = model
        self._search = search
        self._max_searches = max_searches
        self._chat = chat or _http_chat(url, timeout)
        self._on_search = on_search

    async def _call(self, messages: list[dict], tools: bool) -> dict:
        body: dict = {"model": self._model, "messages": messages, "stream": False, "think": False}
        if tools:
            body["tools"] = [TOOL]
        try:
            reply = await self._chat(body)
        except (OSError, ValueError) as exc:  # Ollama arrete, modele absent (HTTP 404), delai, JSON invalide
            raise BrainUnavailable(str(exc)) from exc
        message = reply.get("message") if isinstance(reply, dict) else None
        if not isinstance(message, dict):
            raise BrainUnavailable("reponse Ollama inattendue")
        return message

    async def ask(self, question: str, history: list[dict]) -> str:
        messages = [{"role": "system", "content": SYSTEM_PROMPT.format(today=french_date(date.today()))},
                    *history, {"role": "user", "content": question}]
        searches = 0
        unverified = False
        while True:
            tools = self._search is not None and searches < self._max_searches
            message = await self._call(messages, tools)
            calls = (message.get("tool_calls") or []) if tools else []
            if not calls or self._search is None:
                break
            messages.append(message)
            for call in calls:
                args = (call.get("function") or {}).get("arguments") or {}
                query = str(args.get("requete", "")).strip() or question
                searches += 1
                if self._on_search is not None:
                    self._on_search(query)
                try:
                    content = _format(await self._search.search(query))
                except WebSearchError as exc:
                    log.warning("recherche web impossible : %s", exc)
                    unverified = True
                    content = "Recherche indisponible : réponds avec ce que tu sais."
                messages.append({"role": "tool", "tool_name": TOOL_NAME, "content": content})
        answer = clean(str(message.get("content", "")))
        if not answer:
            raise BrainUnavailable("reponse vide")
        if unverified:
            answer = UNVERIFIED + answer[:1].lower() + answer[1:]
        return answer
