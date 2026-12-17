"""Kto co widzi. Serwer wysyła pełny raport tylko z ważnym podpisem albo PRO_TOKEN.

Zwykły użytkownik dostaje skrót: wynik, oceny kategorii, diagnozę, odpowiedzi modeli
o firmie i kilka najważniejszych błędów. Reszty nie ma w odpowiedzi, więc nie da się
jej odsłonić w przeglądarce.
"""
import hashlib
import hmac
from urllib.parse import quote

from . import store
from .config import PRO_TOKEN, PUBLIC_BASE_URL, UNLOCK_SECRET

FREE_TOP = 3        # błędów z całego raportu
FREE_PER_GROUP = 1  # błąd z każdej kategorii


def sign(domain: str) -> str:
    return hmac.new(UNLOCK_SECRET.encode(), domain.encode(), hashlib.sha256).hexdigest()[:32]


def is_pro(token: str) -> bool:
    return bool(PRO_TOKEN and token) and hmac.compare_digest(PRO_TOKEN.encode(), token.encode())


def is_unlocked(domain: str, signature: str) -> bool:
    return bool(domain and signature) and hmac.compare_digest(sign(domain).encode(), signature.encode())


def unlock_link(domain: str) -> str:
    return f"{PUBLIC_BASE_URL}/?d={quote(domain)}&t={sign(domain)}"


def view(result: dict, full: bool) -> dict:
    if full:
        return {**result, "access": "full", "unlock": sign(result["domain"])}
    items = {i["id"]: i for i in result["factor_index"]}
    shown = [i for i in result["top_issues"] if i in items][:FREE_TOP]
    for group in result["meta"]["group_order"]:
        weak = sorted((i for i in items.values() if i["group"] == group and i["priority"] > 0), key=lambda i: -i["priority"])
        shown += [i["id"] for i in weak[:FREE_PER_GROUP] if i["id"] not in shown]
    locked = {g: {"issues": sum(i["group"] == g and i["status"] in ("missing", "partial") and i["id"] not in shown for i in items.values()),
                  "ok": sum(i["group"] == g and i["status"] == "ok" for i in items.values())} for g in result["meta"]["group_order"]}
    keys = ("url", "domain", "timestamp", "homepage_title", "scores", "brand_perception", "brand_gaps", "senuto_aio", "partial")
    overview = result["overview"]
    return {
        **{k: result.get(k) for k in keys}, "access": "teaser",
        "factor_index": [items[i] for i in shown], "top_issues": shown[:FREE_TOP],
        "overview": {**overview, "priorities": overview["priorities"][:FREE_TOP]},
        "page_audits": [{k: p[k] for k in ("url", "title", "page_type", "page_type_label", "html_checks_summary")} for p in result["page_audits"]],
        "fan_out": {"coverage": result["fan_out"]["coverage"], "total": len(result["fan_out"]["queries"])},
        "locked": {"groups": locked, "content_gaps": len(result["synthesis"]["content_gaps"])},
        "meta": {k: result["meta"][k] for k in ("group_order", "group_labels", "group_weights", "scoring_version")}}


def pick_fields(result: dict, fields: str) -> dict:
    keys = [k.strip() for k in fields.split(",") if k.strip()]
    return {k: result.get(k) for k in keys} if keys else result


def within_limit(name: str, who: str, day: str, limit: int) -> bool:
    """Dzienny licznik. Adres IP trafia do bazy tylko jako skrót."""
    digest = hashlib.sha256(f"{UNLOCK_SECRET}:{who}".encode()).hexdigest()[:20]
    return store.increment("limits", f"{day}_{name}_{digest}") <= limit
