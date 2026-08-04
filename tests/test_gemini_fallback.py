"""Test fallbacku modeli Gemini w _gemini_post — bez sieci, na zamockowanym requests.post."""
import os, sys, types

os.environ.setdefault("FIRECRAWL_KEY", "x")
os.environ.setdefault("GEMINI_KEY", "x")
sys.path.insert(0, "/sessions/intelligent-youthful-mccarthy/mnt/Kopernik")

import main  # noqa: E402

calls = []


class FakeResp:
    def __init__(self, status, payload=None, text=""):
        self.status_code = status
        self._payload = payload
        self.text = text

    def json(self):
        if self._payload is None:
            raise ValueError("not json")
        return self._payload


def fake_post(url, **kwargs):
    calls.append(url)
    if "gemini-3.6-flash" in url:
        return FakeResp(403, {"error": {
            "status": "PERMISSION_DENIED",
            "message": "Model gemini-3.6-flash is not accessible for your project tier.",
        }})
    return FakeResp(200, {"candidates": [{"content": {"parts": [{"text": "OK"}]}}]})


main.requests = types.SimpleNamespace(post=fake_post)

# 1) 403 na pierwszym modelu -> fallback na 3.1-flash-lite, tekst wraca normalnie
out = main._gemini_call("test")
assert out == "OK", out
assert len(calls) == 2, calls
assert "gemini-3.6-flash" in calls[0]
assert "gemini-3.5-flash-lite" in calls[1]
print("1) fallback po 403:", "OK ->", calls[1].split("/models/")[1])

# 2) wszystkie modele 403 -> wyjatek Z TRESCIA bledu od Google
calls.clear()
main.requests = types.SimpleNamespace(post=lambda url, **kw: (
    calls.append(url) or FakeResp(403, {"error": {"status": "PERMISSION_DENIED", "message": "no access"}})
))
try:
    main._gemini_call("test")
    raise AssertionError("powinien byc wyjatek")
except RuntimeError as e:
    assert "PERMISSION_DENIED" in str(e) and "no access" in str(e), str(e)
    assert len(calls) == 2, calls  # 3.6-flash + 1 fallback, NIC nizej
    print("2) wszystkie 403:", e)

# 2b) lancuch modeli nie schodzi nizej niz 3.5-flash-lite
chain = list(dict.fromkeys([main.GEMINI_MODEL, *main.GEMINI_FALLBACK_MODELS]))
assert chain == ["gemini-3.6-flash", "gemini-3.5-flash-lite"], chain
forbidden = ("gemini-3.1", "gemini-2.5", "gemini-2.0", "gemini-1.5")
assert not [m for m in chain if m.startswith(forbidden)], chain
print("2b) lancuch modeli:", chain)

# 3) blad nie-deterministyczny (500) -> podnosi sie od razu, bez fallbacku
calls.clear()
main.requests = types.SimpleNamespace(post=lambda url, **kw: (
    calls.append(url) or FakeResp(500, None, text="upstream boom")
))
try:
    main._gemini_call("test")
    raise AssertionError("powinien byc wyjatek")
except RuntimeError as e:
    assert "500" in str(e) and "upstream boom" in str(e), str(e)
    assert len(calls) == 1, calls
    print("3) 500 bez fallbacku:", e)

# 4) grounded brand call korzysta z tej samej sciezki
calls.clear()
main._GEMINI_WORKING_MODEL.clear()  # inaczej memoizacja pomija 403 z poprzednich przypadkow
main.requests = types.SimpleNamespace(post=fake_post)
brand = main._gemini_brand_call("test")
assert brand["text"] == "OK" and brand["grounded"] is False, brand
assert len(calls) == 2, calls
print("4) _gemini_brand_call:", brand)

print("\nWSZYSTKIE TESTY OK")
