import urllib.error

import pytest

from drvocal.websearch import MAX_CONTENT, OllamaWebSearch, SearchResult, WebSearchError


def _engine(reply=None, error=None):
    calls = []

    def post(url, headers, body, timeout):
        calls.append((url, headers, body))
        if error:
            raise error
        return reply

    return OllamaWebSearch("sk-secret", post=post), calls


async def test_parses_results():
    engine, calls = _engine({"results": [{"title": "PSG", "url": "https://x", "content": "2-1"}]})
    assert await engine.search("score PSG") == [SearchResult("PSG", "https://x", "2-1")]
    url, headers, body = calls[0]
    assert url == "https://ollama.com/api/web_search"
    assert headers == {"Authorization": "Bearer sk-secret"}
    assert body == {"query": "score PSG", "max_results": 3}


async def test_truncates_content():
    engine, _ = _engine({"results": [{"title": "t", "url": "u", "content": "a" * 5000}]})
    assert len((await engine.search("q"))[0].content) == MAX_CONTENT


async def test_http_401_raises():
    engine, _ = _engine(error=urllib.error.HTTPError("u", 401, "no", {}, None))  # type: ignore[arg-type]
    with pytest.raises(WebSearchError, match="401"):
        await engine.search("q")


async def test_timeout_raises():
    engine, _ = _engine(error=TimeoutError())
    with pytest.raises(WebSearchError):
        await engine.search("q")


async def test_error_message_hides_key():
    engine, _ = _engine(error=OSError("Bearer sk-secret rejected"))
    with pytest.raises(WebSearchError) as info:
        await engine.search("q")
    assert "sk-secret" not in str(info.value)
