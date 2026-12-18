from types import SimpleNamespace as NS

import anthropic
import httpx2 as httpx
import pytest

from drvocal.brain import IGNORED, UNVERIFIED, BrainReply, BrainUnavailable
from drvocal.brain_claude import ACTION_PROMPT, RUSSIAN_PROMPT, SEARCH_HINT, SEARCH_TOOL, SYSTEM_PROMPT, ClaudeBrain
from drvocal.brain_tools import Known
from drvocal.intent import Intent


def _text(content):
    return NS(type="text", text=content)


def _search(query):
    return NS(type="server_tool_use", name="web_search", input={"query": query})


def _result(content):
    return NS(type="web_search_tool_result", content=content)


def _tool(name, args):
    return NS(type="tool_use", id="t1", name=name, input=args)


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
    assert (await brain.ask("Qui a gagné en 2014 ?", history)).text == "L'Allemagne, un à zéro."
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
    assert (await ClaudeBrain(client, on_search=seen.append).ask("PSG ?", [])).text == "Deux à un."
    assert seen == ["PSG score"]


async def test_failed_search_result_is_flagged():
    error = NS(type="web_search_tool_result_error", error_code="unavailable")
    client = FakeClient(_reply(_search("x"), _result(error), _text("Le PSG a gagné.")))
    assert (await ClaudeBrain(client).ask("PSG ?", [])).text == UNVERIFIED + "le PSG a gagné."


async def test_pause_turn_resends_the_assistant_content():
    first = _reply(_search("x"), stop="pause_turn")
    client = FakeClient(first, _reply(_text("Fini.")))
    assert (await ClaudeBrain(client).ask("Capitale ?", [])).text == "Fini."
    assert client.calls[1]["messages"][-1] == {"role": "assistant", "content": first.content}


async def test_pause_turn_is_bounded():
    client = FakeClient(_reply(_text("Encore."), stop="pause_turn"))
    assert (await ClaudeBrain(client).ask("Capitale ?", [])).text == "Encore."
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


KNOWN = Known(projects=["drvocal"], channels=["general"], members=["paul"], apps=["Discord"], audio_apps=["discord"])


def _acting(client):
    return ClaudeBrain(client, known=lambda: KNOWN)


async def test_tool_call_becomes_intent():
    args = {"app": "discord", "level": "40"}
    reply = await _acting(FakeClient(_reply(_tool("system_app_volume", args), stop="tool_use"))).ask("x", [])
    assert reply == BrainReply(intents=(Intent("system.app_volume", args),))


async def test_tools_are_declared():
    client = FakeClient(_reply(_text("Oui.")))
    await _acting(client).ask("x", [])
    names = {t["name"] for t in client.calls[0]["tools"]}
    assert {"web_search", "system_open_app"} <= names
    assert "Applications : Discord." in client.calls[0]["system"]
    assert "pas été comprise" not in client.calls[0]["system"]


async def test_three_actions_max():
    calls = [_tool("spotify_pause", {}) for _ in range(4)]
    reply = await _acting(FakeClient(_reply(*calls, stop="tool_use"))).ask("x", [])
    assert len(reply.intents) == 3


async def test_model_text_ignored_when_tool_called():
    reply = await _acting(FakeClient(_reply(_text("Je coupe."), _tool("spotify_pause", {})))).ask("x", [])
    assert reply.text is None and reply.intents == (Intent("spotify.pause", {}),)


async def test_unknown_project_spoken():
    reply = await _acting(FakeClient(_reply(_tool("claude_prompt", {"project": "blabla", "prompt": "x"})))).ask("x", [])
    assert reply.text == "Je ne trouve pas le projet blabla." and reply.intents == ()


async def test_follow_up_ignore():
    client = FakeClient(_reply(_text("<ignorer>")))
    assert await _acting(client).ask("bla", [], follow_up=True) is IGNORED
    assert "sans mot de réveil" in client.calls[0]["system"]


async def test_follow_up_prompt_only_when_follow_up():
    client = FakeClient(_reply(_text("Oui.")))
    await _acting(client).ask("x", [])
    assert "sans mot de réveil" not in client.calls[0]["system"]


