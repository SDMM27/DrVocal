from types import SimpleNamespace as NS

import anthropic
import httpx2 as httpx
import pytest

from drvocal.brain import UNVERIFIED, BrainUnavailable
from drvocal.brain_claude import SEARCH_HINT, SEARCH_TOOL, ClaudeBrain


def _text(content):
    return NS(type="text", text=content)


def _search(query):
    return NS(type="server_tool_use", name="web_search", input={"query": query})


def _result(content):
    return NS(type="web_search_tool_result", content=content)


def _reply(*blocks, stop="end_turn"):
    return NS(content=list(blocks), stop_reason=stop)


class FakeClient:
    def __init__(self, *replies):
        self.replies = list(replies)
        self.calls = []
        self.messages = self

    async def create(self, **kwargs):
        self.calls.append({**kwargs, "messages": list(kwargs["messages"])})
        reply = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        if isinstance(reply, Exception):
            raise reply
        return reply


async def test_simple_answer_and_request_shape():
    client = FakeClient(_reply(_text("**L'Allemagne**, un à zéro.")))
    brain = ClaudeBrain(client)
    history = [{"role": "user", "content": "Salut"}, {"role": "assistant", "content": "Bonjour"}]
    assert await brain.ask("Qui a gagné en 2014 ?", history) == "L'Allemagne, un à zéro."
    call = client.calls[0]
    assert call["model"] == "claude-haiku-5-5" and call["max_tokens"] == 1024
    assert call["output_config"] == {"effort": "low"}
    assert "thinking" not in call and "temperature" not in call
    assert call["tools"] == [SEARCH_TOOL] and "web_search" in call["system"]
    assert call["messages"] == [*history, {"role": "user", "content": "Qui a gagné en 2014 ?"}]


async def test_no_tool_when_search_disabled():
    client = FakeClient(_reply(_text("Oui.")))
    await ClaudeBrain(client, web_search=False).ask("Le score du match d'hier ?", [])
    assert "tools" not in client.calls[0]
    assert client.calls[0]["messages"][-1]["role"] == "user"


async def test_news_question_forces_the_search_hint():
    client = FakeClient(_reply(_text("Deux à un.")))
    await ClaudeBrain(client).ask("Quel est le score du PSG ?", [])
    assert client.calls[0]["messages"][-1] == SEARCH_HINT


async def test_non_news_question_has_no_hint():
    client = FakeClient(_reply(_text("Paris.")))
    await ClaudeBrain(client).ask("Capitale de la France ?", [])
    assert SEARCH_HINT not in client.calls[0]["messages"]


async def test_search_is_reported():
    seen = []
    client = FakeClient(_reply(_search("PSG score"), _result([NS(type="web_search_result")]), _text("Deux à un.")))
    assert await ClaudeBrain(client, on_search=seen.append).ask("PSG ?", []) == "Deux à un."
    assert seen == ["PSG score"]


async def test_failed_search_result_is_flagged():
    error = NS(type="web_search_tool_result_error", error_code="unavailable")
    client = FakeClient(_reply(_search("x"), _result(error), _text("Le PSG a gagné.")))
    assert await ClaudeBrain(client).ask("PSG ?", []) == UNVERIFIED + "le PSG a gagné."


async def test_pause_turn_resends_the_assistant_content():
    first = _reply(_search("x"), stop="pause_turn")
    client = FakeClient(first, _reply(_text("Fini.")))
    assert await ClaudeBrain(client).ask("Capitale ?", []) == "Fini."
    assert client.calls[1]["messages"][-1] == {"role": "assistant", "content": first.content}


async def test_pause_turn_is_bounded():
    client = FakeClient(_reply(_text("Encore."), stop="pause_turn"))
    assert await ClaudeBrain(client).ask("Capitale ?", []) == "Encore."
    assert len(client.calls) == 3


def _status_error(cls, status):
    request = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
    return cls("boom", response=httpx.Response(status, request=request), body=None)


@pytest.mark.parametrize("error", [
    anthropic.APIConnectionError(request=httpx.Request("POST", "https://x")),
    anthropic.APITimeoutError(request=httpx.Request("POST", "https://x")),
    _status_error(anthropic.AuthenticationError, 401),
    _status_error(anthropic.RateLimitError, 429),
])
async def test_api_errors_become_unavailable(error):
    with pytest.raises(BrainUnavailable):
        await ClaudeBrain(FakeClient(error)).ask("Capitale ?", [])


async def test_empty_answer_is_unavailable():
    with pytest.raises(BrainUnavailable):
        await ClaudeBrain(FakeClient(_reply(_text("  ")))).ask("Capitale ?", [])


async def test_refusal_is_unavailable():
    with pytest.raises(BrainUnavailable):
        await ClaudeBrain(FakeClient(_reply(_text("Non."), stop="refusal"))).ask("Capitale ?", [])
