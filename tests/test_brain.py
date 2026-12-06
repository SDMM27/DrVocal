import pytest

from drvocal.brain import BrainUnavailable, Conversation, OllamaBrain, clean, french_date
from drvocal.websearch import SearchResult, WebSearchError


def _tool_call(query):
    return {"message": {"role": "assistant", "content": "",
                        "tool_calls": [{"function": {"name": "recherche_web", "arguments": {"requete": query}}}]}}


def _text(content):
    return {"message": {"role": "assistant", "content": content}}


class FakeChat:
    def __init__(self, *replies):
        self.replies = list(replies)
        self.bodies = []

    async def __call__(self, body):
        self.bodies.append(body)
        reply = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        if isinstance(reply, Exception):
            raise reply
        return reply


class FakeSearch:
    def __init__(self, error=None):
        self.queries = []
        self.error = error

    async def search(self, query, max_results=3):
        self.queries.append(query)
        if self.error:
            raise self.error
        return [SearchResult("PSG", "https://x", "Le PSG a gagné 2-1.")]


async def test_simple_answer():
    chat = FakeChat(_text("L'Allemagne, un à zéro contre l'Argentine."))
    brain = OllamaBrain("http://x", "m", FakeSearch(), chat=chat)
    assert await brain.ask("Qui a gagné en 2014 ?", []) == "L'Allemagne, un à zéro contre l'Argentine."
    body = chat.bodies[0]
    assert body["model"] == "m" and body["stream"] is False and body["think"] is False
    assert body["options"] == {"num_ctx": 4096}
    assert body["messages"][0]["role"] == "system"
    assert body["messages"][-1] == {"role": "user", "content": "Qui a gagné en 2014 ?"}


async def test_tool_call_then_answer():
    search = FakeSearch()
    seen = []
    chat = FakeChat(_tool_call("PSG score"), _text("Le PSG a gagné deux à un."))
    brain = OllamaBrain("http://x", "m", search, chat=chat, on_search=seen.append)  # type: ignore[arg-type]
    assert await brain.ask("Le PSG a gagné ?", []) == "Le PSG a gagné deux à un."
    assert search.queries == ["PSG score"] and seen == ["PSG score"]
    tool_msg = chat.bodies[1]["messages"][-1]
    assert tool_msg["role"] == "tool" and "2-1" in tool_msg["content"]


async def test_max_two_searches():
    search = FakeSearch()
    chat = FakeChat(_tool_call("a"), _tool_call("b"), _text("Fini."))
    brain = OllamaBrain("http://x", "m", search, chat=chat)  # type: ignore[arg-type]
    assert await brain.ask("q", []) == "Fini."
    assert search.queries == ["a", "b"]
    assert "tools" not in chat.bodies[2]


async def test_search_error_prefix():
    chat = FakeChat(_tool_call("a"), _text("Le PSG a gagné."))
    brain = OllamaBrain("http://x", "m", FakeSearch(WebSearchError("429")), chat=chat)  # type: ignore[arg-type]
    assert await brain.ask("q", []) == "Sans pouvoir vérifier, le PSG a gagné."


async def test_no_search_no_tools():
    chat = FakeChat(_text("Oui."))
    await OllamaBrain("http://x", "m", None, chat=chat).ask("q", [])
    assert "tools" not in chat.bodies[0]


async def test_ollama_down_raises():
    brain = OllamaBrain("http://x", "m", None, chat=FakeChat(ConnectionRefusedError()))
    with pytest.raises(BrainUnavailable):
        await brain.ask("q", [])


async def test_history_is_sent():
    chat = FakeChat(_text("La France."))
    history = [{"role": "user", "content": "2014 ?"}, {"role": "assistant", "content": "L'Allemagne."}]
    await OllamaBrain("http://x", "m", None, chat=chat).ask("Et en 2018 ?", history)
    assert chat.bodies[0]["messages"][1:3] == history


def test_strips_markdown():
    assert clean("**L'Allemagne** a gagné.") == "L'Allemagne a gagné."
    assert clean("- un\n- deux") == "un deux"


def test_french_date():
    from datetime import date
    assert french_date(date(2026, 12, 5)) == "5 décembre 2026"
    assert french_date(date(2026, 1, 1)) == "1er janvier 2026"


def test_conversation_expires():
    now = [0.0]
    conv = Conversation(clock=lambda: now[0])
    conv.add("q", "r")
    assert len(conv.history()) == 2
    now[0] = 121.0
    assert conv.history() == []


def test_conversation_keeps_last_five():
    conv = Conversation(clock=lambda: 0.0)
    for i in range(7):
        conv.add(f"q{i}", f"r{i}")
    history = conv.history()
    assert len(history) == 10 and history[0]["content"] == "q2"


async def test_tool_call_without_tools_ends():
    chat = FakeChat(_tool_call("a"))
    chat.replies[0]["message"]["content"] = "Je ne sais pas."
    assert await OllamaBrain("http://x", "m", None, chat=chat).ask("q", []) == "Je ne sais pas."


@pytest.mark.parametrize("question, expected", [
    ("Quel est le score du dernier match du PSG ?", True),
    ("Quel temps fait-il à Lyon aujourd’hui ?", True),
    ("Combien coûte un bitcoin ?", True),
    ("Qui a gagné la coupe du monde 2014 ?", False),
    ("Combien font 7 fois 8 ?", False),
])
def test_needs_search(question, expected):
    from drvocal.brain import needs_search
    assert needs_search(question) is expected


async def test_news_question_searched_before_asking():
    search = FakeSearch()
    chat = FakeChat(_text("Le PSG a gagné deux à un."))
    brain = OllamaBrain("http://x", "m", search, chat=chat)  # type: ignore[arg-type]
    await brain.ask("Quel est le score du PSG hier ?", [])
    assert search.queries == ["Quel est le score du PSG hier ?"]
    assert chat.bodies[0]["messages"][-1]["role"] == "tool"


async def test_announced_search_is_done_for_the_model():
    search = FakeSearch()
    chat = FakeChat(_text("Je vais vérifier cela pour vous."), _text("Le PSG a gagné."))
    brain = OllamaBrain("http://x", "m", search, chat=chat)  # type: ignore[arg-type]
    assert await brain.ask("Qui a écrit Germinal ?", []) == "Le PSG a gagné."
    assert search.queries == ["Qui a écrit Germinal ?"]
    assert "tools" not in chat.bodies[1]


async def test_announce_without_search_engine_is_kept():
    chat = FakeChat(_text("Je vais vérifier."))
    assert await OllamaBrain("http://x", "m", None, chat=chat).ask("q", []) == "Je vais vérifier."


def test_needs_search_for_fixtures():
    from drvocal.brain import needs_search
    assert needs_search("Contre qui joue le PSG ?")
