"""Jedna podstrona: HTML → fakty potrzebne do oceny."""
import json
import re
from dataclasses import dataclass, field
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup

from .net import Response, registrable

ARTICLE_TYPES = {"article", "blogposting", "newsarticle", "techarticle", "report"}
TEXT_TAGS = ["h1", "h2", "h3", "h4", "p", "li", "td", "th", "blockquote", "dt", "dd"]
NAV_TAGS = ["nav", "header", "footer", "aside"]


@dataclass
class Link:
    url: str
    text: str
    nav: bool      # menu, nagłówek lub stopka
    main: bool     # w treści głównej


@dataclass
class Page:
    url: str
    kind: str
    status: int = 200
    ms: int = 0
    title: str = ""
    description: str = ""
    lang: str = ""
    canonical: str = ""
    robots: str = ""
    site_name: str = ""
    og_type: str = ""
    text: str = ""
    words: int = 0
    raw_words: int = 0             # słowa widoczne bez JavaScriptu
    headings: list[tuple[int, str]] = field(default_factory=list)
    links: list[Link] = field(default_factory=list)
    schema: list[dict] = field(default_factory=list)
    schema_types: set[str] = field(default_factory=set)
    schema_broken: int = 0
    images: int = 0
    images_alt: int = 0
    lists: int = 0
    tables: int = 0
    paragraphs: int = 0
    long_paragraphs: int = 0
    byline: str = ""
    dates: list[str] = field(default_factory=list)
    has_tel: bool = False
    has_mail: bool = False
    has_form: bool = False
    has_address: bool = False
    has_tax_id: bool = False
    scripts: int = 0
    rendered: bool = False

    @property
    def needs_js(self) -> bool:
        return self.status == 200 and not self.rendered and self.words < 60 and self.scripts >= 3

    def nodes(self, types: set[str]) -> list[dict]:
        return [n for n in self.schema if types & node_types(n)]

    def content_kind(self) -> str:
        """Typ wynikający z samej treści; pusty, gdy treść nie rozstrzyga."""
        products = len(self.nodes({"product", "productgroup"}))
        listing = bool(self.schema_types & {"collectionpage", "searchresultspage"})
        if self.kind in ("about", "contact", "homepage"):
            return ""
        if listing or products > 1 and "itemlist" in self.schema_types:
            return "category"
        if products == 1 and self.kind != "category" or self.og_type == "product":
            return "product"
        # Część serwisów oznacza jako Article wszystko, dlatego jasny adres oferty jest ważniejszy.
        if self.schema_types & ARTICLE_TYPES and self.kind in ("", "article"):
            return "article"
        return ""

    def plausible(self, guess: str) -> bool:
        """Czy strona o nieznanym typie może być tym, na co wygląda jej miejsce w serwisie."""
        if guess == "article":
            return self.words > 250 and bool(self.dates or self.byline)
        return self.words > 80


def node_types(node: dict) -> set[str]:
    raw = node.get("@type") or []
    return {str(t).rsplit("/", 1)[-1].lower() for t in (raw if isinstance(raw, list) else [raw])}


def _walk(node):
    if isinstance(node, dict):
        if node.get("@type"):
            yield node
        for value in node.values():
            yield from _walk(value)
    elif isinstance(node, list):
        for value in node:
            yield from _walk(value)


def squash(text) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()


