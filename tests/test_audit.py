"""Próbka, sprawdzenia, ocena modelu i wynik."""
import pytest

from kopernik import brand, checks, judge, llm, net, pipeline, sample, scoring
from kopernik.net import Response
from kopernik.page import parse
from tests import fakes


def page(html: str, kind: str = "article", url: str = "https://firma.pl/x"):
    return parse(Response(url, 200, html, {}, 100), kind)


def test_sample_takes_one_page_of_each_type_first():
    site = sample.discover("https://firma.pl")
    sample.pick(site)
    kinds = [p.kind for p in site.pages]
    assert {"homepage", "service", "about", "contact", "article", "category"} == set(kinds)
    assert kinds.count("article") == 2 and len(site.pages) <= sample.MAX_PAGES


def test_big_site_costs_the_same(monkeypatch):
    """100 tysięcy adresów nie zwiększa liczby pobrań ponad limit."""
    calls = []
    huge = "<urlset>" + "".join(f"<url><loc>https://firma.pl/blog/wpis-{i}</loc></url>" for i in range(100_000)) + "</urlset>"

    def fetch(url, **_):
        calls.append(url)
        return Response(url, 200, huge, {}, 1) if "sitemap" in url else fakes.fetch(url.replace("wpis-9", "wpis-1"))
    monkeypatch.setattr(net, "fetch", fetch)
    site = sample.discover("https://firma.pl")
    sample.pick(site)
    assert len(site.found) <= sample.MAX_URLS + 20 and site.truncated
    assert len(calls) <= 2 + sample.MAX_SITEMAPS + sample.MAX_FETCHES


@pytest.mark.parametrize("url,kind", [
    ("https://a.pl/", "homepage"), ("https://a.pl/blog", "category"), ("https://a.pl/blog/wpis", "article"),
    ("https://a.pl/blog/kategoria/seo/", "category"), ("https://a.pl/uslugi/audyt", "service"), ("https://a.pl/p/123-laptop.html", "product"),
    ("https://a.pl/en/about-us", "about"), ("https://a.pl/baza-wiedzy-seo", "category"), ("https://a.pl/pozycjonowanie", "")])
def test_classify(url, kind):
    assert sample.classify(url) == kind


def test_article_schema_does_not_turn_offer_into_article():
    ld = fakes.ARTICLE_LD
    assert page(f"<head>{ld}</head><body><p>x</p></body>", "service").content_kind() == ""
    assert page(f"<head>{ld}</head><body><p>x</p></body>", "").content_kind() == "article"


@pytest.mark.parametrize("robots,bot,allowed", [
    ("User-agent: *\nDisallow: /", "PerplexityBot", False),
    ("User-agent: *\nDisallow: /\n\nUser-agent: OAI-SearchBot\nAllow: /", "OAI-SearchBot", True),
    ("User-agent: GPTBot\nUser-agent: ClaudeBot\nDisallow: /", "ClaudeBot", False),
    ("User-agent: *\nDisallow: /\nAllow: /$", "Googlebot", True),
    ("User-agent: *\nDisallow: /wp-admin/", "Googlebot", True),
    ("User-agent: *\nDisallow:", "Bingbot", True), ("", "Bingbot", True)])
def test_robots(robots, bot, allowed):
    assert checks.robots_allows(robots, bot) is allowed


def test_author_from_graph_and_generic_signature():
    graph = ('<script type="application/ld+json">{"@graph":[{"@type":"Article","author":{"@id":"#1"}},'
             '{"@type":"Person","@id":"#1","name":"Jan Kowalski"}]}</script>')
    assert checks.author(page(f"<head>{graph}</head><body></body>"), None) == (2, "Autor: Jan Kowalski.")
    assert checks.author(page('<body><span class="author">admin</span></body>'), None)[0] == 1
    assert checks.author(page("<body><p>x</p></body>"), None)[0] == 0


def test_quote_must_exist_on_page():
    p = page("<body><main><p>Audyt trwa 10 dni roboczych i kosztuje 3000 zł.</p></main></body>")
    good = {"score": 2, "quote": "audyt trwa 10 dni roboczych", "note": "Jest termin."}
    assert judge._verified(good, p)[0] == 2
    assert judge._verified({**good, "quote": "Mamy 500 zadowolonych klientów"}, p)[0] == 1
    assert judge._verified({**good, "score": -1}, p)[0] is None


def test_clusters_are_counted_by_code():
    """Model podał numer 99 i powtórzył artykuł 3; kod obu nie liczy."""
    site = sample.discover("https://firma.pl")
    data = judge.site(site)
    assert [len(c["articles"]) for c in data["clusters"]] == [4, 1]
    assert judge.site_verdicts(data)["clusters"][0] == 1


@pytest.mark.parametrize("text,hit", [
    ("Polecam Firma SEO z Poznania", True), ("Zobacz firma.pl", True), ("Każda firma seowa jest inna", False), ("", False)])
def test_brand_mentions(text, hit):
    assert brand.mentions(text, "Firma SEO", "firma.pl") is hit


