"""Czynniki liczone w kodzie. Funkcja nazywa się jak id czynnika i zwraca (ocena, notatka).

Ocena: 2 dobrze, 1 częściowo, 0 źle, None = nie dało się sprawdzić. None nie obniża wyniku.
"""
import re
from datetime import date
from urllib.parse import urlsplit

from .net import registrable
from .page import ARTICLE_TYPES, Page, internal, node_types, squash
from .sample import Site, classify, page_key

Verdict = tuple[int | None, str]
SEARCH_BOTS = {"OAI-SearchBot": "ChatGPT", "PerplexityBot": "Perplexity", "Claude-SearchBot": "Claude",
               "Googlebot": "Google i AI Overviews", "Bingbot": "Bing i Copilot"}
TRAINING_BOTS = ["GPTBot", "ClaudeBot", "Google-Extended"]
PROFILES = re.compile(r"(?:linkedin|facebook|instagram|youtube|tiktok|clutch|goldenline|znanylekarz|trustpilot|"
                      r"g\.page|maps\.google|maps\.app|wikipedia|wikidata|github|opineo|x|twitter)\.(?:com|pl|co|org|goo\.gl|page)\b|"
                      r"google\.[a-z.]+/maps|g\.page", re.I)
EXPECTED_SCHEMA = {
    "article": ARTICLE_TYPES,
    "product": {"product", "productgroup", "softwareapplication", "offer"},
    "service": {"service", "professionalservice", "offer", "product", "course", "medicalprocedure", "softwareapplication",
                "financialproduct", "event"},
    "contact": {"organization", "localbusiness", "contactpage", "postaladdress", "corporation"},
}


def percent(part: int, total: int) -> int:
    return round(100 * part / total) if total else 0


def plural(n: int, one: str, few: str, many: str) -> str:
    form = one if n == 1 else few if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14) else many
    return f"{n} {form}"


# --- robots.txt ---

def robots_allows(text: str, bot: str, path: str = "/") -> bool:
    """RFC 9309: najbardziej szczegółowa grupa, w niej najdłuższa pasująca reguła, przy remisie Allow."""
    groups: list[tuple[set[str], list[tuple[bool, str]]]] = []
    agents: set[str] = set()
    rules: list[tuple[bool, str]] = []
    for raw in text.splitlines():
        key, _, value = raw.split("#", 1)[0].partition(":")
        key, value = key.strip().lower(), value.strip()
        if key == "user-agent":
            if rules or not agents:
                agents, rules = set(), []
                groups.append((agents, rules))
            agents.add(value.lower())
        elif key in ("allow", "disallow") and agents:
            rules.append((key == "allow", value))
    mine = [r for a, rs in groups if bot.lower() in a for r in rs]
    if not any(bot.lower() in a for a, _ in groups):
        mine = [r for a, rs in groups if "*" in a for r in rs]
    best = (-1, True)
    for allow, pattern in mine:
        if not pattern:
            continue
        regex = re.escape(pattern).replace(r"\*", ".*")
        regex = regex[:-2] + "$" if regex.endswith(r"\$") else regex
        if re.match(regex, path):
            best = max(best, (len(pattern), allow))
    return best[1]


def _blocked(site: Site, bots) -> list[str] | None:
    res = site.robots
    if res is None or res.error or res.status >= 500 or res.status in (401, 403, 429):
        return None
    text = res.text if res.ok and "<html" not in res.text[:500].lower() else ""
    return [b for b in bots if not robots_allows(text, b, urlsplit(site.home.url).path or "/")]


# --- Cała domena ---

def ai_search_bots(site: Site) -> Verdict:
    blocked = _blocked(site, SEARCH_BOTS)
    if blocked is None:
        return None, "Nie udało się odczytać robots.txt."
    if not blocked:
        return 2, "Robots.txt wpuszcza wszystkie sprawdzane boty wyszukiwarek: " + ", ".join(SEARCH_BOTS) + "."
    names = ", ".join(f"{b} ({SEARCH_BOTS[b]})" for b in blocked)
    return int(len(blocked) == 1 and blocked[0] not in ("Googlebot", "OAI-SearchBot")), f"Zablokowane w robots.txt: {names}."


