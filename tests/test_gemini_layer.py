"""Testy warstwy Gemini: routing per zadanie, thinking_level, wykrywanie obciecia,
fallback modeli, odrzucenie thinkingConfig przez endpoint."""
import os, sys, json, types
os.environ.setdefault("FIRECRAWL_KEY", "x")
os.environ.setdefault("GEMINI_KEY", "x")
sys.path.insert(0, "/sessions/intelligent-youthful-mccarthy/mnt/Kopernik")
import main  # noqa: E402

calls = []  # (model, payload)


class R:
    def __init__(self, status, payload=None, text=""):
        self.status_code, self._p, self.text = status, payload, text

    def json(self):
        if self._p is None:
            raise ValueError("not json")
        return self._p


def ok(text, finish="STOP", usage=None):
    return {"candidates": [{"content": {"parts": [{"text": text}]}, "finishReason": finish}],
            "usageMetadata": usage or {"promptTokenCount": 100, "candidatesTokenCount": 50}}


def mk(handler):
    def post(url, **kw):
        model = url.split("/models/")[1].split(":")[0]
        calls.append((model, kw.get("json") or {}))
        return handler(model, kw.get("json") or {})
    main.requests = types.SimpleNamespace(post=post)


def reset():
    calls.clear()
    main._GEMINI_WORKING_MODEL.clear()


# --- 1. routing per zadanie: ktore zadania ida na tani model ---------------------
reset()
mk(lambda m, p: R(200, ok('{"a": 1}')))
seen = {}
for task in ("analyze_page", "synthesize_findings", "strategic_overview", "brand_gaps",
             "fan_out", "client_mode", "verify_picks", "page_candidates"):
    calls.clear()
    main._gemini_task_call(task, "p", max_tokens=1000)
    model, payload = calls[0]
    seen[task] = (model, payload["generationConfig"]["thinkingConfig"]["thinkingLevel"])
assert seen["analyze_page"] == ("gemini-3.6-flash", "low"), seen["analyze_page"]
assert seen["synthesize_findings"] == ("gemini-3.6-flash", "low"), seen["synthesize_findings"]
assert seen["strategic_overview"] == ("gemini-3.6-flash", "minimal"), seen["strategic_overview"]
assert seen["brand_gaps"] == ("gemini-3.6-flash", "minimal"), seen["brand_gaps"]
for cheap in ("fan_out", "client_mode", "verify_picks", "page_candidates"):
    assert seen[cheap] == ("gemini-3.5-flash-lite", "minimal"), (cheap, seen[cheap])
print("1) routing per zadanie:")
for k, v in seen.items():
    print(f"     {k:20s} -> {v[0]:22s} thinking={v[1]}")

# --- 2. brand perception NIE jest routowany na tani model -----------------------
reset()
mk(lambda m, p: R(200, ok("Firma X to agencja SEO. " * 5)))
main.generate_brand_perception  # istnieje
txt = main._gemini_call("p", max_tokens=main.BRAND_ANSWER_MAX_TOKENS, thinking="minimal",
                        label="brand_perception_training")
assert calls[0][0] == "gemini-3.6-flash", calls[0][0]
assert main.BRAND_ANSWER_MAX_TOKENS >= 900, main.BRAND_ANSWER_MAX_TOKENS
print(f"2) brand perception zostaje na {calls[0][0]}, limit {main.BRAND_ANSWER_MAX_TOKENS} tok")

# --- 3. wyczerpanie budzetu myslenia (brak parts) -> GeminiTruncatedError --------
reset()
mk(lambda m, p: R(200, {"candidates": [{"finishReason": "MAX_TOKENS", "content": {}}],
                        "usageMetadata": {"promptTokenCount": 900, "thoughtsTokenCount": 1000}}))
try:
    main._gemini_task_call("analyze_page", "p", max_tokens=1000)
    raise AssertionError("powinien byc GeminiTruncatedError")
except main.GeminiTruncatedError as e:
    assert "myslenie" in str(e) or "mysl" in str(e), str(e)
    print("3) budzet zjedzony przez myslenie ->", str(e)[:110], "...")

