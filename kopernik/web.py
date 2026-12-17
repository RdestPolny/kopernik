"""Trasy HTTP. `app` to aplikacja, `root` wystawia ją pod /llms-audit za Firebase Hosting."""
import hmac
import json
import os
from datetime import date

from fastapi import FastAPI, HTTPException, Request
from fastapi.exception_handlers import http_exception_handler, request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from uuid import uuid4

from . import access, jobs, leads, net, sample, store
from .api_v1 import v1
from .config import API_SCHEMA_VERSION, AUDITS_PER_DAY, AUDITS_PER_IP_DAY, LEADS_EMAIL, LEADS_PER_IP_DAY, LEADS_TOKEN

STATIC = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "static")
app = FastAPI(title="Kopernik API", version=API_SCHEMA_VERSION)
app.mount("/static", StaticFiles(directory=STATIC), name="static")
app.include_router(v1)
CONTACT = "Napisz do nas, a uruchomimy audyt ręcznie."


# --- Błędy: /v1 ma własną, stałą kopertę ---

def _envelope(status: int, code: str, message: str, details=None, headers=None) -> JSONResponse:
    return JSONResponse({"error": {"code": code, "message": message, "request_id": uuid4().hex, "details": details}}, status, headers)


@app.exception_handler(HTTPException)
async def on_http_error(request: Request, exc: HTTPException):
    if "/v1/" not in request.url.path:
        return await http_exception_handler(request, exc)
    detail = exc.detail if isinstance(exc.detail, dict) else {"message": str(exc.detail)}
    return _envelope(exc.status_code, detail.get("code", "http_error"), detail["message"], detail.get("details"), exc.headers)


@app.exception_handler(RequestValidationError)
async def on_invalid(request: Request, exc: RequestValidationError):
    if "/v1/" not in request.url.path:
        return await request_validation_exception_handler(request, exc)
    details = [{"loc": list(e["loc"]), "msg": e["msg"], "type": e["type"]} for e in exc.errors()]
    return _envelope(422, "validation_error", "Request validation failed", details)


# --- Pomocnicze ---

def _ip(request: Request) -> str:
    """Nagłówek da się podrobić, dlatego prawdziwym bezpiecznikiem kosztów jest AUDITS_PER_DAY."""
    forwarded = request.headers.get("fastly-client-ip") or request.headers.get("x-forwarded-for", "").split(",")[0].strip()
    return forwarded or (request.client.host if request.client else "?")


def _pro(request: Request, pro: str, token: str) -> bool:
    return access.is_pro(request.headers.get("x-pro-token") or pro or token)


def _admin(token: str) -> None:
    if not LEADS_TOKEN or not hmac.compare_digest(token.encode(), LEADS_TOKEN.encode()):
        raise HTTPException(403, "Brak dostępu. Ustaw LEADS_TOKEN i podaj ?token=…")


def _target(url: str) -> str:
    normalized = net.normalize(url)
    if not normalized:
        raise HTTPException(400, "To nie wygląda na adres strony. Wpisz na przykład twojadomena.pl.")
    try:
        net.assert_public(normalized)
    except net.TargetError as exc:
        raise HTTPException(400, str(exc)) from exc
    return normalized


def _picks(raw: str) -> list[dict] | None:
    if not raw:
        return None
    try:
        rows = json.loads(raw)
        return [{"url": net.normalize(str(r["url"])), "page_type": str(r.get("page_type") or "")}
                for r in rows if net.normalize(str(r["url"]))] or None
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise HTTPException(400, "Parametr picks ma zły format.") from exc


# --- Audyt ---

@app.get("/", include_in_schema=False)
def index():
    return FileResponse(os.path.join(STATIC, "index.html"), headers={"Cache-Control": "no-cache"})


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/pro")
def check_pro(request: Request, pro: str = "", token: str = ""):
    return {"pro": _pro(request, pro, token)}


@app.get("/audit/candidates")
def candidates(request: Request, url: str, pro: str = "", token: str = ""):
    """Lista podstron do ręcznego wyboru, tylko dla zespołu."""
    if not _pro(request, pro, token):
        raise HTTPException(403, "Ręczny wybór podstron wymaga PRO_TOKEN.")
    try:
        site = sample.discover(_target(url))
    except net.TargetError as exc:
        raise HTTPException(422, str(exc)) from exc
    groups = sample.ranked(site.found)

    def rows(*kinds: str) -> list[dict]:
        return [{"url": f.url, "reason": "z menu strony" if f.nav else ""} for k in kinds for f in groups.get(k, [])[:6]]
    return {"homepage": site.home.url, "base_url": site.base, "discovery_source": site.source, "sitemap_count": len(site.found),
            "nav_link_count": sum(f.nav for f in site.found),
            "candidates": {"service": rows("service", "product")[:8], "article": rows("article"), "about": rows("about", "contact"),
                           "other": rows("category")}}