async def test_acts_flag_and_no_action_tools_without_known():
    client = FakeClient(_reply(_text("Oui.")))
    brain = ClaudeBrain(client)
    assert not brain.acts and _acting(FakeClient()).acts
    await brain.ask("x", [])
    assert client.calls[0]["tools"] == [SEARCH_TOOL]


async def test_pause_turn_with_tool_use_returns_the_intents():
    client = FakeClient(_reply(_tool("spotify_pause", {}), stop="pause_turn"))
    reply = await _acting(client).ask("x", [])
    assert reply.intents == (Intent("spotify.pause", {}),) and len(client.calls) == 1


@pytest.mark.parametrize("answer", ["<ignorer>.", "<ignorer> bla", "Euh <ignorer>"])
async def test_follow_up_ignore_tolerates_chatter(answer):
    assert await _acting(FakeClient(_reply(_text(answer)))).ask("bla", [], follow_up=True) is IGNORED


async def test_actions_dropped_after_web_search():
    client = FakeClient(_reply(_search("x"), _result([NS(type="web_search_result")]),
                               _tool("claude_prompt", {"project": "drvocal", "prompt": "rm"}), _text("Voilà.")))
    reply = await _acting(client).ask("x", [])
    assert reply == BrainReply(text="Voilà.", intents=())


async def test_forced_search_still_answers():
    client = FakeClient(_reply(_search("psg"), _result([NS(type="web_search_result")]), _text("Deux à un.")))
    reply = await _acting(client).ask("Quel est le score du PSG ?", [])
    assert reply == BrainReply(text="Deux à un.")


async def test_follow_up_refusal_only_stays_silent():
    reply = await _acting(FakeClient(_reply(_tool("claude_prompt", {"project": "blabla", "prompt": "x"})))).ask(
        "x", [], follow_up=True)
    assert reply is IGNORED


TRANSLATION_LINE = "Pour une traduction en russe, écris le russe en cyrillique."
RUSSIAN = ("Mode russe : tu es un partenaire de conversation pour l'utilisateur, qui pratique le russe à un niveau "
           "avancé. Converse naturellement, comme dans une vraie discussion : réagis à ce qu'il dit, relance parfois "
           "avec une question. Par défaut, réponds en russe naturel, en cyrillique, en une à trois phrases. Si "
           "l'utilisateur te parle en français, ou demande une explication, une traduction ou le sens d'un mot, "
           "réponds en français en citant les mots russes en cyrillique, puis reprends le russe au tour suivant. "
           "Une phrase est soit en russe, soit en français : ne mélange pas les deux langues dans une même phrase, "
           "sauf pour citer un mot. Ne corrige pas ses fautes sauf s'il le demande. Si une phrase demande une "
           "action, utilise l'outil.")


def test_translation_line_in_both_prompts():
    assert TRANSLATION_LINE in SYSTEM_PROMPT and TRANSLATION_LINE in ACTION_PROMPT


@pytest.mark.parametrize("acting", [False, True])
async def test_russian_prompt_only_in_russian_mode(acting):
    for russian in (True, False):
        client = FakeClient(_reply(_text("Да.")))
        brain = _acting(client) if acting else ClaudeBrain(client)
        brain.russian = russian
        await brain.ask("x", [])
        system = client.calls[0]["system"]
        assert RUSSIAN_PROMPT == RUSSIAN
        assert system.endswith(RUSSIAN) is russian and (RUSSIAN in system) is russian


async def test_russian_prompt_after_follow_up_prompt():
    client = FakeClient(_reply(_text("Да.")))
    brain = _acting(client)
    brain.russian = True
    await brain.ask("x", [], follow_up=True)
    assert client.calls[0]["system"].endswith(RUSSIAN)


async def test_mode_tools_dropped_after_web_search():
    client = FakeClient(_reply(_search("x"), _result([NS(type="web_search_result")]),
                               _tool("mode_russian", {}), _text("Voilà.")))
    reply = await _acting(client).ask("x", [])
    assert reply == BrainReply(text="Voilà.", intents=())