# --- 4. obciecie z czesciowym tekstem: logowane, ale dane ratowane ---------------
reset()
partial = '{"f1": {"score": 2, "note": "ok"}, "f2": {"score": 1, "note": "urwan'
mk(lambda m, p: R(200, ok(partial, finish="MAX_TOKENS",
                          usage={"candidatesTokenCount": 1000, "thoughtsTokenCount": 800})))
got = main._extract_json(main._gemini_task_call("analyze_page", "p", max_tokens=1000))
assert got == {"f1": {"score": 2, "note": "ok"}}, got
print("4) obciety JSON: odzyskano", len(got), "z 2 czynnikow (zamiast stracic wszystko)")

# --- 5. endpoint odrzuca thinkingConfig -> retry bez niego ----------------------
reset()
def h5(model, payload):
    if "thinkingConfig" in payload.get("generationConfig", {}):
        return R(400, {"error": {"status": "INVALID_ARGUMENT",
                                 "message": "Unknown name \"thinkingConfig\" in generationConfig"}})
    return R(200, ok("OK"))
mk(h5)
assert main._gemini_task_call("fan_out", "p", max_tokens=500) == "OK"
assert len(calls) == 2, calls
assert "thinkingConfig" in calls[0][1]["generationConfig"]
assert "thinkingConfig" not in calls[1][1]["generationConfig"]
assert calls[0][0] == calls[1][0] == "gemini-3.5-flash-lite"
print("5) thinkingConfig odrzucony -> ponowiono bez niego, ten sam model")

# --- 6. 403 na glownym modelu: fallback + memoizacja dzialajacego modelu --------
reset()
mk(lambda m, p: R(403, {"error": {"status": "PERMISSION_DENIED", "message": "tier"}})
   if m == "gemini-3.6-flash" else R(200, ok("OK")))
assert main._gemini_task_call("analyze_page", "p", max_tokens=500) == "OK"
first_round = [c[0] for c in calls]
calls.clear()
assert main._gemini_task_call("analyze_page", "p", max_tokens=500) == "OK"
second_round = [c[0] for c in calls]
assert first_round == ["gemini-3.6-flash", "gemini-3.5-flash-lite"], first_round
assert second_round == ["gemini-3.5-flash-lite"], second_round
print(f"6) 403 -> fallback {first_round}, kolejne wywolanie bez marnowania round-tripu: {second_round}")

# --- 7. limity podniesione tam, gdzie analiza wskazala ciasnote -----------------
src = open("/sessions/intelligent-youthful-mccarthy/mnt/Kopernik/main.py", encoding="utf-8").read()
for frag, why in [
    ('_gemini_task_call("analyze_page", prompt, temperature=0.15, max_tokens=8000)', "analyze_page 5000->8000"),
    ('_gemini_task_call("strategic_overview", prompt, temperature=0.35, max_tokens=4200)', "overview 2600->4200"),
    ('_gemini_task_call("synthesize_findings", prompt, temperature=0.3, max_tokens=3500)', "synteza 2500->3500"),
    ('_gemini_task_call("client_mode", prompt, temperature=0.4, max_tokens=3000)', "client_mode 2500->3000"),
    ('_gemini_task_call("brand_gaps", prompt, temperature=0.2, max_tokens=1600)', "brand_gaps 900->1600"),
]:
    assert frag in src, why
print("7) podniesione limity: analyze_page 8000, overview 4200, synteza 3500, client 3000, gaps 1600")

# --- 8. OpenAI: deadline i liczba prob ograniczone ------------------------------
assert main.OPENAI_MAX_ATTEMPTS <= 2, main.OPENAI_MAX_ATTEMPTS
assert main.OPENAI_CALL_DEADLINE <= 90, main.OPENAI_CALL_DEADLINE
print(f"8) OpenAI: max {main.OPENAI_MAX_ATTEMPTS} proby/model, twardy deadline {main.OPENAI_CALL_DEADLINE}s")

print("\nWSZYSTKIE TESTY WARSTWY GEMINI OK")
