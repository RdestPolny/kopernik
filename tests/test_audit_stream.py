"""E2E audit_stream z zamockowanym I/O: sprawdza, ze zrownoleglenie nie zgubilo
zadnej sekcji wyniku ani zaleznosci danych, i mierzy wall-clock vs wersja sekwencyjna."""
import os, sys, json, time, types
os.environ.setdefault("FIRECRAWL_KEY", "x")
os.environ.setdefault("GEMINI_KEY", "x")
os.environ.setdefault("PAGESPEED_KEY", "x")
sys.path.insert(0, "/sessions/intelligent-youthful-mccarthy/mnt/Kopernik")
import main  # noqa: E402

LAT = {"psi": 4.0, "gemini_page": 3.0, "gemini_other": 1.5, "scrape": 2.0,
       "sitemap": 1.0, "nav": 1.0, "perplexity": 1.5, "openai": 1.5, "senuto": 1.0}
order = []          # kolejnosc rozpoczecia zadan — do wykrycia serializacji
concurrent = {"now": 0, "max": 0}
import threading
_lk = threading.Lock()


active = {}          # kind -> ile aktualnie w locie
overlaps = set()     # pary rodzajow, ktore realnie nachodzily na siebie w czasie


def _busy(kind, secs):
    with _lk:
        order.append(kind)
        concurrent["now"] += 1
        concurrent["max"] = max(concurrent["max"], concurrent["now"])
        active[kind] = active.get(kind, 0) + 1
        for other, n in active.items():
            if n > 0 and other != kind:
                overlaps.add(tuple(sorted((kind, other))))
    time.sleep(secs)
    with _lk:
        concurrent["now"] -= 1
        active[kind] -= 1


HTML = """<!doctype html><html lang="pl"><head><title>Tytul strony</title>
<meta name="description" content="Opis strony"><link rel="canonical" href="https://x.pl/">
<script type="application/ld+json">{"@type":"Organization","name":"X"}</script></head>
<body><h1>Naglowek</h1><main><p>Tresc strony o uslugach.</p><img src="a.webp" alt="opis"></main>
<nav><a href="/usluga/">Usluga</a><a href="/o-nas/">O nas</a><a href="/blog/wpis/">Wpis</a>
<a href="/kontakt/">Kontakt</a></nav></body></html>"""

FACTORS = json.dumps({f"f{i}": {"score": 2, "note": "obserwacja"} for i in range(20)})


def fake_gemini_post(payload, timeout=90, model=None, label="gemini"):
    _busy(f"gemini:{label}", LAT["gemini_page"] if label == "analyze_page" else LAT["gemini_other"])
    if label == "analyze_page":
        body = FACTORS
    elif label == "fan_out":
        body = json.dumps({"queries": [{"query": "q", "coverage": "full", "gap_note": "", "elsewhere_url": ""}]})
    elif label == "verify_picks":
        body = json.dumps({"selected": [
            {"url": "https://x.pl/usluga/", "page_type": "service", "reason": "r"},
            {"url": "https://x.pl/o-nas/", "page_type": "about", "reason": "r"},
            {"url": "https://x.pl/blog/wpis/", "page_type": "article", "reason": "r"},
            {"url": "https://x.pl/kontakt/", "page_type": "contact", "reason": "r"}]})
    elif label == "synthesize_findings":
        body = json.dumps({"top_recommendations": [{"title": "T", "why": "w", "how": "h"}],
                           "content_gaps": ["luka"], "overall_assessment": "ocena"})
    elif label == "client_mode":
        body = json.dumps({"client_verdict": "v", "client_recommendations": [],
                           "client_content_gaps": [], "client_next_step": "s"})
    elif label == "strategic_overview":
        body = json.dumps({"headline": "H", "summary": "S", "priorities": [{"title": "P"}]})
    elif label == "brand_gaps":
        body = json.dumps({"ai_brand_score": 50, "rationale": "r", "recommendation": "rec",
                           "strengths": [], "weaknesses": [], "opportunities": []})
    else:
        body = "Firma X to agencja."
    return ({"candidates": [{"content": {"parts": [{"text": body}]}, "finishReason": "STOP"}],
             "usageMetadata": {"promptTokenCount": 9000, "candidatesTokenCount": 1200,
                               "thoughtsTokenCount": 400}}, model or main.GEMINI_MODEL)


class Resp:
    def __init__(self, status=200, text="", content=b"", headers=None, js=None):
        self.status_code, self.text, self.content = status, text, content
        self.headers, self._js, self.url = headers or {}, js, "https://x.pl/"
    def json(self): return self._js if self._js is not None else {}
    def raise_for_status(self): pass


SITEMAP = ("""<?xml version="1.0"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">"""
           + "".join(f"<url><loc>https://x.pl/{s}</loc></url>"
                     for s in ("", "usluga/", "o-nas/", "blog/wpis/", "kontakt/", "cennik/"))
           + "</urlset>")


def fake_get(url, **kw):
    if "sitemap" in url:
        _busy("sitemap", LAT["sitemap"])
        return Resp(200, SITEMAP, SITEMAP.encode(), {"Content-Type": "application/xml"})
    if "robots.txt" in url:
        return Resp(200, "User-agent: *\nSitemap: https://x.pl/sitemap.xml\n", b"x")
    if "llms.txt" in url:
        return Resp(404, "", b"")
    if "pagespeedonline" in url:
        _busy("psi", LAT["psi"])
        return Resp(200, js={"lighthouseResult": {"categories": {"performance": {"score": 0.8}},
                    "audits": {"largest-contentful-paint": {"numericValue": 2000, "displayValue": "2 s"},
                               "cumulative-layout-shift": {"numericValue": 0.05, "displayValue": "0.05"},
                               "interaction-to-next-paint": {"numericValue": 150, "displayValue": "150 ms"},
                               "first-contentful-paint": {"numericValue": 1200, "displayValue": "1.2 s"},
                               "speed-index": {"numericValue": 2500, "displayValue": "2.5 s"},
                               "total-blocking-time": {"numericValue": 100, "displayValue": "100 ms"}}}})
    _busy("nav", LAT["nav"])
    return Resp(200, HTML, HTML.encode(), {"Content-Type": "text/html"})


