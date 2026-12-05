"""Recherche web d'Ollama (ollama.com), utilisee par le cerveau quand le modele la demande."""
import asyncio
import json
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass

URL = "https://ollama.com/api/web_search"
MAX_CONTENT = 1500

Post = Callable[[str, dict, dict, float], dict]


class WebSearchError(Exception):
    pass


@dataclass(frozen=True)
class SearchResult:
    title: str
    url: str
    content: str


def _post(url: str, headers: dict, body: dict, timeout: float) -> dict:
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json", **headers})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


class OllamaWebSearch:
    def __init__(self, api_key: str, timeout: float = 8.0, post: Post | None = None) -> None:
        self._key = api_key
        self._timeout = timeout
        self._post = post or _post

    def _search(self, query: str, max_results: int) -> list[SearchResult]:
        try:
            data = self._post(URL, {"Authorization": f"Bearer {self._key}"},
                              {"query": query, "max_results": max_results}, self._timeout)
        except urllib.error.HTTPError as exc:
            raise WebSearchError(f"recherche refusee (HTTP {exc.code})") from None
        except (OSError, ValueError) as exc:  # reseau, delai depasse, JSON invalide
            raise WebSearchError(f"recherche impossible ({type(exc).__name__})") from None
        results = data.get("results") if isinstance(data, dict) else None
        if not isinstance(results, list):
            raise WebSearchError("reponse de recherche inattendue")
        return [SearchResult(str(r.get("title", "")), str(r.get("url", "")), str(r.get("content", ""))[:MAX_CONTENT])
                for r in results if isinstance(r, dict)]

    async def search(self, query: str, max_results: int = 3) -> list[SearchResult]:
        return await asyncio.to_thread(self._search, query, max_results)