def test_common_word_as_name_needs_exact_case():
    assert brand.mentions("Poleciłbym Strategiczni z Poznania", "Strategiczni", "strategiczni.pl")
    assert not brand.mentions("To partnerzy strategiczni dla banków", "Strategiczni", "strategiczni.pl")


def test_perfect_factors_give_100_and_unknown_is_skipped():
    site = sample.discover("https://firma.pl")
    sample.pick(site)
    from kopernik.catalog import FACTORS
    every = {(f.id, i): (2, "") for f in FACTORS for i in ([None] if not f.kinds else range(len(site.pages)))}
    items = scoring.factor_index(site, every)
    assert scoring.overall(scoring.group_scores(items), [])["overall"] == 100
    gone = {k: (None, "") if k[0] in ("lcp", "perf_score") else v for k, v in every.items()}
    groups = scoring.group_scores(scoring.factor_index(site, gone))
    assert groups["performance"] is None and scoring.overall(groups, [])["overall"] == 100


def test_noindex_homepage_caps_the_score(monkeypatch):
    broken = {**fakes.SITE, "/": fakes.SITE["/"].replace("<head>", '<head><meta name="robots" content="noindex">')}
    monkeypatch.setattr(fakes, "SITE", broken)
    scores = pipeline.run("https://firma.pl")["scores"]
    assert scores["overall"] == 30 and scores["raw_overall"] > 30 and "Wynik ograniczony" in scores["cap_reason"]


def test_model_outage_gives_partial_report_not_crash(monkeypatch):
    def down(*_a, **_k):
        raise llm.LLMError("Limit.")
    for name in ("gemini", "chatgpt", "perplexity"):
        monkeypatch.setattr(llm, name, down)
    result = pipeline.run("https://firma.pl")
    assert result["partial"] and result["scores"]["category"]["ai_aeo"] is None
    assert result["scores"]["category"]["technical"] and result["overview"]["headline"] and not result["brand_gaps"]["available"]


def test_nine_model_calls_per_audit(monkeypatch):
    count = []
    for name in ("gemini", "chatgpt", "perplexity"):
        real = getattr(fakes, name)
        monkeypatch.setattr(llm, name, lambda *a, _real=real, **k: (count.append(1), _real(*a, **k))[1])
    pipeline.run("https://firma.pl")
    assert len(count) == 9


@pytest.mark.parametrize("raw,out", [("Firma.pl/", "https://firma.pl"), ("http://a.pl/x/", "http://a.pl/x"), ("abc", ""),
                                     ("https://u:p@a.pl", ""), ("", "")])
def test_normalize(raw, out):
    assert net.normalize(raw) == out


def test_brand_inside_descriptive_name():
    name = "Sklep elektroniczny Botland"
    assert brand.mentions("- **Botland**: szeroka oferta", name, "botland.com.pl")
    assert not brand.mentions("- **Kamami**: sklep elektroniczny", name, "botland.com.pl")


def test_price_and_reviews_in_plain_divs_reach_the_model():
    html = """<html><body><main><h1>Moduł</h1><p>Opis modułu z parametrami.</p>
      <div class="box"><div><span>3 999,00 zł</span></div><div>Polecam, działa od roku. Jan</div></div></main>
      <script type="application/ld+json">{"@type": "Product", "name": "Moduł",
      "offers": {"@type": "Offer", "price": "3999.00", "priceCurrency": "PLN"}}</script></body></html>"""
    text = page(html, "product").text
    assert "Cena: 3999.00 PLN" in text and "3 999,00 zł" in text and text.count("Polecam, działa od roku") == 1


def test_links_in_answers_become_plain_text():
    text = "1. **Firma**: audyty. ([firma.pl](https://firma.pl/?utm_source=openai)) Zobacz [cennik](https://firma.pl/cennik)."
    assert brand.without_links(text) == "1. **Firma**: audyty. Zobacz cennik."


def _blocked(monkeypatch, refuse):
    """refuse(url, który_raz) decyduje, czy serwer odrzuca podstronę."""
    seen, real = {}, fakes.fetch

    def fetch(url, **kw):
        res = real(url, **kw)
        if res.ok and "html" in res.text[:200].lower() and url.rstrip("/") != "https://firma.pl":
            seen[url] = seen.get(url, 0) + 1
            if refuse(url, seen[url]):
                return Response(url, 429)
        return res
    monkeypatch.setattr(net, "fetch", fetch)
    monkeypatch.setattr(net, "render", lambda url: "")
    monkeypatch.setattr(sample, "RETRY_PAUSE", 0)


def test_refused_pages_are_retried(monkeypatch):
    _blocked(monkeypatch, lambda url, nth: nth == 1)
    site = sample.discover("https://firma.pl")
    sample.pick(site)
    assert len(site.pages) >= 5 and not site.unread


def test_homepage_alone_never_gets_a_score(monkeypatch):
    """Strona z setkami podstron nie może dostać 95 za samą stronę główną."""
    _blocked(monkeypatch, lambda url, nth: True)
    with pytest.raises(net.TargetError, match="odrzuca pobieranie"):
        pipeline.run("https://firma.pl")
