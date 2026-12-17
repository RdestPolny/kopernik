"""Bounded same-site HTML discovery. Each connection is pinned to a verified IP."""

import gzip, io
import ipaddress, re, time, threading
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlsplit, urljoin, unquote, quote
from collections import Counter
import certifi, pycurl, dns.resolver
from bs4 import BeautifulSoup
from defusedxml.ElementTree import fromstring
from protego import Protego


class Problem(ValueError):
    pass


def domain(value):
    s = value.strip()
    try:
        p = urlsplit(s if "://" in s else "https://" + s)
        h = (p.hostname or "").rstrip(".").encode("idna").decode().lower()
        if (
            p.netloc.lower().rstrip(".") != (p.hostname or "").rstrip(".")
            or p.scheme not in ("http", "https")
            or not re.fullmatch(r"(?:[a-z0-9][a-z0-9-]{0,62}\.)+[a-z]{2,63}", h)
        ):
            raise ValueError()
        return h
    except ValueError:
        raise Problem("Podaj publiczną domenę bez portu i danych logowania.")


def clean(base, href, redirect=False):
    try:
        u = urljoin(base, href.strip())
        p = urlsplit(u)
        h = domain(u)
        if (
            h.removeprefix("www.") != domain(base).removeprefix("www.")
            or len(u) > 600
            or "\\" in u
        ):
            return
        if redirect and (p.scheme != "https" or p.query):
            return
        path = quote(p.path or "/", safe="/%:@-._~")
        if not redirect and (
            p.query
            or re.search(
                r"(?i)\.(?!html?$|php$)[a-z0-9]{2,5}$|/(?:account|wishlist|widgets/|navigation/|pomoc/|wp-|tag/|author/|page/|koszyk|cart|checkout|login|logout|privacy|polityka-|regulamin|kariera|rodo|cookies|moje-konto|search/)",
                path,
            )
        ):
            return
        return "https://" + h + path
    except ValueError:
        return


def resolve(host):
    try:
        ips = [str(a) for a in dns.resolver.resolve(host + ".", "A", lifetime=2)]
        if not ips or any(
            not ipaddress.ip_address(i).is_global
            or ipaddress.ip_address(i).is_multicast
            for i in ips
        ):
            raise Problem("Adres poza publiczną siecią.")
        return ips[0]
    except dns.exception.DNSException:
        raise Problem("Nie udało się rozwiązać nazwy domeny (DNS).")


class Client:
    def __init__(self):
        self.until = time.monotonic() + 22
        self.lock = threading.Lock()
        self.requests = 0
        self.ips = {}
        self.rules = None

    def get(self, url):
        for _ in range(4):
            if self.rules and not self.rules.can_fetch(url, "KopernikBot"):
                raise Problem("Blokada w robots.txt")
            host = domain(url)
            with self.lock:
                if self.requests >= 20:
                    raise Problem("Limit 20 żądań")
                self.requests += 1
                if host not in self.ips:
                    self.ips[host] = resolve(host)
            ms = min(5500, int(1000 * (self.until - time.monotonic())))
            if ms < 100:
                raise Problem("Upłynął czas audytu")
            buf = bytearray()
            headers = {}

            def receive(data):
                if len(buf) + len(data) > 2_500_000:
                    return 0
                buf.extend(data)
                return len(data)

            def header(line):
                key, _, v = line.decode("latin1").partition(":")
                headers.setdefault(key.lower(), []).append(v.strip())

            with pycurl.Curl() as c:
                for key, val in [
                    (pycurl.URL, url),
                    (pycurl.RESOLVE, [f"{host}:443:{self.ips[host]}"]),
                    (pycurl.PROXY, ""),
                    (pycurl.CAINFO, certifi.where()),
                    (pycurl.TIMEOUT_MS, ms),
                    (pycurl.NOSIGNAL, 1),
                    (pycurl.ACCEPT_ENCODING, ""),
                    (
                        pycurl.USERAGENT,
                        "KopernikBot/3.0 (+https://strategiczni.ai/llms-audit/)",
                    ),
                    (pycurl.WRITEFUNCTION, receive),
                    (pycurl.HEADERFUNCTION, header),
                ]:
                    c.setopt(key, val)
                try:
                    c.perform()
                except pycurl.error as e:
                    raise Problem(
                        {
                            23: "Dokument przekracza 2,5 MB",
                            28: "Serwer nie odpowiedział na czas",
                            60: "Nieprawidłowy certyfikat HTTPS",
                        }.get(e.args[0], f"Błąd połączenia ({e.args[0]})")
                    )
                status = c.getinfo(pycurl.RESPONSE_CODE)
            if status in (301, 302, 307, 308, 303):
                url = clean(url, headers.get("location", [""])[0], True)
                if not url:
                    raise Problem("Przekierowanie poza zakres audytu")
                continue
            if status != 200:
                raise Problem(f"HTTP {status}")
            return url, bytes(buf), headers
        raise Problem("Zbyt wiele przekierowań")


