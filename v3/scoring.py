import re, json
from statistics import mean

from crawl import Problem, clean, hint

WEIGHTS = {"Dostęp": 30, "Treść": 25, "Wiarygodność": 20, "Funkcja strony": 25}


def inspect(url, kind, s, h, rules):
    def meta(key):
        tag = s.select_one(f'meta[property="{key}" i],meta[name="{key}" i]')
        return tag.get("content", "").strip() if tag else ""

    title = s.title.get_text(strip=True)[:160] if s.title else ""
    brand = meta("og:site_name")[:70]
    nodes = []

    def walk(v):
        if isinstance(v, list):
            for x in v:
                walk(x)
        if isinstance(v, dict):
            if "@type" in v:
                nodes.append(v)
            for x in v.values():
                walk(x)

    for script in s.select('script[type="application/ld+json"]')[:25]:
        try:
            walk(json.loads(script.get_text()))
        except (ValueError, RecursionError):
            pass

    def typed(p):
        return [v for v in nodes if re.search(p, str(v.get("@type")), re.I)]

    articles = typed(r"Article|BlogPosting")
    products = typed("Product")
    if kind not in ["Główna", "Blog", "Kategoria"]:
        if (
            len(products) == 1
            or s.select_one('form.cart, [itemtype$="/Product"]')
            and len(products) < 2
        ):
            kind = "Produkt"
        elif kind not in ("Firma", "Kontakt", "Usługa", "Produkt") and (
            len(articles) == 1
            or (
                kind == "Inna"
                and meta("og:type") == "article"
                and meta("article:published_time")
            )
            or len(s.select("article")) == 1
            and s.select_one("article time")
        ):
            kind = "Artykuł"
        elif typed("Service") and kind == "Inna":
            kind = "Usługa"
        elif typed("AboutPage"):
            kind = "Firma"
        elif typed("ContactPage"):
            kind = "Kontakt"
        elif len(products) > 1 or len(articles) > 1:
            kind = "Kategoria"
    robots = ",".join([meta("robots"), meta("googlebot"), *h.get("x-robots-tag", [])])
    canon = s.select_one("link[rel~=canonical]")
    for el in s.select("script,style,noscript,svg,template,[hidden]"):
        el.extract()
    contact = s.select_one(
        'a[href^="tel:"],a[href^="mailto:"],a[href*="kontakt"],a[href*="contact"],form input[type=email]'
    )
    about = s.select_one(
        'a[href*="o-nas"],a[href*="zespol"],a[href*="about"],a[href*="o-firmie"]'
    )
    links = {
        u
        for a in s.select("a[href]")[:1200]
        if (u := clean(url, a["href"])) and u.rstrip("/") != url.rstrip("/")
    }
    whole = s.get_text(" ", strip=True)
    for el in s.select("footer,nav,aside,.CookieMonsterBox,.modal,.blog-brief"):
        el.extract()
    body = s.select_one("main,[role=main]") or s.body or s
    if kind == "Artykuł" and len(body.select("article")) == 1:
        body = body.select_one("article")
    text = body.get_text(" ", strip=True)
    if len(text) < 65 or re.search(
        "just a moment|attention required|access denied|sprawdzanie przeglądarki",
        title,
        re.I,
    ):
        raise Problem("Brak czytelnej treści HTML lub blokada robota")

    def has(pattern, source=text):
        m = re.search(pattern, source, re.I)
        return m.group() if m else ""

    checks = []

    def add(group, name, proof, fix, weight=1):
        checks.append(
            dict(
                group=group,
                name=name,
                ok=bool(proof),
                proof=str(proof)[:150] if proof else "Nie wykryto w pobranym HTML",
                fix=fix,
                w=weight,
            )
        )

    def purpose(*args):
        add("Funkcja strony", *args)

    def trust(*args):
        add("Wiarygodność", *args)

    if rules is not None:
        for bot in ["Googlebot", "OAI-SearchBot", "PerplexityBot"]:
            add(
                "Dostęp",
                bot,
                rules.can_fetch(url, bot) and "Dozwolone przez robots.txt",
                f"Sprawdź reguły robots.txt dla {bot}. Zezwól na dostęp, jeśli treść ma być publiczna.",
            )
            if not checks[-1]["ok"]:
                checks[-1]["proof"] = "Blokada w robots.txt"
    add(
        "Dostęp",
        "Indeksowanie",
        not has(r"\b(noindex|none)\b", robots) and "Bez noindex w meta i nagłówkach",
        "Sprawdź, czy wykluczenie strony z indeksu jest zamierzone.",
        4,
    )
    if not checks[-1]["ok"]:
        checks[-1]["proof"] = robots[:150]
    add(
        "Dostęp",
        "Adres kanoniczny",
        canon and canon.get("href"),
        "Wskaż preferowany adres przez link rel=canonical.",
    )
    add(
        "Treść",
        "Opisowy tytuł",
        title
        if title.lower() not in ("home", "strona główna", "start", "homepage")
        else "",
        "Nazwij temat strony i markę w title.",
        2,
    )
    if title and not checks[-1]["ok"]:
        checks[-1]["proof"] = "Ogólny tytuł: " + title
    headings = [
        x.get_text(" ", strip=True) for x in body.select("h1") if x.get_text(strip=True)
    ]
    add(
        "Treść",
        "Główny nagłówek",
        next(
            (
                h
                for h in headings
                if not re.fullmatch(
                    "skontaktuj się z nami|kontakt|napisz do nas|newsletter|zapytaj o ofertę|zobacz na mapie|pokaż na mapie|znajdź nas na mapie",
                    h.strip(" <>»«→"),
                    re.I,
                )
                or kind == "Kontakt"
            ),
            None,
        ),
        "Dodaj nagłówek H1 opisujący temat strony.",
        2,
    )
    if headings and not checks[-1]["ok"]:
        checks[-1]["proof"] = "H1 poza głównym tematem: " + ", ".join(headings)[:140]
    if kind != "Kontakt":
        add(
            "Treść",
            "Podział na sekcje",
            next(
                (
                    x.get_text(" ", strip=True)
                    for x in body.select("h2,h3")
                    if x.get_text(strip=True)
                ),
                None,
            ),
            "Podziel opis na sekcje z nagłówkami odpowiadającymi na pytania klientów.",
        )
        add(
            "Treść",
            "Czytelny fragment",
            next(
                (
                    x.get_text(" ", strip=True)
                    for x in body.select("p,li,dd")
                    if len(x.get_text(strip=True)) >= 80
                ),
                None,
            ),
            "Podaj konkretną odpowiedź lub opis w akapicie dostępnym bez JavaScript.",
        )
    trust(
        "Droga do kontaktu",
        contact and (contact.get("href") or "Formularz"),
        "Dodaj widoczny link do kontaktu, telefonu lub e-maila.",
    )
    if kind == "Artykuł":
        related = next(
            (
                v
                for a in body.select("a[href]")[:500]
                if (v := clean(url, a["href"]))
                and v.rstrip("/") != url.rstrip("/")
                and hint(v) in ("Artykuł", "Usługa", "Produkt")
            ),
            None,
        )
        purpose(
            "Powiązane treści",
            related,
            "Sprawdź, czy w treści są linki do uzupełniających poradników, produktów lub usług. Nie rozpoznajemy wszystkich formatów adresów.",
        )
        author = body.select_one("[rel~=author],.author,.byline,[itemprop=author]")
        by = next((x.get("author") for x in articles if x.get("author")), None)
        trust(
            "Autor",
            (author and author.get_text(" ", strip=True))
            or meta("author")
            or by
            or has(r"\bautor(?:ka)?\s*:\s*[^|]{3,48}"),
            "Podpisz tekst i podlinkuj profil autora z opisem jego doświadczenia.",
            3,
        )
        profile = body.select_one(
            'a[rel~=author],.author a[href],a[href*="/autor/"],a[href*="/author/"]'
        )
        trust(
            "Profil autora",
            (profile and profile.get("href"))
            or (isinstance(by, dict) and by.get("url")),
            "Podlinkuj stronę autora lub zespołu redakcyjnego z opisem kompetencji.",
            2,
        )
        date = body.select_one("time[datetime],[itemprop=datePublished]")
        purpose(
            "Data publikacji",
            meta("article:published_time")
            or next(
                (x.get("datePublished") for x in articles if x.get("datePublished")),
                None,
            )
            or (date and (date.get("datetime") or date.get_text(strip=True)))
            or has(r"\b\d{1,2}[./-]\d{1,2}[./-]20\d\d\b", text[:350]),
            "Pokaż datę publikacji obok tytułu i oznacz ją przez datePublished.",
            2,
        )
        purpose(
            "Dane artykułu",
            articles and articles[0]["@type"],
            "Dodaj Article lub BlogPosting zgodne z widoczną treścią.",
        )
    else:
        trust(
            "Identyfikacja firmy",
            has(r"\b(?:NIP|KRS|REGON)\s*:?\s*[\d -]{8,}", whole)
            or next(
                (
                    x.get("name")
                    for x in typed("Organization|LocalBusiness|Corporation")
                    if x.get("name")
                ),
                None,
            )
            or (about and about.get("href")),
            "Ułatw weryfikację firmy przez link do informacji o niej lub dane rejestrowe.",
        )
    if kind in ("Firma", "Usługa", "Główna"):
        evidence = body.select_one(
            'a[href*="case-stud"],a[href*="realizac"],a[href*="referenc"],a[href*="zespol"],a[href*="portfolio"],a[href*="team"]'
        )
        trust(
            "Dowody doświadczenia",
            (evidence and evidence.get("href"))
            or has(
                r"\d+\+? (?:lat|klient|projekt|wdroże|realizac)|od (?:19|20)\d\d|(?:19|20)\d\d roku"
            ),
            "Pokaż staż, liczbę wykonanych projektów lub odsyłacz do zespołu i realizacji.",
            2,
        )
    if kind == "Produkt":
        purpose(
            "Cena",
            has(r"\d[\d ,.]*\s*(zł|pln|eur|usd|€)|[$€]\s*\d+")
            or meta("product:price:amount"),
            "Pokaż cenę z walutą, jeśli produkt ma publiczną cenę.",
            2,
        )
        purpose(
            "Dostępność",
            has(
                "dostępn|w magazynie|brak w magazynie|in stock|out of stock|na zamówienie|do koszyka"
            ),
            "Pokaż stan magazynowy lub termin realizacji.",
        )
        purpose(
            "Dane produktu",
            products and products[0].get("offers") and "Product + offers",
            "Uzupełnij Product o ofertę zgodną z kartą produktu.",
        )
    elif kind == "Usługa":
        purpose(
            "Warunki współpracy",
            has(
                r"cennik|koszt|wycen|\bzł\b|etap|proces|krok po kroku|w ramach|zakres|obejmuje|termin"
            ),
            "Wyjaśnij zakres prac, przebieg lub zasady wyceny.",
            2,
        )
        purpose(
            "Przykłady doświadczenia",
            has(
                r"realizacj|case stud|przykład|referencj|doświadczeni|zaufali|obsłużyliśmy|opini[ae]"
            ),
            "Pokaż przykład zlecenia, rezultat lub referencje przy opisie usługi.",
        )
    elif kind in ("Firma", "Kontakt"):
        purpose(
            "Bezpośredni kontakt",
            has(r"[\w.+-]+@[\w.-]+\.\w+|\+48[\d -]{9,}", whole),
            "Udostępnij firmowy adres e-mail lub numer telefonu w tekście.",
        )
        if kind == "Firma":
            purpose(
                "Historia lub zespół",
                has(
                    r"zespoł|zespół|doświadczeni|od (?:19|20)\d\d|\d+ lat|założy|powstał"
                ),
                "Przedstaw osoby odpowiedzialne za ofertę oraz ich doświadczenie.",
            )
    elif kind != "Artykuł":
        purpose(
            "Odnośniki do podstron",
            len(links) >= 2 and f"Linki wewnętrzne: {len(links)}",
            "Dodaj bezpośrednie linki HTML do powiązanych podstron.",
        )
        if kind == "Główna":
            purpose(
                "Nazwa witryny",
                brand
                or next(
                    (
                        x.get("name")
                        for x in typed("Organization|WebSite")
                        if x.get("name")
                    ),
                    None,
                ),
                "Podaj nazwę marki w og:site_name lub WebSite.",
            )
    groups = {g: ratio([x for x in checks if x["group"] == g]) for g in WEIGHTS}
    return dict(
        url=url,
        title=title,
        kind=kind,
        brand=brand,
        groups=groups,
        score=weighted(groups),
        checks=checks,
        headings=len(headings),
    )


