"""Wykrywanie podstron i dobór małej, reprezentatywnej próbki z każdego typu.

Koszt audytu nie zależy od wielkości serwisu: mapę strony czytamy do sztywnego limitu,
a oceniamy najwyżej MAX_PAGES podstron. Dobór jest deterministyczny, więc ponowny audyt
tej samej strony ocenia te same adresy.
"""
import re
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from threading import Lock
from urllib.parse import unquote, urljoin, urlsplit, urlunsplit

from . import net
from .config import MAX_FETCHES, MAX_PAGES, MAX_RENDERS, log
from .page import Page, parse

MAX_SITEMAPS, MAX_URLS = 14, 6000

LABELS = {"homepage": "Strona główna", "service": "Usługa / oferta", "product": "Produkt",
          "category": "Kategoria / listing", "article": "Artykuł / blog", "about": "O firmie",
          "contact": "Kontakt"}
# Kolejność wypełniania próbki: najpierw po jednej stronie każdego typu, potem drugie sztuki.
SLOTS = ["service", "article", "product", "about", "contact", "category", "article", "service"]

SKIP = re.compile(
    r"\.(?:jpe?g|png|gif|svg|webp|pdf|zip|docx?|xlsx?|mp[34]|xml|css|js|json|ico)$"
    r"|/(?:wp-content|wp-json|wp-admin|feed|tag|tagi|tags|author|autor|page|strona|cart|koszyk|checkout|"
    r"zamowienie|login|logowanie|rejestracja|register|moje-konto|my-account|konto|account|search|szukaj)(?:/|$)"
    r"|/(?:kariera|praca|careers?|jobs|rekrutacja)(?:/|$)"
    r"|(?:moje-zamowien|polityka|privacy|regulamin|terms|cookie|rodo|gdpr|dziekujemy|thank-you|wp-login)", re.I)
LANG = re.compile(r"^/(en|de|fr|es|it|cs|cz|sk|ua|uk|ru|nl|pt|hu|ro|lt|sv|da|no|fi|pl)(?:-[a-z]{2})?(?:/|$)", re.I)

# (typ, segment ścieżki, czy wymaga czegoś po segmencie: sam /blog to listing, nie artykuł)
PATTERNS = [
    ("contact", r"(?:kontakt|contact|contact-us|skontaktuj-sie.*)$", False),
    ("about", r"(?:o-nas|onas|o-firmie|o-mnie|about|about-us|aboutus|zespol|nasz-zespol|team|our-team|"
              r"kim-jestesmy|poznaj-nas|historia|misja|firma|company|o-agencji|o-klinice)$", False),
    ("category", r"(?:kategori[ae].*|category|categories|c|collections?|product-category|sklep|shop)$", True),
    ("article", r"(?:blog|blogi|artykuly?|articles?|posts?|news|aktualnosci|porady|poradniki?|wiedza|"
                r"baza-wiedzy|insights|magazyn|guides?|akademia|centrum-wiedzy)$", True),
    ("product", r"(?:produkty?|products?|p|item|towar)$", True),
    ("service", r"(?:uslug[ai]|services?|ofert[ay]|zakres-uslug|rozwiazania|solutions|zabiegi?|leczenie|"
                r"co-robimy|what-we-do|specjalizacje|kursy?|szkolenia)$", True),
]
# Strony z menu, które nie są ofertą, choć adres nie zdradza typu.
NOT_OFFER = re.compile(
    r"karier|prac[ay](?:/|$)|rekrutac|career|jobs|promocj|wyprzedaz|outlet|nowosci|pomoc|help|faq|pytania|porady|"
    r"opini|referencj|realizacj|portfolio|case|podejscie|wspolprac|partner|dla-mediow|prasow|media|investor|inwestor|"
    r"dostaw|zwrot|platnos|reklamacj|newsletter|mapa|galeri|event|wydarzen|kontakt|kalkulator|program|ebook|slownik|"
    r"blog|wiedz|poradnik|logow|konto|cennik|pric|urzed|alkohol|odpowiedzialn|csr|esg|fundacj|sponsor|podcast|webinar", re.I)
LISTING = re.compile(r"(?:(?:blog|baza-wiedzy)(?:-.*)?|aktualnosci|news|artykuly|poradniki?|sklep|shop|produkty|products)$")
BLOG = re.compile(r"/(?:blog|aktualnosci|news|artykuly|poradnik|baza-wiedzy)", re.I)
SITEMAP_HINTS = [
    ("category", r"product[_-]?cat|categor|kategori|collection"),
    ("product", r"product|produkt"),
    ("article", r"post|blog|article|artykul|news|aktualnosci|porad"),
]


