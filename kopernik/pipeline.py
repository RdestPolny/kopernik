"""Przebieg audytu: próbka stron → sprawdzenia w kodzie i w modelach → wynik → podsumowanie."""
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import datetime, timezone
from typing import Callable

from . import brand, checks, external, judge, net, scoring
from .catalog import AI_FACTORS, FACTORS, GROUPS
from .config import SCORING_VERSION, log
from .llm import LLMError
from .sample import LABELS, Site, discover, pick

Progress = Callable[[int, str], None]
NOT_JUDGED = (None, "Nie udało się ocenić tego elementu. Uruchom audyt ponownie później.")


def run(url: str, picks: list[dict] | None = None, progress: Progress = lambda pct, msg: None) -> dict:
    """Pełny wynik audytu. Rzuca TargetError, gdy strony nie da się odczytać."""
    progress(5, "Otwieram stronę i szukam mapy podstron…")
    site = discover(url)
    progress(15, f"Znalezione adresy: {len(site.found)}. Wybieram po jednej stronie każdego typu…")
    pick(site, picks)
    # Drugi warunek łapie zapory, które zamiast błędu zwracają stronę z weryfikacją.
    if len(site.pages) < 3 and (site.unread >= 2 or not picks and len(site.found) >= 10):
        # Ocena samej strony głównej byłaby zawyżona, bo znikają z niej wymagania dla oferty i artykułów.
        raise net.TargetError("Serwer tej strony odrzuca pobieranie podstron, więc wynik byłby niemiarodajny. "
                              "Spróbuj ponownie za kilka minut.")
    domain = net.domain_key(url)
    name = brand.name_of(site.home, domain)
    kinds = ", ".join(dict.fromkeys(LABELS[p.kind].lower() for p in site.pages))
    progress(30, f"Sprawdzam {checks.plural(len(site.pages), 'stronę', 'strony', 'stron')}: {kinds}…")

    with ThreadPoolExecutor(8) as pool:
        money = next((p for k in ("service", "product") for p in site.pages if p.kind == k), None)
        speed = {i: pool.submit(external.pagespeed, p.url) for i, p in enumerate(site.pages) if p is site.home or p is money}
        llms = pool.submit(net.fetch, site.base + "/llms.txt", timeout=6, max_bytes=200_000)
        senuto = pool.submit(external.senuto, domain)
        known = pool.submit(brand.knowledge, name, domain)
        rated = pool.submit(judge.pages, site.pages)
        profile = pool.submit(_profile_and_recommendations, site, name, domain)

        verdicts = _code_verdicts(site)
        verdicts["llms_txt", None] = _llms_txt(llms.result())
        progress(45, "Pytam Gemini, ChatGPT i Perplexity, czy znają firmę…")
        failed = ["część podstron"] if site.unread and len(site.pages) < 4 else []
        ratings = _or_none(rated, "ocena treści", failed) or {}
        progress(65, "Oceniam treść, wiarygodność i klastry tematyczne…")
        about, recommended = profile.result()
        if about is None:
            failed.append("klastry i pytania")
        for i, future in speed.items():
            for fid, verdict in external.speed_verdicts(future.result()).items():
                verdicts[fid, i] = verdict
        known_rows, aio = known.result(), senuto.result()

    for i, page in enumerate(site.pages):
        for factor in AI_FACTORS:
            if page.kind in factor.kinds:
                verdicts[factor.id, i] = ratings.get((factor.id, i), NOT_JUDGED)
    by_site = judge.site_verdicts(about) if about else {}
    for fid in ("clusters", "offer_support", "question_coverage"):
        verdicts[fid, None] = by_site.get(fid, NOT_JUDGED)

    progress(80, "Liczę wynik i piszę podsumowanie…")
    items = scoring.factor_index(site, verdicts)
    groups = scoring.group_scores(items)
    scores = scoring.overall(groups, scoring.caps(items, site))
    issues = scoring.top_issues(items)
    about = about or {}
    text = _overview(domain, about, scores, issues, known_rows, failed)
    valid = {v.get("model", "").lower(): v for v in text.pop("verdicts", [])}
    queries = about.get("queries") or []
    result = {
        "url": site.home.url, "domain": domain, "timestamp": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "homepage_title": site.home.title, "company": {"name": name, **{k: v for k, v in (about.get("company") or {}).items() if v}},
        "discovery_source": site.source, "scores": scores, "factor_index": items, "top_issues": [i["id"] for i in issues[:5]],
        "page_audits": [_page_row(p, items) for p in site.pages],
        "domain_technical": {
            "scores": {i["id"]: i["score"] for i in items if i["is_domain"] and i["group"] == "technical"},
            "robots": {"status": site.robots.status if site.robots else 0}, "sitemap": {"urls": len(site.found), "files": site.sitemaps[:10],
                                                                                        "truncated": site.truncated}},
        "topical": {"clusters": [{"name": c["name"], "articles": len(c["articles"])} for c in about.get("clusters") or []],
                    "offers": [{"name": o["name"], "articles": len(o["articles"])} for o in about.get("offers") or []],
                    "articles": len(site.urls("article"))},
        "fan_out": {"question": about.get("buyer_question", ""), "audited_url": site.base, "coverage": judge.coverage(queries), "queries": queries},
        "synthesis": {"top_recommendations": text["priorities"], "content_gaps": (about.get("content_gaps") or [])[:5]},
        "overview": {k: text[k] for k in ("headline", "summary", "priorities")},
        "brand_perception": {k: {"training": known_rows[k], "web": recommended.get(k) or {"available": False, "error": "Nie zadano pytania."}}
                             for k in brand.MODELS},
        "brand_gaps": brand.summary(known_rows, recommended, {k: valid[v.lower()] if v.lower() in valid else valid.get(k, {})
                                                              for k, v in brand.MODELS.items()}, text),
        "senuto_aio": aio, "partial": bool(failed),
        "meta": {"scoring_version": SCORING_VERSION, "group_order": list(GROUPS), "group_labels": {g: v[0] for g, v in GROUPS.items()},
                 "group_weights": {g: v[1] for g, v in GROUPS.items()}, "failed": failed}}
    progress(98, "Zapisuję raport…")
    return result


