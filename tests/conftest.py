import pytest

from kopernik import external, jobs, llm, net, sample, store
from tests import fakes


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    """Każdy test: pusta baza, zero sieci."""
    store._memory.clear()
    jobs._local.clear()
    monkeypatch.setattr(store, "FIRESTORE_PROJECT", "")
    monkeypatch.setattr(net, "fetch", fakes.fetch)
    monkeypatch.setattr(net, "assert_public", lambda url: None)
    monkeypatch.setattr(net, "render", lambda url: "")
    monkeypatch.setattr(external, "pagespeed", lambda url: {"score": 91, "lcp_s": 2.1, "cls": 0.3})
    monkeypatch.setattr(external, "senuto", lambda domain: None)
    for name in ("gemini", "chatgpt", "perplexity"):
        monkeypatch.setattr(llm, name, getattr(fakes, name))
    def no_network(*a, **k):
        raise AssertionError("Test próbuje wyjść do sieci")
    monkeypatch.setattr("requests.sessions.Session.request", no_network)