def fake_head(url, **kw):
    return Resp(200, headers={"Content-Type": "text/html"})


def fake_post(url, **kw):
    if "firecrawl" in url:
        _busy("scrape", LAT["scrape"])
        return Resp(200, js={"success": True,
                             "data": {"markdown": "Tresc strony o uslugach. " * 400, "rawHtml": HTML,
                                      "html": HTML, "links": [],
                                      "metadata": {"title": "Tytul", "description": "Opis"}}})
    if "perplexity" in url:
        _busy("perplexity", LAT["perplexity"])
        return Resp(200, js={"choices": [{"message": {"content": "snippet"}}], "citations": []})
    if "openai" in url:
        _busy("openai", LAT["openai"])
        return Resp(200, js={"choices": [{"message": {"content": "odp"}}]})
    return Resp(200, js={})


main._gemini_post = fake_gemini_post
main._validate_public_http_url = lambda u: u  # brak DNS w sandboxie
main.requests = types.SimpleNamespace(
    get=fake_get, post=fake_post, head=fake_head,
    request=lambda m, u, **k: (fake_head(u, **k) if m == "HEAD" else
                               fake_post(u, **k) if m == "POST" else fake_get(u, **k)))
main.load_senuto_aio = lambda u: (_busy("senuto", LAT["senuto"]), {"available": False})[1]
main.save_report = lambda *a, **k: None
main.fixed_report_for = lambda u: None
main.PERPLEXITY_KEY = "x"
main.GPT_KEY = "x"

t0 = time.monotonic()
events = list(main.audit_stream("https://x.pl"))
elapsed = time.monotonic() - t0

kinds = [json.loads(e[len("data: "):]).get("step") for e in events]
done = [e for e in events if json.loads(e[len("data: "):]).get("step") == "done"]
assert done, f"brak eventu done; kinds={kinds}"
result = json.loads(done[-1][len("data: "):])["result"]

required = ["url", "scores", "dashboard", "factor_index", "page_audits", "domain_technical",
            "fan_out", "synthesis", "ai_snippet_preview", "brand_perception", "brand_gaps",
            "client_mode", "overview", "senuto_aio", "meta", "discovery_debug"]
missing = [k for k in required if k not in result]
assert not missing, f"brakuje sekcji: {missing}"

pa = result["page_audits"]
assert pa, "brak page_audits"
for p in pa:
    assert p["factors"] and "error" not in p["factors"], (p["url"], list(p["factors"])[:3])
    assert p["performance_scores"], f"brak performance_scores dla {p['url']} — PSI zgubione przy zrownolegleniu"
    assert p["factor_score_pct"] > 0 and p["tech_score_pct"] > 0, p["url"]

assert result["synthesis"].get("top_recommendations"), result["synthesis"]
assert result["overview"].get("headline"), result["overview"]
assert result["client_mode"].get("client_verdict"), result["client_mode"]
assert result["scores"].get("overall", 0) > 0, result["scores"]

seq = sum(LAT["psi"] * len(pa) + LAT["gemini_page"] * len(pa)) if False else (
    LAT["psi"] * len(pa) + LAT["gemini_page"] * len(pa) + LAT["gemini_other"] * 3)

print(f"OK: {len(events)} eventow SSE, {len(pa)} podstron, wynik {result['scores']['overall']}")
print(f"    wszystkie {len(required)} sekcji obecne, kazda strona ma czynniki + PSI + oba score'y")
print(f"    max rownoleglych zadan I/O: {concurrent['max']}")
print(f"    wall-clock: {elapsed:.1f}s   (sekwencyjnie te same zadania: ~{seq:.1f}s)")
print(f"    pierwsze 12 startow: {order[:12]}")

def overlapped(a, b):
    return tuple(sorted((a, b))) in overlaps


# To sa dokladnie te pary, ktore wczesniej byly sekwencyjne — kazda musi teraz nachodzic.
checks = [
    ("psi", "gemini:analyze_page", "PageSpeed x analiza per-URL"),
    ("psi", "gemini:fan_out", "PageSpeed x fan-out"),
    ("gemini:analyze_page", "gemini:fan_out", "analiza per-URL x fan-out"),
    ("gemini:analyze_page", "openai", "analiza per-URL x percepcja marki (OpenAI)"),
    ("psi", "perplexity", "PageSpeed x snippet AI"),
    ("sitemap", "nav", "discovery sitemapy x linki z nawigacji"),
    ("gemini:client_mode", "gemini:strategic_overview", "tryb klient x streszczenie"),
]
bad = [why for a, b, why in checks if not overlapped(a, b)]
for a, b, why in checks:
    print(f"    {'OK ' if overlapped(a, b) else 'NIE'}  {why}")
assert not bad, f"te etapy wciaz sie nie nakladaja: {bad}"
assert concurrent["max"] >= 6, concurrent["max"]
assert elapsed < seq * 0.6, f"wall-clock {elapsed:.1f}s nie jest istotnie krotszy od {seq:.1f}s"

print("\nE2E AUDIT_STREAM OK")