@dataclass
class Found:
    url: str
    kind: str = ""        # pusty = adres nie zdradza typu
    lastmod: str = ""
    nav: bool = False
    order: int = 0
    nav_order: int = 9999


@dataclass
class Site:
    home: Page
    base: str
    pages: list[Page] = field(default_factory=list)
    found: list[Found] = field(default_factory=list)
    robots: net.Response | None = None
    sitemaps: list[str] = field(default_factory=list)
    source: str = "nawigacja"
    truncated: bool = False
    unread: int = 0    # podstrony, których serwer nie oddał mimo ponowienia

    def urls(self, kind: str) -> list[Found]:
        return [f for f in self.found if f.kind == kind]


def clean(url: str) -> str:
    parts = urlsplit(url)
    return urlunsplit((parts.scheme, parts.netloc.lower(), re.sub(r"/{2,}", "/", parts.path), "", ""))


def page_key(url: str) -> tuple[str, str]:
    parts = urlsplit(url)
    return parts.netloc.lower().removeprefix("www."), unquote(parts.path).rstrip("/")


def ascii_path(text: str) -> str:
    return unquote(text).lower().translate(str.maketrans("ąćęłńóśźż", "acelnoszz"))


def classify(url: str, hint: str = "") -> str:
    segments = [s for s in ascii_path(urlsplit(url).path).split("/") if s]
    if segments and LANG.match(f"/{segments[0]}/"):
        segments = segments[1:]
    if not segments:
        return "homepage"
    if len(segments) == 1 and LISTING.match(segments[0]):
        return "category"
    for kind, pattern, deep in PATTERNS:
        if any(re.match(pattern, s) and (not deep or i < len(segments) - 1) for i, s in enumerate(segments)):
            return kind
    return hint


def _hint(url: str) -> str:
    name = urlsplit(url).path.rsplit("/", 1)[-1].lower()
    return next((kind for kind, pattern in SITEMAP_HINTS if re.search(pattern, name)), "")


def _interleave(urls: list[str]) -> list[str]:
    """Po jednej mapie każdego rodzaju na zmianę, żeby 200 map produktów nie zakryło bloga."""
    buckets: dict[str, list[str]] = {}
    for url in urls:
        buckets.setdefault(_hint(url), []).append(url)
    depth = max(map(len, buckets.values()), default=0)
    return [b[i] for i in range(depth) for b in buckets.values() if i < len(b)]


def read_sitemaps(base: str, robots: str) -> tuple[list[Found], list[str], bool]:
    """(adresy, użyte mapy, czy obcięto). Regex zamiast XML, bo znosi pliki ucięte limitem."""
    listed = re.findall(r"(?im)^\s*sitemap:\s*(\S+)", robots)
    queue = _interleave([urljoin(base + "/", u) for u in listed]) or [
        base + p for p in ("/sitemap.xml", "/sitemap_index.xml", "/wp-sitemap.xml")]
    seen: set[str] = set()
    used: list[str] = []
    found: dict[str, Found] = {}
    truncated = False
    while queue and len(used) < MAX_SITEMAPS and len(found) < MAX_URLS:
        batch = [u for u in dict.fromkeys(queue)
                 if u not in seen and net.registrable(u) == net.registrable(base)]
        truncated |= len(batch) > MAX_SITEMAPS - len(used)
        batch, queue = batch[:MAX_SITEMAPS - len(used)], []
        seen.update(batch)
        with ThreadPoolExecutor(6) as pool:
            responses = list(pool.map(lambda u: net.fetch(u, max_bytes=6_000_000), batch))
        for url, res in zip(batch, responses):
            if not res.ok or "<loc" not in res.text:
                continue
            used.append(url)
            text = re.sub(r"<!\[CDATA\[|\]\]>", "", res.text).replace("&amp;", "&")
            if "<sitemapindex" in text[:3000]:
                children = re.findall(r"<loc>\s*(\S+?)\s*</loc>", text)
                queue += _interleave([u for u in children if not re.search(r"image|video|author|post_tag", u)])
                continue
            for block in re.findall(r"<url>(.*?)(?:</url>|$)", text, re.S):
                if len(found) >= MAX_URLS:
                    truncated = True
                    break
                loc = re.search(r"<loc>\s*(\S+?)\s*</loc>", block)
                mod = re.search(r"<lastmod>\s*(\d{4}-\d{2}-\d{2})", block)
                if loc:
                    page = clean(loc.group(1))
                    found.setdefault(page, Found(page, classify(page, _hint(url)), mod.group(1) if mod else "",
                                                 order=len(found)))
    return list(found.values()), used, truncated


