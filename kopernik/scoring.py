"""Z ocen czynników robi wynik 0–100. Jedyne miejsce, w którym powstaje liczba.

Ocena 0/1/2 daje 0/50/100% punktów. Czynnik strony to średnia z ocenianych stron, kategoria
to średnia czynników ważona wpływem, a wynik to średnia kategorii ważona z catalog.GROUPS.
Niesprawdzone (None) wypada z licznika i mianownika. Błędy, które odcinają stronę od AI,
ograniczają wynik z góry, bo reszta punktów nic wtedy nie daje.
"""
from .catalog import BY_ID, FACTORS, GROUPS, STATUS_LABELS
from .sample import LABELS, Site

MIN_COVERAGE = 0.5      # poniżej połowy sprawdzonej wagi nie podajemy wyniku kategorii
Verdicts = dict[tuple[str, int | None], tuple[int | None, str]]


def factor_index(site: Site, verdicts: Verdicts) -> list[dict]:
    items = []
    for f in FACTORS:
        rows = []
        targets = [(None, None)] if not f.kinds else [(i, p) for i, p in enumerate(site.pages) if p.kind in f.kinds]
        for i, page in targets:
            if (f.id, i) not in verdicts:
                continue
            score, note = verdicts[f.id, i]
            status = {2: "ok", 1: "partial", 0: "missing"}.get(score, "unknown")
            rows.append({"url": page.url if page else site.base, "page_type": page.kind if page else "domain",
                         "page_type_label": LABELS[page.kind] if page else "Cała domena", "scope": "page" if page else "domain",
                         "score": score, "status": status, "status_label": STATUS_LABELS.get(status, "Nie sprawdzono"), "note": note})
        if not targets:
            continue
        scores = [r["score"] for r in rows if r["score"] is not None]
        avg = sum(scores) / len(scores) if scores else None
        status = "unknown" if avg is None else "ok" if avg >= 1.75 else "partial" if avg >= 0.5 else "missing"
        if not f.impact and status != "ok":
            status = "info"
            for row in rows:
                row |= {"status": "info", "status_label": STATUS_LABELS["info"]}
        items.append({
            "id": f.id, "label": f.label, "label_fail": f.fail, "group": f.group, "group_label": GROUPS[f.group][0],
            "impact": f.impact, "effort": f.effort, "is_domain": not f.kinds,
            "detail": {"what": f.what, "why": f.why, "how_to_fix": f.fix, "code_example": f.example},
            "observations": sorted(rows, key=lambda r: (r["score"] is None, r["score"] or 0)),
            "score": None if avg is None else round(avg, 2), "status": status,
            "priority": 0})
    for group, (_, weight) in GROUPS.items():
        total = sum(i["impact"] for i in items if i["group"] == group and i["score"] is not None)
        for item in items:
            if item["group"] == group and item["status"] in ("missing", "partial"):
                # Ile punktów całego wyniku zabiera ten błąd. Przy podobnej stracie wygrywa łatwiejsza poprawka.
                lost = weight * item["impact"] / total * (1 - item["score"] / 2)
                item["priority"] = round(lost / (1 + 0.15 * (item["effort"] - 1)), 2)
    return items


def group_scores(items: list[dict]) -> dict[str, int | None]:
    out = {}
    for group in GROUPS:
        mine = [i for i in items if i["group"] == group and i["impact"]]
        known = [i for i in mine if i["score"] is not None]
        weight, total = sum(i["impact"] for i in known), sum(i["impact"] for i in mine)
        out[group] = round(100 * sum(i["score"] / 2 * i["impact"] for i in known) / weight) \
            if weight and weight >= MIN_COVERAGE * total else None
    return out


def caps(items: list[dict], site: Site) -> list[tuple[int, str]]:
    by_id = {i["id"]: i for i in items}

    def home(factor: str) -> int | None:
        rows = by_id.get(factor, {}).get("observations") or []
        return next((r["score"] for r in rows if r["url"] == site.home.url), None)
    out = []
    if home("indexable") == 0:
        out.append((30, "strona główna jest wykluczona z indeksu lub zabrania pokazywania fragmentów"))
    bots = (by_id.get("ai_search_bots", {}).get("observations") or [{}])[0]
    if bots.get("score") == 0 and "Googlebot" in bots["note"] and "OAI-SearchBot" in bots["note"]:
        out.append((35, "robots.txt blokuje zarówno Google, jak i wyszukiwarkę ChatGPT"))
    if home("content_without_js") == 0:
        out.append((45, "treści strony głównej nie widać bez JavaScriptu"))
    return sorted(out)


def overall(groups: dict[str, int | None], limits: list[tuple[int, str]]) -> dict:
    known = {g: s for g, s in groups.items() if s is not None}
    weight = sum(GROUPS[g][1] for g in known)
    raw = round(sum(s * GROUPS[g][1] for g, s in known.items()) / weight) if weight else 0
    limit = limits[0] if limits and limits[0][0] < raw else None
    return {"overall": limit[0] if limit else raw, "raw_overall": raw, "category": groups,
            "cap_reason": f"Wynik ograniczony do {limit[0]}, bo {limit[1]}." if limit else ""}


def top_issues(items: list[dict], limit: int = 8) -> list[dict]:
    weak = [i for i in items if i["priority"] > 0 and BY_ID[i["id"]].impact >= 2]
    weak.sort(key=lambda i: (-i["priority"], i["label"]))
    return [{"id": i["id"], "label": i["label_fail"] if i["status"] == "missing" else i["label"] + ": częściowo",
             "note": i["observations"][0]["note"], "why": i["detail"]["why"]} for i in weak[:limit]]