def hint(url, label=""):
    p = unquote(urlsplit(url).path).lower().strip("/")
    if not p or p in ("pl", "en", "de", "fr", "es", "it", "uk", "cz"):
        return "Główna"
    if re.search(r"^blog/(kategoria|category|tag|autor)/", p):
        return "Kategoria"
    if re.fullmatch(
        "(?:pl/)?(blog|poradnik|aktualnosci|artykuly|baza-wiedzy|news|porady)", p
    ):
        return "Blog"
    for pat, name in [
        (r"(?:^|/)(kontakt|contact)(?:-|$)", "Kontakt"),
        (r"(?:^|/)(o-nas|about|zespol|o-firmie|team|firma)\b", "Firma"),
        (
            r"(blog/|poradnik/|artykuly/|news/|porady/|aktualnosci/|baza-wiedzy/|^jak-|^co-to-|^czy-|^ile-|^dlaczego-|/20\d\d/)",
            "Artykuł",
        ),
        (
            r"(^|/)(kategoria|category|kolekcje|product-category|kategoria-produktu)/|^(sklep|produkty|uslugi|oferta)$",
            "Kategoria",
        ),
        (r"(^|/)(produkt|product|produkty|products|p|sklep)/", "Produkt"),
        (
            r"uslug|oferta|service|specjalizac|pozycjonowanie|zakladanie|doradztwo|montaz|szkolenia|ksiegowosc|projektowanie|leczenie|audyt|outsourcing",
            "Usługa",
        ),
    ]:
        if re.search(pat, p + " " + label.lower()) or re.search(pat, p):
            return name
    return "Inna"


def clusters(pool):
    groups = {}
    for u, k in pool.items():
        if k != "Artykuł":
            continue
        words = set(
            re.findall("[a-ząćęłńóśźż]{5,}", unquote(urlsplit(u).path).lower())
        ) - set(
            "poradnik artykuly artykul aktualnosci wiedzy porady dlaczego ktore ktory jakie warto kiedy wszystko musisz wiedziec najlepsze wybrac".split()
        )
        for w in sorted(words):
            groups.setdefault(w, []).append(u)
    found = []
    for w, urls in sorted(groups.items(), key=lambda x: -len(x[1])):
        if len(urls) >= 3 and not any(urls[:3] == g["examples"] for g in found):
            found.append(dict(word=w, count=len(urls), examples=urls[:3]))
        if len(found) == 5:
            break
    return found