def ai_training_bots(site: Site) -> Verdict:
    blocked = _blocked(site, TRAINING_BOTS)
    if blocked is None:
        return None, "Nie udało się odczytać robots.txt."
    if not blocked:
        return 2, "Boty treningowe nie są blokowane."
    return int(len(blocked) < len(TRAINING_BOTS)), "Zablokowane: " + ", ".join(blocked) + ". To może być świadoma decyzja."


def https(site: Site) -> Verdict:
    ok = site.base.startswith("https://")
    return (2, "Strona działa po HTTPS.") if ok else (0, "Strona główna otwiera się bez szyfrowania.")


def sitemap(site: Site) -> Verdict:
    if not site.sitemaps:
        return 0, "Nie znaleźliśmy mapy strony w robots.txt ani pod typowymi adresami."
    listed = bool(site.robots and site.robots.ok and re.search(r"(?im)^\s*sitemap:", site.robots.text))
    size = f"Znaleźliśmy {'ponad ' if site.truncated else ''}{plural(len(site.found), 'adres', 'adresy', 'adresów')}."
    return (2, size) if listed else (1, size + " Nie jest wskazana w robots.txt.")


def external_profiles(site: Site) -> Verdict:
    links = {l.url for p in site.pages for l in p.links if PROFILES.search(l.url)}
    same_as = [s for p in site.pages for n in p.schema for s in _list(n.get("sameAs")) if isinstance(s, str)]
    hosts = sorted({urlsplit(u).netloc.removeprefix("www.") for u in [*links, *same_as] if u.startswith("http")})
    if not hosts:
        return 0, "Na sprawdzonych stronach nie ma linków do profili firmy."
    return 2 if len(hosts) >= 2 else 1, "Znalezione profile: " + ", ".join(hosts[:6]) + "."


def _list(value) -> list:
    return value if isinstance(value, list) else [value] if value else []


def content_base(site: Site) -> Verdict:
    count = len(site.urls("article")) or sum(p.kind == "article" for p in site.pages)
    if not count:
        return 0, "Nie znaleźliśmy artykułów ani poradników."
    about = "co najmniej " if site.truncated or not site.sitemaps else ""
    return 2 if count >= 20 else int(count >= 5), f"Znaleźliśmy {about}{plural(count, 'artykuł', 'artykuły', 'artykułów')}."


def publishing_freshness(site: Site) -> Verdict:
    dates = [f.lastmod for f in site.urls("article") if f.lastmod]
    if len(dates) < 5:
        return None, "Mapa strony nie podaje dat zmian artykułów."
    top = max(map(dates.count, set(dates)))
    if top > 0.8 * len(dates):
        return None, "Mapa strony podaje niemal wszędzie tę samą datę, więc nie da się ocenić aktualności."
    fresh = percent(sum(_age(d) <= 365 for d in dates), len(dates))
    return 2 if fresh >= 40 else int(fresh >= 10), f"{fresh}% artykułów zmieniło się w ostatnich 12 miesiącach."


def _age(day: str) -> int:
    try:
        return (date.today() - date.fromisoformat(day)).days
    except ValueError:
        return 9999


# --- Pojedyncza podstrona ---

def indexable(page: Page, site: Site) -> Verdict:
    directives = set(re.findall(r"[a-z-]+(?::\s*-?\d+)?", page.robots))
    if directives & {"noindex", "none"}:
        return 0, "Strona ma dyrektywę noindex."
    if "nosnippet" in directives or any(re.fullmatch(r"max-snippet:\s*0", d) for d in directives):
        return 0, "Strona zabrania pokazywania fragmentów tekstu (nosnippet)."
    return 2, "Nic nie blokuje indeksowania ani fragmentów."


def content_without_js(page: Page, site: Site) -> Verdict:
    if page.needs_js:
        return 0, f"Bez JavaScriptu widać tylko {plural(page.raw_words, 'słowo', 'słowa', 'słów')}."
    if not page.rendered:
        return 2, f"Serwer wysyła pełną treść ({plural(page.words, 'słowo', 'słowa', 'słów')})."
    share = percent(page.raw_words, page.words)
    return 2 if share >= 80 else int(share >= 40), f"Bez JavaScriptu widać około {min(share, 100)}% tekstu."


