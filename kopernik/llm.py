"""Klienci modeli: Gemini, ChatGPT, Perplexity. Zwracają Answer albo rzucają LLMError."""
import json
import re
import time
from dataclasses import dataclass, field

import requests

from .config import GEMINI_KEY, GEMINI_MODELS, GPT_KEY, GPT_MODELS, PERPLEXITY_KEY, PERPLEXITY_MODEL, log

TIMEOUT = (8, 75)


class LLMError(RuntimeError):
    """Treść jest bezpieczna do pokazania użytkownikowi: bez kluczy i adresów."""


@dataclass
class Answer:
    text: str
    model: str
    citations: list[str] = field(default_factory=list)
    data: dict = field(default_factory=dict)


def _post(name: str, url: str, headers: dict, body: dict) -> dict:
    for attempt in (0, 1):
        try:
            res = requests.post(url, headers=headers, json=body, timeout=TIMEOUT)
        except requests.RequestException as exc:
            log.warning("%s: %s", name, type(exc).__name__)
            raise LLMError("Model nie odpowiedział na czas.") from exc
        if res.ok:
            try:
                return res.json()
            except ValueError as exc:
                raise LLMError("Model zwrócił nieczytelną odpowiedź.") from exc
        log.warning("%s: HTTP %s %s", name, res.status_code, res.text[:300])
        if attempt == 0 and (res.status_code == 429 and "insufficient_quota" not in res.text or res.status_code >= 500):
            time.sleep(2)
            continue
        raise LLMError({401: "Klucz API jest niepoprawny.", 403: "Klucz API nie ma dostępu do modelu.",
                        404: "Model jest niedostępny.", 429: "Wyczerpany limit zapytań."}.get(
                            res.status_code, f"Usługa zwróciła błąd {res.status_code}."))
    raise AssertionError("nieosiągalne")


def _first_working(models: list[str], call) -> Answer:
    error = LLMError("Brak skonfigurowanego modelu.")
    for model in models:
        try:
            return call(model)
        except LLMError as exc:
            error = exc
    raise error


def gemini(prompt: str, *, schema: dict | None = None, search: bool = False, max_tokens: int = 4000,
           thinking: str = "low") -> Answer:
    if not GEMINI_KEY:
        raise LLMError("Brak klucza API.")
    config: dict = {"maxOutputTokens": max_tokens, "temperature": 0.1 if schema else 0.4,
                    "thinkingConfig": {"thinkingLevel": thinking}}
    if schema:
        config |= {"responseMimeType": "application/json", "responseJsonSchema": schema}
    body: dict = {"contents": [{"role": "user", "parts": [{"text": prompt}]}], "generationConfig": config}
    if search:
        body["tools"] = [{"google_search": {}}]

    def call(model: str) -> Answer:
        raw = _post(f"Gemini {model}", f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                    {"x-goog-api-key": GEMINI_KEY}, body)
        candidate = (raw.get("candidates") or [{}])[0]
        parts = (candidate.get("content") or {}).get("parts") or []
        text = "".join(p.get("text", "") for p in parts if not p.get("thought")).strip()
        if not text:
            raise LLMError("Model zwrócił pustą odpowiedź.")
        if candidate.get("finishReason") == "MAX_TOKENS":
            log.warning("Gemini %s: odpowiedź ucięta limitem %s", model, max_tokens)
        chunks = (candidate.get("groundingMetadata") or {}).get("groundingChunks") or []
        # `uri` to tymczasowe przekierowanie Google, a `title` podaje prawdziwą domenę źródła.
        cites = [("https://" + w["title"]) if re.fullmatch(r"[\w.-]+\.\w{2,}", w.get("title", "")) else w.get("uri", "")
                 for w in (c.get("web") or {} for c in chunks)]
        return Answer(text, model, _unique(cites), _json(text) if schema else {})

    return _first_working(GEMINI_MODELS, call)


def chatgpt(prompt: str, *, search: bool = False) -> Answer:
    if not GPT_KEY:
        raise LLMError("Brak klucza API.")

    def call(model: str) -> Answer:
        body: dict = {"model": model, "input": prompt, "max_output_tokens": 3000}
        if search:
            body |= {"tools": [{"type": "web_search"}], "tool_choice": "required"}
        raw = _post(f"OpenAI {model}", "https://api.openai.com/v1/responses", {"Authorization": f"Bearer {GPT_KEY}"}, body)
        blocks = [c for item in raw.get("output") or [] if item.get("type") == "message" for c in item.get("content") or []]
        text = "\n".join(b.get("text", "") for b in blocks).strip()
        if not text:
            raise LLMError("Model zwrócił pustą odpowiedź.")
        cites = [a.get("url", "").split("?utm_source=")[0] for b in blocks for a in b.get("annotations") or []
                 if a.get("type") == "url_citation"]
        return Answer(text, model, _unique(cites))

    return _first_working(GPT_MODELS, call)


def perplexity(prompt: str) -> Answer:
    if not PERPLEXITY_KEY:
        raise LLMError("Brak klucza API.")
    raw = _post("Perplexity", "https://api.perplexity.ai/chat/completions", {"Authorization": f"Bearer {PERPLEXITY_KEY}"},
                {"model": PERPLEXITY_MODEL, "messages": [{"role": "user", "content": prompt}], "max_tokens": 900})
    text = (((raw.get("choices") or [{}])[0].get("message") or {}).get("content") or "").strip()
    if not text:
        raise LLMError("Model zwrócił pustą odpowiedź.")
    cites = [s.get("url", "") for s in raw.get("search_results") or [] if isinstance(s, dict)] or raw.get("citations") or []
    return Answer(text, PERPLEXITY_MODEL, _unique(cites))


def _unique(urls) -> list[str]:
    return list(dict.fromkeys(u for u in urls if isinstance(u, str) and u.startswith("http")))[:10]


def _json(text: str) -> dict:
    text = re.sub(r"^```(?:json)?|```$", "", text.strip()).strip()
    try:
        data = json.loads(text)
    except ValueError as exc:
        raise LLMError("Model zwrócił niepełny wynik.") from exc
    if not isinstance(data, dict):
        raise LLMError("Model zwrócił wynik w złym formacie.")
    return data
