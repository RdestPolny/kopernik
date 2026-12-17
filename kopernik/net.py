"""Pobieranie z sieci: ochrona przed SSRF, limity rozmiaru i czasu."""
import ipaddress
import re
import socket
import time
import zlib
from dataclasses import dataclass, field
from urllib.parse import urljoin, urlsplit, urlunsplit

import requests

from .config import CRAWLER_UA, FIRECRAWL_KEY, log

HEADERS = {"User-Agent": CRAWLER_UA, "Accept": "text/html,application/xhtml+xml,*/*;q=0.8",
           "Accept-Language": "pl,en;q=0.7"}
SECOND_LEVEL = {"com", "net", "org", "co", "gov", "edu", "info", "biz", "waw", "ac"}


class TargetError(ValueError):
    """Adresu nie wolno lub nie da się audytować. Treść trafia do użytkownika."""


@dataclass
class Response:
    url: str
    status: int = 0
    text: str = ""
    headers: dict = field(default_factory=dict)
    ms: int = 0
    error: str = ""

    @property
    def ok(self) -> bool:
        return self.status == 200 and not self.error


def normalize(raw: str) -> str:
    """'Firma.pl/' → 'https://firma.pl'. Pusty wynik oznacza niepoprawny adres."""
    value = (raw or "").strip()
    if not value:
        return ""
    if not re.match(r"^https?://", value, re.I):
        value = "https://" + value.lstrip("/")
    try:
        parts = urlsplit(value)
        host = (parts.hostname or "").rstrip(".").encode("idna").decode()
        port = f":{parts.port}" if parts.port else ""
    except (ValueError, UnicodeError):
        return ""
    if "." not in host or parts.username or parts.password:
        return ""
    return urlunsplit((parts.scheme.lower(), host + port, parts.path.rstrip("/"), "", ""))


def domain_key(url: str) -> str:
    """Stabilny identyfikator domeny raportu: host bez www."""
    host = urlsplit(normalize(url)).hostname or ""
    return re.sub(r"[^a-z0-9.-]", "_", host.removeprefix("www."))[:200]


def registrable(url: str) -> str:
    """Domena rejestrowalna: blog.firma.com.pl → firma.com.pl."""
    labels = (urlsplit(url).hostname or "").lower().split(".")
    size = 3 if len(labels) > 2 and labels[-2] in SECOND_LEVEL and len(labels[-1]) == 2 else 2
    return ".".join(labels[-size:])


def assert_public(url: str) -> None:
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or parts.port not in (None, 80, 443):
        raise TargetError("Obsługujemy tylko publiczne adresy http i https.")
    host = parts.hostname or ""
    try:
        addresses = {item[4][0] for item in socket.getaddrinfo(host, parts.port or 443)}
    except (OSError, UnicodeError) as exc:
        raise TargetError(f"Nie znaleziono domeny {host}. Sprawdź, czy adres jest poprawny.") from exc
    if not addresses or any(not ipaddress.ip_address(a.split("%")[0]).is_global for a in addresses):
        raise TargetError("Ten adres prowadzi do sieci prywatnej i nie może być audytowany.")


def fetch(url: str, *, timeout: float = 12, max_bytes: int = 3_000_000, hops: int = 5) -> Response:
    """GET, który nigdy nie rzuca wyjątku. Każde przekierowanie przechodzi kontrolę adresu."""
    current, started = url, time.monotonic()
    try:
        for _ in range(hops + 1):
            assert_public(current)
            with requests.get(current, headers=HEADERS, timeout=(6, timeout), stream=True,
                              allow_redirects=False) as res:
                ms = int(res.elapsed.total_seconds() * 1000)
                if res.is_redirect:
                    current = urljoin(current, res.headers["location"])
                    continue
                body = bytearray()
                for chunk in res.iter_content(65536):
                    body += chunk
                    if len(body) >= max_bytes or time.monotonic() - started > timeout * 2:
                        break
                return Response(current, res.status_code, _decode(bytes(body), res),
                                {k.lower(): v for k, v in res.headers.items()}, ms)
        return Response(current, error="zbyt wiele przekierowań")
    except TargetError as exc:
        return Response(current, error=str(exc))
    except (requests.RequestException, OSError, ValueError) as exc:
        return Response(current, error=type(exc).__name__)


def _decode(body: bytes, res: requests.Response) -> str:
    if body[:2] == b"\x1f\x8b":  # sitemap.xml.gz; limit chroni przed bombą zip
        try:
            body = zlib.decompressobj(31).decompress(body, 20_000_000)
        except zlib.error:
            return ""
    declared = re.search(r"charset=([\w-]+)", res.headers.get("content-type", ""), re.I)
    in_html = re.search(rb"charset=[\"']?([\w-]+)", body[:2048], re.I)
    charset = declared.group(1) if declared else in_html.group(1).decode() if in_html else "utf-8"
    try:
        return body.decode(charset, "replace")
    except LookupError:
        return body.decode("utf-8", "replace")


def render(url: str) -> str:
    """HTML po wykonaniu JavaScriptu (Firecrawl, płatne). Pusty tekst, gdy się nie uda."""
    if not FIRECRAWL_KEY:
        return ""
    try:
        res = requests.post(
            "https://api.firecrawl.dev/v1/scrape", headers={"Authorization": f"Bearer {FIRECRAWL_KEY}"},
            json={"url": url, "formats": ["rawHtml"], "timeout": 25000}, timeout=35)
        res.raise_for_status()
        return (res.json().get("data") or {}).get("rawHtml") or ""
    except (requests.RequestException, ValueError) as exc:
        log.warning("Firecrawl %s: %s", url, type(exc).__name__)
        return ""