def schema_type(page: Page, site: Site) -> Verdict:
    hit = sorted(EXPECTED_SCHEMA[page.kind] & page.schema_types)
    if hit:
        return 2, "Znalezione typy: " + ", ".join(hit) + "."
    if page.schema_broken:
        return 0, "Dane strukturalne są, ale zawierają błąd składni i nie da się ich odczytać."
    if page.schema_types:
        return 1, "Są ogólne dane strukturalne, ale nie takie, które opisują ten typ strony."
    return 0, "Strona nie ma danych strukturalnych."


def identity_schema(page: Page, site: Site) -> Verdict:
    orgs = [n for n in page.schema if n.get("name") and (
        any(re.search(r"organization|business|corporation|store|agency|service|clinic|restaurant", t) for t in node_types(n)))]
    if not orgs:
        return 0, "Na stronie głównej brak danych Organization."
    if any(_list(n.get("sameAs")) for n in orgs):
        return 2, f"Organization z nazwą „{squash(orgs[0]['name'])[:60]}” i powiązanymi profilami."
    return 1, "Organization jest, ale bez pola sameAs z profilami firmy."


def canonical(page: Page, site: Site) -> Verdict:
    if not page.canonical:
        return 1, "Brak znacznika canonical."
    if page_key(page.canonical) == page_key(page.url):
        return 2, "Canonical wskazuje tę samą stronę."
    return 0, f"Canonical wskazuje inny adres: {page.canonical[:120]}"


def server_response(page: Page, site: Site) -> Verdict:
    if not page.ms:
        return None, "Nie zmierzono."
    return 2 if page.ms <= 800 else int(page.ms <= 1800), f"Pierwsza odpowiedź po {page.ms / 1000:.1f} s.".replace(".", ",", 1)


def title(page: Page, site: Site) -> Verdict:
    size = len(page.title)
    if size < 5:
        return 0, "Brak tytułu strony."
    if any(p is not page and p.title == page.title for p in site.pages):
        return 1, f"Ten sam tytuł ma inna podstrona: „{page.title[:80]}”."
    if size < 20 or size > 75:
        return 1, f"Tytuł ma {size} znaków, a dobry zakres to 30–65: „{page.title[:90]}”."
    return 2, f"„{page.title}”"


def meta_description(page: Page, site: Site) -> Verdict:
    size = len(page.description)
    if not size:
        return 0, "Brak opisu meta."
    if any(p is not page and p.description == page.description for p in site.pages):
        return 1, "Ten sam opis ma inna podstrona."
    return (2, f"Opis ma {size} znaków.") if 60 <= size <= 190 else (1, f"Opis ma {size} znaków, a dobry zakres to 70–160.")


def h1(page: Page, site: Site) -> Verdict:
    tops = [t for level, t in page.headings if level == 1]
    if not tops:
        return 0, "Brak nagłówka H1."
    return (2, f"„{tops[0][:110]}”") if len(tops) == 1 else (1, f"Strona ma {len(tops)} nagłówki H1 zamiast jednego.")


def headings(page: Page, site: Site) -> Verdict:
    subs = sum(level in (2, 3) for level, _ in page.headings)
    if page.words < 200:
        return (2 if subs else 1), f"Krótka strona, {plural(subs, 'śródtytuł', 'śródtytuły', 'śródtytułów')}."
    if not subs:
        return 0, "Dłuższy tekst bez ani jednego śródtytułu."
    size = round(page.words / subs)
    return 2 if size <= 350 else 1, f"{plural(subs, 'śródtytuł', 'śródtytuły', 'śródtytułów')}, średnio co {size} słów."


def _context_links(page: Page) -> list:
    seen, out = {page_key(page.url)}, []
    for link in page.links:
        if link.main and internal(page, link) and len(link.text) > 3 and page_key(link.url) not in seen:
            seen.add(page_key(link.url))
            out.append(link)
    return out