@app.get("/audit/start")
def start(request: Request, url: str, picks: str = "", pro: str = "", token: str = ""):
    target, is_pro = _target(url), _pro(request, pro, token)
    chosen = _picks(picks) if is_pro else None
    running = None if chosen else jobs.running_for(target)
    if running:
        return {"job_id": running.id, "status": running.status}
    fresh = not chosen and store.load_report(net.domain_key(target), fresh=True)
    if not is_pro and not fresh:
        day = date.today().isoformat()
        if not access.within_limit("audit", _ip(request), day, AUDITS_PER_IP_DAY):
            raise HTTPException(429, f"Wykorzystano dzisiejszy limit audytów z tego łącza. Wróć jutro. {CONTACT}")
        if not access.within_limit("audit", "wszyscy", day, AUDITS_PER_DAY):
            raise HTTPException(429, f"Dzisiejsza pula bezpłatnych audytów się skończyła. Wróć jutro. {CONTACT}")
    try:
        job = jobs.start(target, chosen)
    except jobs.Busy as exc:
        raise HTTPException(429, "Mamy teraz dużo zgłoszeń. Spróbuj ponownie za 2–3 minuty.") from exc
    return {"job_id": job.id, "status": job.status}


@app.get("/audit/result")
def result(request: Request, job_id: str, fields: str = "", t: str = "", pro: str = "", token: str = ""):
    job = jobs.get(job_id)
    if not job or job.organization_id:
        raise HTTPException(404, "Nie ma takiego audytu.")
    out = {"job_id": job.id, "status": job.status, "pct": job.pct, "message": job.message, "url": job.url}
    if job.status == "error":
        out["error"] = job.error
    elif job.status == "done":
        report = job.result
        if not report:
            return {**out, "status": "error", "error": "Raport wygasł. Uruchom audyt ponownie."}
        full = _pro(request, pro, token) or access.is_unlocked(report["domain"], t)
        out["result"] = access.pick_fields(access.view(report, full), fields)
    return out


@app.get("/report")
def report(request: Request, domain: str = "", url: str = "", fields: str = "", t: str = "", pro: str = "", token: str = ""):
    key = net.domain_key(domain or url)
    found = store.load_report(key) or store.load_report(key, partial=True)
    if not found:
        return {"found": False, "domain": key}
    full = _pro(request, pro, token) or access.is_unlocked(key, t)
    return {"found": True, "domain": key, "result": access.pick_fields(access.view(found, full), fields)}


@app.get("/reports")
def reports(token: str = ""):
    _admin(token)
    rows = store.find(store.REPORTS, limit=1000, select=["domain", "overall", "saved_at", "scoring_version"])
    rows = [{k: r.get(k) for k in ("domain", "overall", "saved_at", "scoring_version")} for r in rows if not r["_id"].startswith(("org:", "job:"))]
    return {"count": len(rows), "reports": sorted(rows, key=lambda r: -(r["saved_at"] or 0))}


# --- Leady ---

class Lead(BaseModel):
    email: str
    url: str = ""
    score: int | None = None    # pole starszego frontendu; wynik bierzemy z zapisanego raportu


@app.post("/lead")
def lead(payload: Lead, request: Request):
    email, domain = payload.email.strip(), net.domain_key(payload.url)
    if len(email) > 200 or not leads.EMAIL.fullmatch(email):
        raise HTTPException(400, "Podaj poprawny adres e-mail.")
    saved = store.load_report(domain) or store.load_report(domain, partial=True)
    if not saved:
        raise HTTPException(404, "Nie mamy raportu tej domeny. Uruchom audyt i spróbuj ponownie.")
    if not access.within_limit("lead", _ip(request), date.today().isoformat(), LEADS_PER_IP_DAY):
        raise HTTPException(429, "Za dużo zgłoszeń z tego łącza. Spróbuj jutro.")
    try:
        return leads.capture(email, domain, saved["scores"]["overall"])
    except leads.MailError as exc:
        raise HTTPException(502, "Nie udało się wysłać maila z raportem. Spróbuj ponownie za chwilę.") from exc


@app.get("/leads")
def list_leads(token: str = ""):
    _admin(token)
    rows = [{k: v for k, v in r.items() if k != "_id"} for r in store.find("leads", limit=2000)]
    return {"count": len(rows), "leads": sorted(rows, key=lambda r: str(r.get("ts")), reverse=True)}


@app.get("/lead/test")
def lead_test(token: str = "", to: str = ""):
    _admin(token)
    try:
        leads.send(to or LEADS_EMAIL, "[Kopernik] Test wysyłki", "Wysyłka maili działa.")
        return {"ok": True}
    except leads.MailError as exc:
        return {"ok": False, "error": str(exc)}


root = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
root.mount("/llms-audit", app)


@root.get("/", include_in_schema=False)
def to_app():
    return RedirectResponse("/llms-audit/")
