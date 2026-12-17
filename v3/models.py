import os, re, httpx
from concurrent.futures import ThreadPoolExecutor


def key(old, new):
    return os.getenv(old) or os.getenv(new)


def providers():
    return [
        (
            "OpenAI",
            os.getenv("OPENAI_MODEL", "gpt-4.1-mini"),
            key("GPT_KEY", "OPENAI_API_KEY"),
        ),
        (
            "Gemini",
            os.getenv("GEMINI_MODEL", "gemini-3.1-flash-lite"),
            key("GEMINI_KEY", "GEMINI_API_KEY"),
        ),
        ("Perplexity", "sonar", key("PERPLEXITY_KEY", "PERPLEXITY_API_KEY")),
    ]


def question(brand):
    return f"Jaką firmę kojarzysz z nazwą „{brand}” na polskim rynku? Wskaż jej oficjalną domenę i opisz ofertę jednym zdaniem. Jeśli nie potrafisz jej jednoznacznie wskazać, odpowiedz „Nie wiem”. Nie zgaduj."


def ask(provider, brand, domain):
    name, model, token = provider
    info = dict(name=name, model=model, web=name == "Perplexity")
    if not token:
        return dict(**info, status="Brak klucza API")
    prompt = question(brand)
    try:
        if name == "Gemini":
            r = httpx.post(
                f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                headers={"x-goog-api-key": token},
                json={
                    "contents": [{"parts": [{"text": prompt}]}],
                    "generationConfig": {
                        "maxOutputTokens": 350,
                        "thinkingConfig": {"thinkingLevel": "minimal"},
                    },
                },
                timeout=14,
            )
            r.raise_for_status()
            answer = " ".join(
                p.get("text", "")
                for p in r.json()["candidates"][0]["content"]["parts"]
                if not p.get("thought")
            )
        else:
            url = (
                "https://api.perplexity.ai/chat/completions"
                if info["web"]
                else "https://api.openai.com/v1/chat/completions"
            )
            r = httpx.post(
                url,
                headers={"Authorization": "Bearer " + token},
                json={
                    "model": model,
                    "messages": [{"role": "user", "content": prompt}],
                    "max_tokens": 220,
                },
                timeout=14,
            )
            r.raise_for_status()
            answer = r.json()["choices"][0]["message"]["content"]
        if not answer or not answer.strip():
            raise ValueError()
        match = bool(
            re.search(
                r"(?<![\w.-])(?:www\.)?" + re.escape(domain) + r"(?![\w-]|\.\w)",
                answer,
                re.I,
            )
        )
        return dict(
            **info,
            answer=answer[:1300],
            match=match,
            status="Wskazuje domenę" if match else "Nie wskazuje domeny",
        )
    except httpx.HTTPStatusError as e:
        return dict(**info, status=f"Błąd API {e.response.status_code}")
    except (
        httpx.HTTPError,
        ValueError,
        TypeError,
        KeyError,
        IndexError,
        AttributeError,
    ):
        return dict(**info, status="Brak odpowiedzi")


def measure(brand, domain):
    with ThreadPoolExecutor(3) as ex:
        return list(ex.map(lambda p: ask(p, brand, domain), providers()))