def ratio(items):
    return round(
        100 * sum(x["w"] for x in items if x["ok"]) / sum(x["w"] for x in items)
    )


def weighted(groups):
    return round(sum(groups[k] * w for k, w in WEIGHTS.items()) / 100)


def summarize(result):
    pages = result["pages"]
    titles = [p["title"].casefold().strip() for p in pages]
    for p in pages:
        if p["title"] and titles.count(p["title"].casefold().strip()) > 1:
            for c in p["checks"]:
                if c["name"] == "Opisowy tytuł":
                    c.update(
                        ok=False,
                        proof="Powtarzający się title: " + p["title"],
                        fix="Nadaj każdej stronie osobny tytuł opisujący jej zawartość.",
                    )
            p["groups"]["Treść"] = ratio(
                [c for c in p["checks"] if c["group"] == "Treść"]
            )
            p["score"] = weighted(p["groups"])
    groups = {k: round(mean(p["groups"][k] for p in pages)) for k in WEIGHTS}
    issues = {}
    for p in pages:
        for c in p["checks"]:
            if c["ok"]:
                continue
            row = issues.setdefault(
                c["name"], dict(name=c["name"], fix=c["fix"], urls=[], impact=0)
            )
            row["urls"].append(p["url"])
            row["impact"] += (
                WEIGHTS[c["group"]]
                * c["w"]
                / sum(x["w"] for x in p["checks"] if x["group"] == c["group"])
                / len(pages)
            )
    return dict(
        **result,
        groups=groups,
        score=weighted(groups),
        issues=sorted(
            issues.values(),
            key=lambda i: (
                i["name"]
                not in ("Indeksowanie", "Googlebot", "OAI-SearchBot", "PerplexityBot"),
                -i["impact"],
            ),
        ),
    )
