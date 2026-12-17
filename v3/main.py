import os, time, json, secrets, re, hashlib, threading, ssl, smtplib
from store import atomic, project, dsn
from pathlib import Path
from email.message import EmailMessage
from fastapi import FastAPI, Request, HTTPException
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, EmailStr, Field
from crawl import domain, crawl, Problem
from scoring import inspect, summarize, WEIGHTS
from models import measure, providers, question

local = os.getenv("LOCAL_PREVIEW") == "1"
demo = (
    os.getenv("K_SERVICE") == "kopernik-v3-preview" and os.getenv("DEMO_CODES") == "1"
)
budget = int(os.getenv("AI_DAILY_LIMIT", "20"))
if os.getenv("K_SERVICE") and (local or not (dsn or project)):
    raise RuntimeError(
        "Cloud Run wymaga KOPERNIK_FIRESTORE lub DATABASE_URL i wyłączonego LOCAL_PREVIEW"
    )
slots = threading.BoundedSemaphore(4)


root = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
base = "/llms-audit"
static = Path(__file__).parent / "static"
root.mount(base + "/static", StaticFiles(directory=static))


@root.middleware("http")
async def guard(request, call_next):
    if request.method == "POST" and (
        not request.headers.get("content-type", "").startswith("application/json")
        or not request.headers.get("content-length", "").isdigit()
        or int(request.headers["content-length"]) > 4096
    ):
        from fastapi.responses import JSONResponse

        return JSONResponse({"detail": "Nieprawidłowe żądanie"}, 400)
    response = await call_next(request)
    response.headers["X-Robots-Tag"] = "noindex, nofollow"
    response.headers["Cache-Control"] = "no-store"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
    )
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


@root.get("/")
def home():
    return RedirectResponse(base + "/")


@root.get(base + "/")
def index():
    return FileResponse(static / "index.html")


class Input(BaseModel):
    url: str = Field(max_length=400)


class Target(BaseModel):
    id: str = Field(pattern="^[a-f0-9]{32}$")


class Lead(Target):
    email: EmailStr
    contact: bool = False
    code: str = Field(default="", max_length=6)


def limit(c, key, n, period):
    key = "limit-" + key
    state = c.get(key) or dict(n=0, end=c.now + period)
    if state["n"] >= n:
        raise HTTPException(429, "Limit wykorzystany. Spróbuj ponownie później.")
    state["n"] += 1
    c.set(key, state, state["end"] - c.now)


def ip(req):
    return digest(req.client.host)


def get(c, id):
    value = c.get("report-" + id)
    if not value:
        raise HTTPException(404, "Raport wygasł. Uruchom nowy audyt.")
    return json.loads(value), c.get("ai-" + id)


def preview(r):
    return dict(
        id=r["id"],
        host=r["host"],
        brand=r["brand"],
        created=r["created"],
        score=r["score"],
        groups=r["groups"],
        count=len(r["pages"]),
        kinds=list(dict.fromkeys(p["kind"] for p in r["pages"])),
        issues=[
            dict(name=i["name"], fix=i["fix"], url=i["urls"][0], count=len(i["urls"]))
            for i in r["issues"][:3]
        ],
        partial=any("https://" in x for x in r["notes"]),
        local=local,
        demo=demo,
    )


@root.post(base + "/audit")
def run(body: Input, request: Request):
    try:
        host = domain(body.url).removeprefix("www.")

        def lookup(c):
            limit(c, "audit" + ip(request), 30, 3600)
            id = c.get("domain-" + host)
            if id:
                return preview(get(c, id)[0])
            limit(c, "start-" + host, 3, 300)

        cached = atomic(lookup)
        if cached:
            return cached
        now = int(time.time())
        if not slots.acquire(False):
            raise HTTPException(503, "Wszystkie miejsca są zajęte. Spróbuj za chwilę.")
        try:
            result = summarize(crawl(body.url, inspect))
        finally:
            slots.release()
        brand = result["pages"][0]["brand"].strip()
        if not re.fullmatch(r"[\w &+\-]{2,55}", brand) or host in brand.lower():
            brand = host.split(".")[0]
        r = dict(
            **result,
            host=host,
            brand=brand,
            created=now,
            id=secrets.token_hex(16),
            weights=WEIGHTS,
        )

        def save(c):
            id = c.get("domain-" + host)
            if id:
                return preview(get(c, id)[0])
            c.set("domain-" + host, r["id"], 86400)
            c.set("report-" + r["id"], json.dumps(r, ensure_ascii=False), 86400)
            return preview(r)

        return atomic(save)
    except Problem as e:
        raise HTTPException(422, str(e))


