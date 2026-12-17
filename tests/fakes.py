"""Udawany serwis i udawane modele, żeby testy nie dotykały sieci ani kluczy."""
from kopernik import llm
from kopernik.net import Response

BASE = "https://firma.pl"
MENU = "".join(f'<a href="{p}">{t}</a>' for p, t in [
    ("/uslugi/audyt-seo", "Audyt SEO"), ("/o-nas", "O nas"), ("/kontakt", "Kontakt"), ("/blog", "Blog")])
LOREM = "Pracujemy z firmami produkcyjnymi od 2009 roku i mierzymy efekty w liczbach. " * 12


def html(title: str, body: str, head: str = "") -> str:
    return (f'<html lang="pl"><head><title>{title}</title><meta name="description" content="{title}: opis strony, który mówi, '
            f'co oferujemy, komu i z jakim efektem. Sprawdź.">{head}</head><body><nav>{MENU}</nav><main>{body}</main></body></html>')


ARTICLE_LD = ('<script type="application/ld+json">{"@type":"Article","headline":"x","datePublished":"2026-11-02",'
              '"author":{"@type":"Person","name":"Anna Nowak"}}</script>')
SITE = {
    "/": html("Firma, agencja SEO z Poznania", f"<h1>Agencja SEO</h1><p>Pozycjonujemy sklepy internetowe w Poznaniu.</p><h2>Oferta</h2><p>{LOREM}</p>",
              '<script type="application/ld+json">{"@type":"Organization","name":"Firma SEO","sameAs":["https://linkedin.com/company/firma"]}</script>'),
    "/uslugi/audyt-seo": html("Audyt SEO dla sklepów internetowych", f"<h1>Audyt SEO</h1><p>Audyt kosztuje od 3000 zł.</p><h2>Zakres</h2><p>{LOREM}</p>"),
    "/o-nas": html("O nas, zespół agencji Firma", f"<h1>O nas</h1><p>{LOREM}</p>"),
    "/kontakt": html("Kontakt z agencją Firma Poznań", "<h1>Kontakt</h1><p>ul. Długa 5, 60-100 Poznań, NIP 7811234567</p><a href='tel:+48600100200'>Zadzwoń</a>"
                     "<form><input type='email'></form>"),
    "/blog": html("Blog o SEO dla sklepów", "<h1>Blog</h1>"),
    **{f"/blog/wpis-{i}": html(f"Jak zrobić audyt SEO, część {i}", f"<h1>Wpis {i}</h1><p>{LOREM}</p><a href='/uslugi/audyt-seo'>audyt SEO</a>", ARTICLE_LD)
       for i in range(8)},
}
ROBOTS = "User-agent: GPTBot\nDisallow: /\n\nUser-agent: *\nDisallow:\n\nSitemap: https://firma.pl/sitemap.xml"
SITEMAP = "<urlset>" + "".join(f"<url><loc>{BASE}{p}</loc><lastmod>2026-{i % 9 + 1:02d}-10</lastmod></url>" for i, p in enumerate(SITE)) + "</urlset>"


def fetch(url: str, **_) -> Response:
    path = url.removeprefix(BASE) or "/"
    files = {**SITE, "/robots.txt": ROBOTS, "/sitemap.xml": SITEMAP}
    if path in files:
        return Response(url, 200, files[path], {"content-type": "text/html"}, 200)
    return Response(url, 404, "", {}, 50)


def gemini(prompt: str, *, schema=None, search=False, **_) -> llm.Answer:
    props = (schema or {}).get("properties", {})
    if "ratings" in props:
        rows, task = [], prompt.split("Oceń dokładnie te pary:")[1].split("Zasady:")[0]
        for line in task.strip().splitlines():
            head, _sep, ids = line.partition(":")
            for fid in ids.split(","):
                rows.append({"page": int(head.split()[1]), "factor": fid.strip(), "score": 2,
                             "quote": "Pracujemy z firmami produkcyjnymi od 2009 roku", "note": "Jest konkret."})
        return llm.Answer("{}", "fake", data={"ratings": rows})
    if "clusters" in props:
        return llm.Answer("{}", "fake", data={
            "company": {"name": "Firma SEO", "what": "Agencja SEO", "audience": "sklepy", "area": "Poznań"},
            "buyer_question": "Jaka agencja SEO w Poznaniu zna się na sklepach?",
            "clusters": [{"name": "Audyt SEO", "articles": [0, 1, 2, 3, 99]}, {"name": "Treści", "articles": [3, 4]}],
            "offers": [{"name": "Audyt", "articles": [0, 1]}, {"name": "Link building", "articles": []}],
            "content_gaps": ["Tajna luka: cennik audytu."],
            "queries": [{"query": f"Pytanie {i}", "intent": "koszt", "coverage": c, "gap_note": "", "article": 0}
                        for i, c in enumerate(["covered", "partial", "missing", "missing"])]})
    if "verdicts" in props:
        return llm.Answer("{}", "fake", data={
            "headline": "Firma jest mało znana modelom.", "summary": "Podsumowanie.", "priorities": [],
            "verdicts": [{"model": "Gemini", "status": "unknown", "reason": "Nie zna."}, {"model": "ChatGPT", "status": "wrong", "reason": "Myli."},
                         {"model": "Perplexity", "status": "known", "reason": "Zna."}],
            "brand_gaps": ["Nie wiedzą, gdzie działa."], "brand_recommendation": "Uzupełnij profile."})
    return llm.Answer("Polecam Inna Agencja." if search else "Nie mam informacji o tej firmie.", "fake")


def chatgpt(prompt: str, *, search=False) -> llm.Answer:
    return llm.Answer("Warto sprawdzić Firma SEO.", "fake", ["https://firma.pl/o-nas"])


def perplexity(prompt: str) -> llm.Answer:
    return llm.Answer("Inna Agencja.", "fake", ["https://www.firma.pl/"])