def _code_verdicts(site: Site) -> scoring.Verdicts:
    """Awaria pojedynczego sprawdzenia ukrywa jeden czynnik, a nie cały raport."""
    out: scoring.Verdicts = {}
    for factor in FACTORS:
        check = getattr(checks, factor.id, None)
        if factor.ask or check is None:
            continue
        for i, page in [(None, None)] if not factor.kinds else [(i, p) for i, p in enumerate(site.pages) if p.kind in factor.kinds]:
            try:
                out[factor.id, i] = check(page, site) if page else check(site)
            except Exception:  # noqa: BLE001
                log.exception("Sprawdzenie %s nie powiodło się", factor.id)
                out[factor.id, i] = NOT_JUDGED
    return out


def _llms_txt(res: net.Response) -> tuple[int | None, str]:
    found = res.ok and "<html" not in res.text[:600].lower() and len(res.text.strip()) > 20
    return (2, "Plik jest dostępny.") if found else (0, "Pliku nie ma. Nie wpływa to na wynik.")


def _or_none(future: Future, what: str, failed: list[str]):
    try:
        return future.result()
    except LLMError as exc:
        log.warning("%s: %s", what, exc)
        failed.append(what)
        return None


def _profile_and_recommendations(site: Site, name: str, domain: str) -> tuple[dict | None, dict]:
    try:
        about = judge.site(site)
    except LLMError as exc:
        log.warning("profil strony: %s", exc)
        return None, {}
    question = (about.get("buyer_question") or "").strip()
    # Pytanie z nazwą firmy dałoby fałszywie dobry wynik.
    if not question or brand.mentions(question, name, domain):
        return about, {}
    return about, brand.recommendations(question, name, domain)


def _overview(domain: str, about: dict, scores: dict, issues: list[dict], known: dict, failed: list[str]) -> dict:
    labels = {GROUPS[g][0]: s for g, s in scores["category"].items() if s is not None}
    answers = {brand.MODELS[k]: r["text"][:900] for k, r in known.items() if r["available"]}
    try:
        text = judge.overview(domain, about.get("company") or {}, scores["overall"], labels, issues, answers)
    except LLMError as exc:
        log.warning("podsumowanie: %s", exc)
        failed.append("podsumowanie")
        text = {}
    allowed = {i["id"] for i in issues}
    text["priorities"] = [p for p in text.get("priorities") or [] if p.get("id") in allowed][:5] or [
        {"id": i["id"], "title": i["label"], "rationale": i["note"], "outcome": ""} for i in issues[:5]]
    weakest = min(labels, key=labels.get) if labels else ""
    text.setdefault("headline", f"Strona ma {scores['overall']} na 100 punktów gotowości na wyszukiwarki AI.")
    text.setdefault("summary", f"Najsłabszy obszar to {weakest} ({labels[weakest]}/100)." if weakest else "")
    if scores["cap_reason"]:
        text["summary"] = f"{scores['cap_reason']} {text['summary']}".strip()
    return text


def _page_row(page, items: list[dict]) -> dict:
    mine = [(r["score"], i["impact"]) for i in items for r in i["observations"] if r["url"] == page.url and r["score"] is not None]
    weight = sum(w for _, w in mine)
    return {"url": page.url, "title": page.title, "page_type": page.kind, "page_type_label": LABELS[page.kind],
            "score": round(100 * sum(s / 2 * w for s, w in mine) / weight) if weight else None,
            "html_checks_summary": {"word_count": page.words, "schema_types": sorted(page.schema_types)[:8]}}