@root.post(base + "/ai")
def ai(body: Target, request: Request):
    def reserve(c):
        r, cached = get(c, body.id)
        if cached:
            return None, cached
        if not budget or not any(p[2] for p in providers()):
            return None, {"answers": []}
        limit(c, "ai" + ip(request), 6, 3600)
        limit(c, "ai-global", budget, 86400)
        c.set("ai-" + body.id, {"start": c.now}, 50)
        return r, None

    r, cached = atomic(reserve)
    if cached is not None:
        return cached
    data = dict(
        answers=measure(r["brand"], r["host"]),
        prompt=question(r["brand"]),
        created=int(time.time()),
    )
    atomic(lambda c: c.set("ai-" + body.id, data, 86400))
    return data


def send(email, code, host):
    msg = EmailMessage()
    msg["From"] = os.environ["SMTP_USER"]
    msg["To"] = email
    msg["Subject"] = f"Kod do audytu {host} | Strategiczni"
    msg.set_content(
        f"Kod do pełnego raportu dla {host} to {code}. Jest ważny przez 10 minut. Jeśli nie zamawiasz raportu, zignoruj tę wiadomość."
    )
    with smtplib.SMTP(
        os.getenv("SMTP_HOST", "smtp.gmail.com"),
        int(os.getenv("SMTP_PORT", "587")),
        timeout=10,
    ) as smtp:
        smtp.starttls(context=ssl.create_default_context())
        smtp.login(os.environ["SMTP_USER"], os.environ["SMTP_PASS"])
        smtp.send_message(msg)


def digest(code):
    return hashlib.sha256(code.encode()).hexdigest()


@root.post(base + "/unlock")
def unlock(body: Lead, request: Request):
    if demo and not body.email.endswith("@example.org"):
        raise HTTPException(422, "W podglądzie używamy wyłącznie adresów testowych.")
    key = body.id + "-" + digest(body.email)
    code = f"{secrets.randbelow(1000000):06d}"

    def check(c):
        r, ai = get(c, body.id)
        limit(c, "lead" + ip(request), 15, 3600)
        contact = body.contact
        if not local:
            if not body.code:
                limit(c, "mail" + digest(body.email), 3, 3600)
                limit(c, "outgoing", 100, 3600)
                c.set(
                    "code-" + key,
                    dict(
                        digest=digest(code), tries=0, contact=contact, end=c.now + 600
                    ),
                    600,
                )
                return r["host"]
            row = c.get("code-" + key)
            if not row or row["tries"] >= 5:
                return None
            if not secrets.compare_digest(row["digest"], digest(body.code)):
                row["tries"] += 1
                c.set("code-" + key, row, row["end"] - c.now)
                return None
            contact = row["contact"]
        if not demo:
            c.set(
                "lead-" + key,
                dict(
                    report=body.id,
                    host=r["host"],
                    email=body.email,
                    created=c.now,
                    contact=contact,
                ),
                90 * 86400,
            )
        c.delete("code-" + key)
        return dict(**r, ai=ai)

    result = atomic(check)
    if isinstance(result, dict):
        return result
    if not result:
        raise HTTPException(403, "Kod nieprawidłowy lub wygasł. Poproś o nowy kod.")
    if demo:
        return dict(sent=True, testCode=code)
    try:
        send(body.email, code, result)
    except (OSError, KeyError, ValueError):
        raise HTTPException(503, "Wysyłka kodu jest niedostępna. Spróbuj później.")
    return dict(sent=True)
