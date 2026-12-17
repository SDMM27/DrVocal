"""Questions libres : modele de langage local (Ollama), avec recherche web facultative par appel d'outil."""
import asyncio
import json
import logging
import re
import time
import unicodedata
import urllib.request
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import date

from drvocal.intent import Intent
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
# Sans num_ctx, Ollama reserve un contexte de 65536 jetons (8,7 Go au lieu de 6,6 Go) : trop pour partager la carte.
OLLAMA_OPTIONS = {"num_ctx": 4096}
_MONTHS = ("janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre",
           "novembre", "décembre")
# Le petit modele local appelle l'outil moins d'une fois sur deux pour l'actualite (mesure du 2026-12-05) :
# ces questions sont cherchees d'office, et une reponse qui annonce une verification sans la faire est relancee.
_NEEDS_SEARCH = re.compile(
    r"\b(?:hier|aujourd'?hui|ce soir|ce matin|cette semaine|ce week-?end|demain|en ce moment|actuel(?:le)?s?|"
    r"actuellement|derni(?:er|ere)s?|recente?s?|recemment|score|resultats?|classement|matchs?|joue(?:nt)?|"
    r"meteo|temps fait|temperature|pleuvoir|prix|coute|cours|actualites?|news|nouvelles)\b")
_ANNOUNCE = re.compile(r"\bje (?:vais (?:verifier|chercher|rechercher|consulter)|dois verifier|consulte|cherche|"
                       r"verifie|recherche)\b")
_MARKUP = re.compile(r"[*_#`]+|^\s*(?:[-•]|\d+[.)])\s+", re.MULTILINE)


class BrainUnavailable(Exception):
    pass


@dataclass(frozen=True)
class BrainReply:
    """Ce que Claude renvoie : une reponse a dire et/ou des actions a executer."""
    text: str | None = None
    intents: tuple[Intent, ...] = ()


IGNORED = BrainReply()  # phrase entendue sans mot de reveil et non adressee a Dr Vocal


def french_date(day: date) -> str:
    return f"{'1er' if day.day == 1 else day.day} {_MONTHS[day.month - 1]} {day.year}"


def _fold(text: str) -> str:
    text = unicodedata.normalize("NFD", text.lower().replace("’", "'"))
    return "".join(c for c in text if unicodedata.category(c) != "Mn")


def needs_search(question: str) -> bool:
    return bool(_NEEDS_SEARCH.search(_fold(question)))


def announces_search(answer: str) -> bool:
    return bool(_ANNOUNCE.search(_fold(answer)))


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
        body: dict = {"model": self._model, "messages": messages, "stream": False, "think": False,
                      "options": OLLAMA_OPTIONS}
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

    async def _lookup(self, query: str) -> tuple[str, bool]:
        """(texte des resultats pour le modele, vrai si la recherche a echoue)."""
        assert self._search is not None
        if self._on_search is not None:
            self._on_search(query)
        try:
            return _format(await self._search.search(query)), False
        except WebSearchError as exc:
            log.warning("recherche web impossible : %s", exc)
            return "Recherche indisponible : réponds avec ce que tu sais.", True

    @staticmethod
    def _with_results(messages: list[dict], query: str, content: str) -> list[dict]:
        """Resultats donnes comme un appel d'outil deja fait, juste avant la reponse attendue."""
        call = {"role": "assistant", "content": "",
                "tool_calls": [{"function": {"name": TOOL_NAME, "arguments": {"requete": query}}}]}
        return [*messages, call, {"role": "tool", "tool_name": TOOL_NAME, "content": content}]

    async def ask(self, question: str, history: list[dict]) -> str:
        messages = [{"role": "system", "content": SYSTEM_PROMPT.format(today=french_date(date.today()))},
                    *history, {"role": "user", "content": question}]
        searches = 0
        unverified = False
        if self._search is not None and needs_search(question):
            content, failed = await self._lookup(question)
            messages, searches, unverified = self._with_results(messages, question, content), 1, failed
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
                content, failed = await self._lookup(query)
                unverified = unverified or failed
                messages.append({"role": "tool", "tool_name": TOOL_NAME, "content": content})
        answer = clean(str(message.get("content", "")))
        if self._search is not None and searches == 0 and announces_search(answer):
            # "je vais verifier..." sans appel d'outil : on cherche pour lui, puis il repond sans outil
            content, unverified = await self._lookup(question)
            message = await self._call(self._with_results(messages, question, content), tools=False)
            answer = clean(str(message.get("content", "")))
        if not answer:
            raise BrainUnavailable("reponse vide")
        if unverified:
            answer = UNVERIFIED + answer[:1].lower() + answer[1:]
        return answer