def internal_links(page: Page, site: Site) -> Verdict:
    count = len(_context_links(page))
    return 2 if count >= 3 else int(count > 0), f"W treści {plural(count, 'link', 'linki', 'linków')} do innych podstron."


def image_alt(page: Page, site: Site) -> Verdict:
    if not page.images:
        return None, "Brak obrazów w treści."
    share = percent(page.images_alt, page.images)
    return 2 if share >= 80 else int(share >= 40), f"Opis ma {page.images_alt} z {page.images} obrazów ({share}%)."


GENERIC_AUTHOR = re.compile(r"^(?:przez |autor:? ?)?(?:admin\w*|redakcja|administrator|zespół|team|editor|wordpress)\b", re.I)


def author(page: Page, site: Site) -> Verdict:
    named = [squash(a.get("name") if isinstance(a, dict) else a)
             for n in page.nodes(ARTICLE_TYPES) for a in _list(n.get("author"))]
    # W @graph autor bywa odnośnikiem do osobnego węzła Person.
    refs = {a.get("@id") for n in page.nodes(ARTICLE_TYPES) for a in _list(n.get("author")) if isinstance(a, dict)}
    named += [squash(n.get("name")) for n in page.schema if n.get("@id") in refs - {None}]
    names = [n for n in [*named, page.byline] if n and len(n) < 121]
    if not names:
        return 0, "Artykuł nie ma podpisanego autora."
    real = [n for n in names if not GENERIC_AUTHOR.match(n)]
    return (2, f"Autor: {real[0][:80]}.") if real else (1, f"Podpis „{names[0][:40]}” nie wskazuje konkretnej osoby.")


def dates(page: Page, site: Site) -> Verdict:
    if not page.dates:
        return 0, "Nie znaleźliśmy daty publikacji ani aktualizacji."
    age = _age(page.dates[-1])
    return 2 if age <= 548 else 1, f"Ostatnia data: {page.dates[-1]}." + (" Warto sprawdzić aktualność." if age > 548 else "")


def sources(page: Page, site: Site) -> Verdict:
    hosts = sorted({registrable(l.url) for l in page.links if l.main and not internal(page, l) and not PROFILES.search(l.url)
                    and not re.search(r"share|sharer|intent/", l.url)})
    if not hosts:
        return 0, "W treści nie ma linków do zewnętrznych źródeł."
    return 2 if len(hosts) >= 2 else 1, "Źródła: " + ", ".join(hosts[:5]) + "."


def contact_data(page: Page, site: Site) -> Verdict:
    have = {"adres": page.has_address, "telefon": page.has_tel, "e-mail lub formularz": page.has_mail or page.has_form,
            "dane rejestrowe (NIP, KRS)": page.has_tax_id}
    missing = [name for name, ok in have.items() if not ok]
    if not missing:
        return 2, "Są adres, telefon, e-mail lub formularz i dane rejestrowe."
    return 1 if len(missing) <= 2 else 0, "Brakuje: " + ", ".join(missing) + "."


def topical_links(page: Page, site: Site) -> Verdict:
    known = {page_key(f.url): f.kind for f in site.found} | {page_key(p.url): p.kind for p in site.pages}
    kinds = [known.get(page_key(l.url)) or classify(l.url) for l in _context_links(page)]
    offer, articles = sum(k in ("service", "product", "category") for k in kinds), kinds.count("article")
    text = f"W treści {plural(offer, 'link', 'linki', 'linków')} do oferty i {articles} do innych artykułów."
    return 2 if offer and articles >= 2 else int(bool(offer or articles)), text


def extractable(page: Page, site: Site) -> Verdict:
    if page.words < 80:
        return None, "Za mało treści, żeby ocenić."
    subs = sum(level in (2, 3) for level, _ in page.headings)
    signals = {"listy lub tabele": bool(page.lists or page.tables), "krótkie akapity": page.long_paragraphs <= page.paragraphs * 0.15,
               "częste śródtytuły": bool(subs) and page.words / subs <= 400}
    missing = [name for name, ok in signals.items() if not ok]
    return 2 - min(len(missing), 2), ("Treść jest podzielona na krótkie fragmenty." if not missing else "Brakuje: " + ", ".join(missing) + ".")