def parse(res: Response, kind: str, raw_words: int | None = None, rendered: bool = False) -> Page:
    page = Page(res.url, kind, res.status, res.ms, rendered=rendered)
    if not res.text:
        return page
    soup = BeautifulSoup(res.text, "lxml")

    def meta(**attrs) -> str:
        tag = soup.find("meta", attrs=attrs)
        return squash(tag.get("content")) if tag else ""

    page.title = squash(soup.title.get_text()) if soup.title else ""
    page.description = meta(name=re.compile("^description$", re.I))
    page.lang = squash(soup.html.get("lang")).lower() if soup.html else ""
    page.robots = " ".join([meta(name=re.compile("^robots$", re.I)), meta(name=re.compile("^googlebot$", re.I)),
                            res.headers.get("x-robots-tag", "")]).lower()
    page.site_name, page.og_type = meta(property="og:site_name"), meta(property="og:type").lower()
    canonical = soup.find("link", rel="canonical")
    page.canonical = urljoin(res.url, canonical.get("href") or "") if canonical else ""

    for script in soup.find_all("script", type=re.compile(r"ld\+json", re.I)):
        try:
            page.schema += list(_walk(json.loads(script.string or script.get_text() or "", strict=False)))
        except ValueError:
            page.schema_broken += 1
    for node in page.schema:
        page.schema_types |= node_types(node)
    for tag in soup.find_all(attrs={"itemtype": True}):
        page.schema_types.add(str(tag["itemtype"]).rstrip("/").rsplit("/", 1)[-1].lower())

    page.scripts = len(soup.find_all("script"))
    body = soup.body or soup
    for tag in body(["script", "style", "noscript", "template", "svg", "iframe"]):
        tag.decompose()
    whole = squash(body.get_text(" "))
    page.words = len(whole.split())
    page.raw_words = page.words if raw_words is None else raw_words

    main = max(body.find_all(["main", "article"]) or [body], key=lambda t: len(t.get_text()))
    if len(main.get_text()) < 0.35 * len(body.get_text()):
        main = body

    def outside(tag) -> bool:
        for parent in tag.parents:
            if parent is main:
                return False
            if parent.name in NAV_TAGS and not (parent.name == "header" and parent.find_parent("article")):
                return True
        return False

    _read_links(page, body, main)
    page.headings = [(int(h.name[1]), squash(h.get_text(" "))) for h in body.find_all(re.compile("^h[1-4]$"))
                     if squash(h.get_text(" "))]
    images = [i for i in main.find_all("img") if i.get("role") != "presentation"]
    page.images, page.images_alt = len(images), sum(1 for i in images if squash(i.get("alt")))
    page.has_form = any(f.find("textarea") or f.find("input", attrs={"type": ["email", "tel"]})
                        for f in body.find_all("form"))
    page.has_mail |= bool(re.search(r"[\w.+-]+@[\w-]+\.[a-z]{2,}", whole, re.I))
    page.has_tel |= bool(re.search(r"(?:\+\d{2}|tel\.?:?)\s*\d[\d\s()-]{7,}", whole, re.I))
    page.has_address = bool(re.search(r"\b\d{2}-\d{3}\s+[A-ZŁŚŻŹĆ]\w+|\bul\.\s*[A-ZŁŚŻŹĆ]", whole)) or any(
        n.get("address") for n in page.schema)
    page.has_tax_id = bool(re.search(r"\b(?:NIP|KRS|REGON|VAT(?: ID)?)\b\W{0,4}(?:PL)?\W?\d", whole))

    byline = body.find(attrs={"rel": "author"}) or body.find(attrs={"itemprop": "author"}) or body.find(
        attrs={"class": re.compile(r"(?:^|[-_ ])(author|autor|byline)(?:$|[-_ ])", re.I)})
    page.byline = squash(byline.get_text(" "))[:120] if byline else ""
    dates = [squash(n.get(k))[:10] for n in page.nodes(ARTICLE_TYPES) for k in ("datePublished", "dateModified")]
    dates += [meta(property=f"article:{k}_time")[:10] for k in ("published", "modified")]
    dates += [squash(t.get("datetime"))[:10] for t in main.find_all("time", datetime=True)[:3]]
    page.dates = sorted({d for d in dates if re.match(r"\d{4}-\d{2}-\d{2}$", d)})

    blocks = []
    for tag in main.find_all(TEXT_TAGS + ["div"]):
        if tag.find_parent(["li", "td", "blockquote"]) or outside(tag):
            continue
        # Ceny i opinie często siedzą w samym <div>. Bierzemy tylko te bez innych bloków w środku.
        if tag.name == "div" and (tag.find(TEXT_TAGS + ["div"]) or tag.find_parent(TEXT_TAGS)):
            continue
        text = squash(tag.get_text(" "))
        if not text:
            continue
        if tag.name == "p":
            page.paragraphs += 1
            page.long_paragraphs += len(text.split()) > 110
        prefix = "#" * int(tag.name[1]) + " " if re.match("h[1-4]$", tag.name) else "- " if tag.name == "li" else ""
        blocks.append(prefix + text)
    price = _price(page) or meta(property="product:price:amount")
    if price:
        blocks.insert(0, f"Cena: {price}")
    structured, plain = "\n".join(dict.fromkeys(blocks)), squash(main.get_text(" "))
    # Strony budowane z samych <div> nie mają akapitów; wtedy bierzemy surowy tekst.
    page.text = structured if len(structured) > 0.4 * len(plain) else plain
    page.lists = sum(1 for t in main.find_all(["ul", "ol"]) if len(t.find_all("li")) >= 3 and not outside(t))
    page.tables = len(main.find_all("table"))
    return page


def _price(page: Page) -> str:
    """Cena z danych strukturalnych, gdy strona opisuje jeden produkt."""
    if len(page.nodes({"product", "productgroup"})) != 1:
        return ""
    for node in page.nodes({"offer", "aggregateoffer"}):
        value = squash(node.get("price") or node.get("lowPrice"))
        if re.search("[1-9]", value):
            return f"{value} {squash(node.get('priceCurrency'))}".strip()
    return ""


def _read_links(page: Page, body, main) -> None:
    menu = re.compile(r"menu|navbar|footer", re.I)
    for a in body.find_all("a", href=True):
        href = a["href"].strip()
        page.has_tel |= href.lower().startswith("tel:")
        page.has_mail |= href.lower().startswith("mailto:") or "email-protection" in href
        if href.startswith("#"):
            continue
        try:
            target = urljoin(page.url, href)
            if urlsplit(target).scheme not in ("http", "https"):
                continue
        except ValueError:
            continue
        nav = bool(a.find_parent(NAV_TAGS) or a.find_parent(["ul", "div"], class_=menu))
        page.links.append(Link(target, squash(a.get_text(" ")), nav, not nav and (main is body or main in a.parents)))


def internal(page: Page, link: Link) -> bool:
    return registrable(link.url) == registrable(page.url)
