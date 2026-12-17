import os, tempfile, gzip
from pathlib import Path
import pytest
from bs4 import BeautifulSoup
from fastapi.testclient import TestClient
from crawl import domain, clean, Problem, Client, crawl, clusters
from scoring import inspect
from protego import Protego

tmp = tempfile.TemporaryDirectory()
os.environ["DB_PATH"] = str(Path(tmp.name) / "test.sqlite")
os.environ.pop("DATABASE_URL", None)
os.environ.pop("KOPERNIK_FIRESTORE", None)
if os.getenv("TEST_DATABASE_URL"):
    os.environ["DATABASE_URL"] = os.environ["TEST_DATABASE_URL"]
import main


def html(extra=""):
    return f'<html><head><title>Test</title><meta property="og:type" content="article"></head><body><nav><a href="/kontakt">Kontakt</a></nav><h1>Tytuł</h1><p>{"Tekst strony. " * 10}</p>{extra}</body></html>'.encode()


def checks(kind, extra=""):
    data = inspect(
        "https://example.org/",
        kind,
        BeautifulSoup(html(extra), "lxml"),
        {},
        Protego.parse("User-agent: OAI-SearchBot\nDisallow: /"),
    )
    assert data["kind"] == kind
    return {i["name"]: i["ok"] for i in data["checks"]}


def test_criteria():
    for k in ["Usługa", "Firma", "Produkt", "Kontakt"]:
        c = checks(k)
        assert "Autor" not in c and "Data publikacji" not in c
        assert c["Droga do kontaktu"] and not c["OAI-SearchBot"] and c["Googlebot"]
    assert not checks("Produkt")["Cena"]
    assert checks("Produkt", "<p>29,99 zł</p>")["Cena"]
    a = checks("Artykuł", '<time datetime="2026-03-01"></time>')
    assert not a["Autor"] and a["Data publikacji"]


def test_contact_heading():
    page = html("<h2>Artykuł</h2><h1>&gt; Zobacz na mapie &lt;</h1>")
    soup = BeautifulSoup(page, "lxml")
    soup.h1.decompose()
    r = inspect("https://example.org/blog/test", "Artykuł", soup, {}, None)
    assert not next(c["ok"] for c in r["checks"] if c["name"] == "Główny nagłówek")


def test_scope():
    for v in [
        "127.0.0.1",
        "http://[::1]/",
        "http://localhost",
        "https://a.com:8080",
        "https://foo@bar.org",
    ]:
        with pytest.raises(Problem):
            domain(v)
    assert not clean("https://example.org", "//else.example.org/")
    assert not clean("https://example.org", "/cart?foo")
    assert (
        clusters({f"https://example.org/blog/rowery-{i}": "Artykuł" for i in range(4)})[
            0
        ]["count"]
        == 4
    )


def fake(self, url):
    self.requests += 1
    if url.endswith("robots.txt"):
        b = b"User-agent: *\nAllow: /"
    elif url.endswith("sitemap.xml"):
        b = b"<sitemapindex><sitemap><loc>https://example.org/post-sitemap.xml.gz</loc></sitemap></sitemapindex>"
    elif url.endswith(".gz"):
        b = gzip.compress(
            (
                "<urlset>"
                + "".join(
                    f"<url><loc>https://example.org/wpis-{i}</loc></url>"
                    for i in range(6000)
                )
                + "</urlset>"
            ).encode()
        )
    elif url.endswith("/kontakt"):
        raise Problem("HTTP 503")
    else:
        b = html(
            '<a href="/uslugi/kurs">kurs</a><a href="/produkt/abc">produkt</a><a href="/kontakt">Kontakt</a>'
        )
    return url, b, {}


def test_budget(monkeypatch):
    monkeypatch.setattr(Client, "get", fake)
    r = crawl("example.org", inspect)
    assert len(r["pages"]) == 8 and r["requests"] <= 20 and r["found"] <= 3004
    assert {"Artykuł", "Produkt", "Usługa"} <= {p["kind"] for p in r["pages"]}
    assert any("503" in e for e in r["notes"])


def test_funnel(monkeypatch):
    monkeypatch.setattr(Client, "get", fake)
    monkeypatch.setattr(main, "local", False)
    monkeypatch.setattr(main, "budget", 1)
    monkeypatch.setattr(main, "providers", lambda: [("test", "test", "test")])
    calls = []
    monkeypatch.setattr(main, "measure", lambda *args: calls.append(args) or [])
    codes = []
    monkeypatch.setattr(main, "send", lambda email, code, host: codes.append(code))
    client = TestClient(main.root)

    def post(path, **kw):
        return client.post("/llms-audit/" + path, json=kw)

    r = post("audit", url="example.org", unlocked=True).json()
    assert "pages" not in r and len(r["issues"]) <= 3
    assert r["id"] == post("audit", url="example.org").json()["id"]
    for _ in range(2):
        assert post("ai", id=r["id"]).status_code == 200
    assert len(calls) == 1
    assert (
        post("ai", id=post("audit", url="example.net").json()["id"]).status_code == 429
    )
    lead = dict(id=r["id"], email="test@example.org", contact=True)
    assert post("unlock", **lead).json() == {"sent": True}
    assert post("unlock", **lead, code="abc").status_code == 403
    assert len(post("unlock", **lead, code=codes[0]).json()["pages"]) == 8
    assert post("unlock", **lead, code=codes[0]).status_code == 403
    key = "lead-" + r["id"] + "-" + main.digest(lead["email"])
    assert main.atomic(lambda c: c.get(key))["contact"] is True


def test_demo(monkeypatch):
    monkeypatch.setattr(Client, "get", fake)
    monkeypatch.setattr(main, "demo", True)
    monkeypatch.setattr(main, "local", False)
    monkeypatch.setattr(main, "send", lambda *args: pytest.fail("unexpected SMTP"))
    client = TestClient(main.root)
    r = client.post("/llms-audit/audit", json={"url": "example.com"}).json()
    assert r["demo"]
    url = "/llms-audit/unlock"
    body = dict(email="tester@example.org", id=r["id"])
    assert (
        client.post(url, json=dict(body, email="test@example.com")).status_code == 422
    )
    code = client.post(url, json=body).json()["testCode"]
    assert client.post(url, json=dict(body, code=code)).json()["pages"]
    assert client.post(url, json=dict(body, code=code)).status_code == 403
    assert (
        main.atomic(
            lambda c: c.get("lead-" + body["id"] + "-" + main.digest(body["email"]))
        )
        is None
    )
