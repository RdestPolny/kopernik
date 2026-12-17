"""Czy modele AI znają firmę i czy ją polecają. Sześć krótkich zapytań na audyt.

„Znają”: Gemini i ChatGPT odpowiadają z pamięci, bez internetu. Perplexity zawsze szuka w sieci.
„Polecają”: pytanie klienta bez nazwy firmy, z internetem. Wzmiankę i źródła wykrywa kod.
"""
import re
from concurrent.futures import ThreadPoolExecutor

from . import llm
from .net import registrable
from .page import Page, node_types, squash

MODELS = {"gemini": "Gemini", "chatgpt": "ChatGPT", "perplexity": "Perplexity"}
UNKNOWN = re.compile(r"nie (?:mam|posiadam|znam|znalaz|udało|dysponuję|jest mi znan)|brak(?:uje)? (?:mi )?(?:wiarygodnych )?informacji", re.I)
KNOWN_POINTS = {"known": 1.0, "partial": 0.5, "wrong": 0.0, "unknown": 0.0}


def name_of(home: Page, domain: str) -> str:
    for node in home.schema:
        if any(re.search(r"organization|business|corporation|store", t) for t in node_types(node)) and node.get("name"):
            return squash(node["name"])[:80]
    if home.site_name:
        return home.site_name[:80]
    parts = [p.strip() for p in re.split(r"\s[|–—-]\s", home.title) if p.strip()]
    stem = _plain(domain.split(".")[0])
    return next((p for p in parts if stem and stem in _plain(p) and len(p) < 50), domain)


def _ask(calls: dict) -> dict[str, dict]:
    """{model: funkcja} → {model: odpowiedź albo opis błędu}. Awaria jednego modelu nie psuje reszty."""
    def run(call) -> dict:
        try:
            answer = call()
            return {"available": True, "text": answer.text, "model": answer.model, "citations": answer.citations}
        except llm.LLMError as exc:
            return {"available": False, "error": str(exc)}
    with ThreadPoolExecutor(3) as pool:
        futures = {name: pool.submit(run, call) for name, call in calls.items()}
        return {name: f.result() for name, f in futures.items()}


def knowledge(name: str, domain: str) -> dict[str, dict]:
    who = f"{name} ({domain})" if name != domain else domain
    prompt = (f"Co wiesz o firmie {who}? Napisz w 3–5 zdaniach po polsku: czym się zajmuje, dla kogo, gdzie działa i z czego "
              "jest znana. Jeśli jej nie znasz, napisz wprost, że nie masz informacji. Nie zgaduj na podstawie nazwy.")
    out = _ask({"gemini": lambda: llm.gemini(prompt, max_tokens=1500), "chatgpt": lambda: llm.chatgpt(prompt),
                "perplexity": lambda: llm.perplexity(prompt)})
    for key, row in out.items():
        row["text"] = without_links(row.get("text") or "")
        row |= {"question": prompt.split(" Napisz w")[0], "source": "web_search" if key == "perplexity" else "training_data"}
    return out


def recommendations(question: str, name: str, domain: str) -> dict[str, dict]:
    prompt = f"{question}\n\nOdpowiedz po polsku. Podaj 3–6 konkretnych propozycji z nazwy i jednym zdaniem uzasadnij każdą."
    out = _ask({"gemini": lambda: llm.gemini(prompt, search=True, max_tokens=2500),
                "chatgpt": lambda: llm.chatgpt(prompt, search=True), "perplexity": lambda: llm.perplexity(prompt)})
    for row in out.values():
        row |= {"question": question, "source": "web_search", "text": without_links(row.get("text") or "")}
        if row["available"]:
            row["mentioned"] = mentions(row["text"], name, domain)
            row["cited"] = any(registrable(c) == registrable("https://" + domain) for c in row["citations"])
    return out


def _plain(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", text.lower().translate(str.maketrans("ąćęłńóśźż", "acelnoszz")))


def without_links(text: str) -> str:
    """Źródła pokazujemy osobno, więc z treści znikają przypisy, a ze zwykłych linków zostaje sam tekst."""
    text = re.sub(r"\s*\((?:\[[^\]]*\]\(https?://[^)\s]+\)[,;\s]*)+\)", "", text)
    return re.sub(r"\[([^\]]*)\]\(https?://[^)\s]+\)", r"\1", text)


def mentions(text: str, name: str, domain: str) -> bool:
    """Nazwa jako osobne słowa albo domena. Sam rdzeń domeny bywa zwykłym słowem („strategiczni”)."""
    if domain.lower() in text.lower():
        return True
    words = re.sub(r"\b(?:sp\.? z o\.?\s?o\.?|s\.?a\.?|sp\.? ?k\.?|ltd|gmbh)(?=\W|$)", "", name, flags=re.I).strip(" .,")
    label = domain.split(".")[0]
    # „Sklep elektroniczny Botland” to opis z marką w środku, a modele piszą samo „Botland”.
    if any(w.islower() and len(w) > 3 for w in words.split()):
        words = next((w for w in words.split() if _plain(w) == _plain(label)), words)
    return len(_plain(words)) >= 3 and bool(re.search(rf"(?<!\w){re.escape(words)}(?!\w)", text, 0 if len(words.split()) == 1 else re.I))


def summary(known: dict, recommended: dict, verdicts: dict[str, dict], extra: dict) -> dict:
    """Wynik 0–100: połowa za rozpoznawalność, połowa za polecanie. Niedostępne modele nie liczą się."""
    statuses = {}
    for key, row in known.items():
        if row["available"]:
            status = (verdicts.get(key) or {}).get("status") or ("unknown" if UNKNOWN.search(row["text"]) else "")
            if status:
                row["verdict"] = statuses[key] = status
                row["verdict_reason"] = (verdicts.get(key) or {}).get("reason", "")
    parts = [100 * sum(KNOWN_POINTS[s] for s in statuses.values()) / len(statuses)] if statuses else []
    live = {k: r for k, r in recommended.items() if r["available"]}
    if live:
        parts.append(100 * sum(1 if r["mentioned"] else 0.5 if r["cited"] else 0 for r in live.values()) / len(live))
    known_by = [MODELS[k] for k, s in statuses.items() if s in ("known", "partial")]
    named_by = [MODELS[k] for k, r in live.items() if r["mentioned"]]
    if not parts:
        return {"available": False}
    sentences = []
    if statuses:
        sentences.append(f"Firmę rozpoznaje {len(known_by)} z {len(statuses)} sprawdzonych modeli.")
    if live:
        sentences.append(f"W odpowiedzi na pytanie klienta poleca ją {len(named_by)} z {len(live)}.")
    return {"available": True, "ai_brand_score": round(sum(parts) / len(parts)), "score_rationale": " ".join(sentences),
            "brand_known_by": known_by, "brand_recommended_by": named_by, "gaps": (extra.get("brand_gaps") or [])[:3],
            "recommendation": extra.get("brand_recommendation") or ""}