def crawl(value, inspect):
    start = "https://" + domain(value) + "/"
    c = Client()
    notes = []
    pool = {}
    pages = []
    tried = set()
    maps = []
    try:
        ru, b, _ = c.get(start + "robots.txt")
        rules = b.decode("utf8", "replace")
        if "<html" in rules.lower():
            raise Problem("zwrócono HTML")
        maps = re.findall(r"(?im)^sitemap:\s*(\S+)", rules)
        c.rules = Protego.parse(rules)
    except Problem as e:
        if str(e) == "HTTP 404":
            c.rules = Protego.parse("")
        elif str(e).startswith(
            ("HTTP 5", "HTTP 429", "HTTP 403", "HTTP 401", "Serwer")
        ):
            raise Problem(f"robots.txt — {e}. Spróbuj później.")
        notes.append(f"robots.txt — {e}")

    def page(url):
        try:
            u, body, h = c.get(url)
            if b"<html" not in body.lower() and b"<body" not in body.lower():
                raise Problem("Brak dokumentu HTML")
            soup = BeautifulSoup(body, "lxml")
            links = []
            shop = bool(
                soup.select_one(
                    'a[href*="checkout"],a[href*="koszyk"],.product-name,.product-card,.woocommerce-loop-product__link'
                )
            )
            for a in soup.select("a[href],div[data-url^='/']")[:1200]:
                v = clean(u, a.get("href") or a.get("data-url", ""))
                if v:
                    k = hint(v, a.get_text(" ", strip=True)[:80])
                    classes = " ".join(a.get("class", []))
                    if re.search(
                        "product-name|product-link|product-item-link|loop-product__link|product-title|product-image-link|product-thumbnail",
                        classes,
                    ):
                        k = "Produkt"
                    elif (
                        shop
                        and k == "Inna"
                        and ("nav-item" in classes or "category" in classes)
                    ):
                        k = "Kategoria"
                    links.append((v, k))
            report = inspect(
                u,
                "Główna" if url == start else pool.get(url, hint(u)),
                soup,
                h,
                c.rules,
            )
            return report, links
        except Problem as e:
            return str(e), []
        except (ValueError, TypeError, AttributeError, RecursionError, UnicodeError):
            return "Nie udało się odczytać struktury HTML", []

    def collect(url, result):
        data, links = result
        if isinstance(data, str):
            notes.append(f"{url} — {data}")
            return
        if any(d["url"] == data["url"] for d in pages):
            return
        pages.append(data)
        for v, k in links:
            if (
                len(pool) < 4000
                and k != "Główna"
                and (v not in pool or pool[v] == "Inna")
            ):
                pool[v] = k

    def sitemap(url):
        try:
            _, body, _ = c.get(url)
            if body.startswith(b"\x1f\x8b"):
                with gzip.GzipFile(fileobj=io.BytesIO(body)) as gz:
                    body = gz.read(4_000_001)
                if len(body) > 4_000_000:
                    return False, []
            root = fromstring(body)
            return root.tag.endswith("sitemapindex"), [
                e.text
                for e in root.iter()
                if e.tag.endswith("loc")
                and e.text
                and e.tag.split("}")[-1] == "loc"
                and "image" not in e.tag
                and "video" not in e.tag
            ][:5000]
        except Exception:
            return False, []

    with ThreadPoolExecutor(4) as ex:
        home = ex.submit(page, start)
        sm = clean(start, maps[0], True) if maps else None
        index, locs = sitemap(sm or start + "sitemap.xml")
        collect(start, home.result())
        if not locs:
            index, locs = sitemap(start + "sitemap_index.xml")
        lists = [locs]
        if index:
            children = {}
            for loc in locs:
                v = clean(start, loc, True)
                if v:
                    children.setdefault(re.sub(r"\d+", "", v), v)
            selected = sorted(
                children.values(),
                key=lambda u: not re.search("product|page-|post-|service|blog", u),
            )[:4]
            lists = []
            for source, (idx, ls) in zip(selected, ex.map(sitemap, selected)):
                if idx:
                    continue
                lists.append(ls)
                inferred = next(
                    (
                        name
                        for token, name in [
                            ("product-category", "Kategoria"),
                            ("product", "Produkt"),
                            ("post-", "Artykuł"),
                            ("service", "Usługa"),
                        ]
                        if token in source.lower()
                    ),
                    None,
                )
                if inferred:
                    for loc in ls[:550]:
                        v = clean(start, loc)
                        if v and hint(v) == "Inna" and pool.get(v, "Inna") == "Inna":
                            pool[v] = inferred
        from itertools import zip_longest

        for row in zip_longest(*lists):
            if len(pool) >= 3000:
                break
            for loc in row:
                if loc and (v := clean(start, loc)) and hint(v) != "Główna":
                    pool.setdefault(v, hint(v))
        if not any(lists):
            notes.append(
                "Brak czytelnej mapy XML. Próbkę wybrano z linków wewnętrznych."
            )
        for limit in (4, 3, 2):
            used = Counter(d["kind"] for d in pages)
            batch = []
            priority = [
                "Usługa",
                "Produkt",
                "Artykuł",
                "Firma",
                "Kategoria",
                "Blog",
                "Kontakt",
                "Inna",
            ]
            if "Artykuł" not in pool.values():
                priority.insert(0, "Blog")
            available = [
                u
                for u in pool
                if u.lower().rstrip("/") not in tried
                and (not c.rules or c.rules.can_fetch(u, "KopernikBot"))
            ]
            available = list(
                {u.lower().rstrip("/"): u for u in reversed(available)}.values()
            )[::-1]
            for i in range(min(limit, 8 - len(pages), len(available))):
                u = min(
                    available,
                    key=lambda u: (
                        used[pool[u]] + (1.5 if pool[u] == "Inna" else 0),
                        priority.index(pool[u]),
                        0 if pool[u] == "Artykuł" else len(u),
                    ),
                )
                available.remove(u)
                if u.lower().rstrip("/") in tried:
                    continue
                batch.append(u)
                tried.add(u.lower().rstrip("/"))
                used[pool[u]] += 1
            if not batch:
                break
            for u, result in zip(batch, ex.map(page, batch)):
                collect(u, result)
    if not pages:
        raise Problem("Nie udało się zbadać strony. " + " • ".join(notes[:3]))
    return dict(
        pages=pages,
        notes=notes,
        found=len(pool),
        topics=clusters(pool),
        requests=c.requests,
        discovery=dict(Counter(pool.values())),
    )
