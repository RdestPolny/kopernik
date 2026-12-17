"""Opcjonalne dane z PageSpeed Insights i Senuto. Każda awaria kończy się brakiem sekcji, nie audytu."""
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date

import requests

from .config import (PAGESPEED_KEY, SENUTO_BEARER_TOKEN, SENUTO_COUNTRY_ID, SENUTO_EMAIL, SENUTO_PASSWORD, log)

SENUTO = "https://api.senuto.com/api"
REPORTS = SENUTO + "/visibility_analysis/reports"
_token = {"value": "", "until": 0.0}


def pagespeed(url: str) -> dict | None:
    """{score, lcp_s, cls} dla telefonu albo None."""
    if not PAGESPEED_KEY:
        return None
    try:
        res = requests.get("https://www.googleapis.com/pagespeedonline/v5/runPagespeed", timeout=(8, 60),
                           params={"url": url, "strategy": "mobile", "category": "performance", "key": PAGESPEED_KEY})
        res.raise_for_status()
        data = res.json()["lighthouseResult"]
        audits = data["audits"]
        return {"score": round(data["categories"]["performance"]["score"] * 100),
                "lcp_s": round(audits["largest-contentful-paint"]["numericValue"] / 1000, 1),
                "cls": round(audits["cumulative-layout-shift"]["numericValue"], 2)}
    except (requests.RequestException, KeyError, TypeError, ValueError) as exc:
        log.warning("PageSpeed: %s", type(exc).__name__)  # bez treści: adres zawiera klucz
        return None


def speed_verdicts(data: dict | None) -> dict[str, tuple[int | None, str]]:
    if not data:
        return {k: (None, "Google PageSpeed nie zwrócił pomiaru.") for k in ("perf_score", "lcp", "cls")}

    def rate(value, good, fair) -> int:
        return 2 if value <= good else int(value <= fair)
    return {"perf_score": (rate(-data["score"], -80, -50), f"Wynik {data['score']}/100 na telefonie."),
            "lcp": (rate(data["lcp_s"], 2.5, 4), f"Główna treść po {data['lcp_s']} s w teście na telefonie.".replace(".", ",", 1)),
            "cls": (rate(data["cls"], 0.1, 0.25), f"Przesunięcie układu: {data['cls']}.".replace(".", ",", 1))}


def _senuto_token() -> str:
    if SENUTO_BEARER_TOKEN or not (SENUTO_EMAIL and SENUTO_PASSWORD):
        return SENUTO_BEARER_TOKEN
    if _token["until"] < time.time():
        res = requests.post(SENUTO + "/users/token", headers={"Lang": "pl-PL"}, timeout=12,
                            json={"email": SENUTO_EMAIL, "password": SENUTO_PASSWORD})
        res.raise_for_status()
        _token.update(value=res.json()["data"]["token"], until=time.time() + 28 * 86400)
    return _token["value"]


def senuto(domain: str) -> dict | None:
    """Liczba fraz z AI Overviews i fraz, w których domena jest cytowana, plus trzech konkurentów."""
    try:
        token = _senuto_token()
        if not token:
            return None
        headers = {"Authorization": f"Bearer {token}", "Lang": "pl-PL"}

        def query(host: str) -> dict:
            return {"domain": host, "fetch_mode": "topLevelDomain", "country_id": SENUTO_COUNTRY_ID}

        def stats(host: str) -> dict | None:
            res = requests.get(REPORTS + "/dashboard/getDomainStatistics", headers=headers, params=query(host), timeout=15)
            res.raise_for_status()
            raw = (res.json().get("data") or {}).get("statistics") or {}
            pick = {k: v.get("recent_value") if isinstance(v, dict) else v
                    for k, v in ((k, raw.get(k)) for k in ("aio_keywords", "aio_visible_keywords", "visibility"))}
            return {"domain": host, **pick} if pick["aio_visible_keywords"] is not None else None

        me = stats(domain)
        if not me:
            return None
        block = {**me, "source": "senuto-api", "fetched_at": date.today().isoformat()}
        try:
            res = requests.post(REPORTS + "/competitors/getData", headers=headers, data={**query(domain), "limit": 20}, timeout=15)
            res.raise_for_status()
            rows = [r for r in res.json().get("data") or [] if r.get("domain") and not r.get("is_main_domain")]
            rows.sort(key=lambda r: r.get("common_keywords") or 0, reverse=True)
            with ThreadPoolExecutor(3) as pool:
                block["competitors"] = [c for c in pool.map(stats, [r["domain"] for r in rows[:3]]) if c]
        except (requests.RequestException, ValueError, TypeError, AttributeError) as exc:
            log.warning("Senuto, konkurenci: %s", type(exc).__name__)
        return block
    except (requests.RequestException, ValueError, KeyError, TypeError, AttributeError) as exc:
        log.warning("Senuto: %s", type(exc).__name__)
        return None