def _depth(item: Found) -> int:
    return len([s for s in urlsplit(item.url).path.split("/") if s])


def ranked(found: list[Found], shop: bool = False) -> dict[str, list[Found]]:
    """Kandydaci każdego typu, od najbardziej reprezentatywnych."""
    groups: dict[str, list[Found]] = {}
    for item in found:
        groups.setdefault(item.kind, []).append(item)
    for kind, items in groups.items():
        items.sort(key=lambda f: (not f.nav, f.nav_order, _depth(f), f.order))
        if kind == "article":
            # Najnowszy i środkowy: sam najnowszy zawyżałby ocenę zaniedbanego bloga.
            items.sort(key=lambda f: (bool(BLOG.search(f.url)), f.lastmod), reverse=True)
            if len(items) > 4:
                items.insert(1, items.pop(len(items) // 2))
        if kind == "product" and len(items) > 4:
            items.insert(0, items.pop(len(items) // 2))
    # Płaskie adresy (/pozycjonowanie) z menu to zwykle oferta, reszta często wpisy. Rozstrzygnie treść.
    unknown = groups.pop("", [])
    offer = [f for f in unknown if f.nav and not NOT_OFFER.search(ascii_path(urlsplit(f.url).path))]
    sells_goods = shop or len(groups.get("product", [])) >= 5 and not groups.get("service")
    groups.setdefault("category" if sells_goods else "service", []).extend(offer)
    if shop:  # sklepy często trzymają produkty płasko: /nazwa-produktu.html
        groups["category"].sort(key=lambda f: bool(BLOG.search(f.url)))
        groups["product"] = groups.get("product", []) + [f for f in unknown if not f.nav][::-1][:6]
    groups["article"] = groups.get("article", []) + [f for f in unknown if not f.nav and _depth(f) <= 2]
    return groups


def discover(url: str) -> Site:
    """Strona główna i mapa adresów. Rzuca TargetError, gdy strony nie da się odczytać."""
    net.assert_public(url)
    start = urlsplit(url)
    root = f"{start.scheme}://{start.netloc}/"
    res = net.fetch(root)
    if res.error and start.scheme == "https":
        plain = net.fetch(f"http://{start.netloc}/")
        res = plain if plain.ok else res
    home = parse(res, "homepage")
    if not res.ok or home.needs_js:
        html = net.render(root)
        if html:
            home = parse(net.Response(res.url, 200, html, res.headers, res.ms), "homepage",
                         raw_words=home.words if res.ok else None, rendered=True)
        elif not res.ok:
            raise net.TargetError(_explain(res, start.netloc))
    parts = urlsplit(home.url)
    base = f"{parts.scheme}://{parts.netloc}"
    robots = net.fetch(base + "/robots.txt", max_bytes=500_000)
    found, sitemaps, truncated = read_sitemaps(base, robots.text if robots.ok else "")

    by_url = {page_key(f.url): f for f in found}
    for position, link in enumerate(home.links):
        target = clean(link.url)
        if net.registrable(target) == net.registrable(base):
            item = by_url.setdefault(page_key(target), Found(target, classify(target), order=len(by_url)))
            if link.nav and not item.nav:
                item.nav, item.nav_order = True, position

    home_in_lang = LANG.match(parts.path or "/")

    def wanted(item: Found) -> bool:
        path = urlsplit(item.url).path
        lang = LANG.match(path)
        foreign = lang and not home_in_lang and lang.group(1).lower() != (home.lang[:2] or "pl")
        return item.kind != "homepage" and not foreign and not SKIP.search(ascii_path(path)) \
            and page_key(item.url) != page_key(home.url)

    return Site(home, base, [home], [f for f in by_url.values() if wanted(f)], robots, sitemaps,
                "mapa strony" if sitemaps else "nawigacja", truncated)


def _explain(res: net.Response, host: str) -> str:
    if res.status in (401, 403, 429, 503):
        return (f"Strona {host} odrzuca automatyczne pobieranie (kod {res.status}). Podobnie mogą być "
                "traktowane boty AI. Skontaktuj się z nami, a sprawdzimy ją ręcznie.")
    if res.status:
        return f"Strona główna {host} zwraca błąd {res.status}."
    return f"Nie udało się połączyć ze stroną {host} ({res.error})."


def _is_shop(home: Page) -> bool:
    return any(re.search(r"/(?:koszyk|cart|basket|checkout|zamowienie)\b", link.url, re.I) for link in home.links)


RETRY_PAUSE = 2.0


class _Loader:
    """Pobiera podstrony, pilnując wspólnego limitu płatnych renderowań."""

    def __init__(self, site: Site):
        self.site, self.renders, self.retries, self.lock = site, MAX_RENDERS - int(site.home.rendered), 6, Lock()

    def _fetch(self, url: str) -> net.Response:
        """Zapory często odrzucają serię zapytań. Ponawiamy pojedynczo i po przerwie, na końcu przez Firecrawl."""
        res = net.fetch(url)
        if not (res.error or res.status in (403, 408, 429) or res.status >= 500):
            return res
        with self.lock:
            log.warning("Podstrona %s: %s %s", url, res.status, res.error)
            if self.retries > 0:
                self.retries -= 1
                time.sleep(RETRY_PAUSE)
                res = net.fetch(url)
            if not res.ok and self.renders > 0:
                self.renders -= 1
                html = net.render(url)
                if html:
                    return net.Response(url, 200, html, {}, 0)
            self.site.unread += not res.ok
        return res

    def __call__(self, item: Found) -> Page | None:
        res = self._fetch(item.url)
        if not res.ok or "html" not in res.headers.get("content-type", "html") \
                or net.registrable(res.url) != net.registrable(self.site.base) \
                or SKIP.search(ascii_path(urlsplit(res.url).path)):
            return None
        page = parse(res, item.kind)
        if page.needs_js and self.renders > 0:
            self.renders -= 1
            html = net.render(item.url)
            if html:
                page = parse(net.Response(res.url, 200, html, res.headers, res.ms), item.kind,
                             raw_words=page.words, rendered=True)
        return page


def _add(site: Site, page: Page, kind: str) -> bool:
    if len(site.pages) >= MAX_PAGES or page_key(page.url) in {page_key(p.url) for p in site.pages}:
        return False
    page.kind = kind
    site.pages.append(page)
    return True


def pick(site: Site, picks: list[dict] | None = None) -> None:
    """Dopełnia site.pages. Typ z adresu jest hipotezą, rozstrzyga treść strony."""
    load = _Loader(site)
    if picks:
        items = [Found(clean(p["url"]), p["page_type"] if p.get("page_type") in LABELS else classify(p["url"]))
                 for p in picks[:MAX_PAGES - 1]]
        with ThreadPoolExecutor(4) as pool:
            for item, page in zip(items, list(pool.map(load, items))):
                if page:
                    _add(site, page, item.kind if item.kind in LABELS else page.content_kind() or "service")
        return

    if not site.urls("article"):
        blog = next((f for f in site.urls("category") if BLOG.search(urlsplit(f.url).path)), None)
        listing = load(blog) if blog else None
        if listing:
            _harvest(site, listing)

    groups, need, tried = ranked(site.found, _is_shop(site.home)), list(SLOTS), set()
    while need and len(tried) < MAX_FETCHES and len(site.pages) < MAX_PAGES:
        batch: list[tuple[str, Found]] = []
        for guess in need[:MAX_PAGES - len(site.pages)]:
            item = next((f for f in groups.get(guess, []) if f.url not in tried), None)
            if item and len(tried) < MAX_FETCHES:
                tried.add(item.url)
                batch.append((guess, item))
        if not batch:
            break
        with ThreadPoolExecutor(4) as pool:
            loaded = list(pool.map(load, [item for _, item in batch]))
        for (guess, item), page in zip(batch, loaded):
            if not page:
                continue
            kind = page.content_kind() or item.kind or (guess if page.plausible(guess) else "")
            if kind == "article" and guess == "service":
                kind = guess  # WordPress potrafi oznaczyć jako Article każdą stronę, także ofertę
            if kind in need and _add(site, page, kind):
                need.remove(kind)


def _harvest(site: Site, listing: Page) -> None:
    """Blog poza mapą strony: adresy wpisów bierzemy z jego strony głównej."""
    known = {page_key(f.url) for f in site.found} | {page_key(listing.url)}
    prefix = urlsplit(listing.url).path.rstrip("/") + "/"
    for link in listing.links:
        target = clean(link.url)
        path = urlsplit(target).path
        if not link.nav and path.startswith(prefix) and page_key(target) not in known and not SKIP.search(path) \
                and net.registrable(target) == net.registrable(site.base) and classify(target) == "article":
            known.add(page_key(target))
            site.found.append(Found(target, "article", order=len(site.found)))
