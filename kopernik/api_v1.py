"""Wersjonowane API dla integracji (docs/api-v1.md). Kształt odpowiedzi jest zamrożony w wersji 1.0."""
import hashlib
import hmac
import json
import math
import os
import re
import time
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Security
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field

from . import jobs, net, store
from .config import API_SCHEMA_VERSION, MAX_PAGES, SCORING_VERSION, log

v1 = APIRouter(prefix="/v1", tags=["API v1"])
KEY = re.compile(r"kop_(live|test)_([A-Za-z0-9]{8,32})_([A-Za-z0-9_-]{32,})")
KEY_CACHE_TTL = int(os.getenv("KOPERNIK_API_KEY_CACHE_TTL") or 15)
STATUS = {"done": "completed", "error": "failed"}
SUMMARY = ("url", "scores", "overview", "synthesis", "domain_technical", "topical", "fan_out", "senuto_aio", "brand_perception", "brand_gaps")
_bearer = HTTPBearer(auto_error=False, description="Klucz API Kopernika (kop_live_… lub kop_test_…)")
_keys: dict[str, tuple[float, dict | None]] = {}


def fail(status: int, code: str, message: str, details=None, headers: dict | None = None) -> HTTPException:
    return HTTPException(status, {"code": code, "message": message, "details": details}, headers)


# --- Modele ---

class Pick(BaseModel):
    url: str = Field(min_length=1, max_length=2048)
    page_type: str | None = Field(default=None, max_length=40)


class AuditCreate(BaseModel):
    domain: str = Field(min_length=1, max_length=2048, examples=["example.com"])
    picks: list[Pick] | None = Field(default=None, max_length=MAX_PAGES - 1, description="Brak listy uruchamia automatyczny dobór podstron.")


class BatchCreate(BaseModel):
    domains: list[str] = Field(min_length=1, max_length=100)


class ErrorDetail(BaseModel):
    code: str
    message: str
    request_id: str | None = None
    details: object | None = None


class ErrorResponse(BaseModel):
    error: ErrorDetail


class Versioned(BaseModel):
    schema_version: str = API_SCHEMA_VERSION
    scoring_version: str = SCORING_VERSION
    knowledge_base_version: str = SCORING_VERSION


class AuditAccepted(BaseModel):
    audit_id: str
    status: str
    created_at: str
    url: str
    schema_version: str = API_SCHEMA_VERSION


class AuditStatus(Versioned):
    audit_id: str
    status: str
    created_at: str
    completed_at: str | None = None
    progress: int | None = None
    message: str | None = None
    url: str
    error: ErrorDetail | None = None


class Section(Versioned):
    audit_id: str
    data: dict


class PageOf(BaseModel):
    audit_id: str
    schema_version: str = API_SCHEMA_VERSION
    page: int
    page_size: int
    total: int
    pages: int
    items: list[dict]


class BatchItem(BaseModel):
    audit_id: str
    url: str
    status: str


class Batch(BaseModel):
    batch_id: str
    status: str
    total: int
    queued: int
    running: int
    completed: int
    failed: int
    audits: list[BatchItem]
    schema_version: str = API_SCHEMA_VERSION


class Usage(BaseModel):
    organization_id: str
    total_audits: int
    completed: int
    failed: int
    total_pages: int
    average_duration_seconds: float


class Principal(BaseModel):
    organization_id: str
    key_id: str
    environment: str
    scopes: list[str]


ERRORS: dict = {code: {"model": ErrorResponse} for code in (400, 401, 403, 404, 409, 422)}


# --- Klucze ---

def load_key(key_id: str) -> dict | None:
    raw = os.getenv("KOPERNIK_API_KEY_RECORDS", "")
    if raw:
        try:
            records = json.loads(raw)
            for record in records.values() if isinstance(records, dict) else records:
                if record.get("key_id") == key_id:
                    return record
        except (ValueError, AttributeError, TypeError):
            log.error("KOPERNIK_API_KEY_RECORDS nie jest poprawnym JSON-em.")
    return store.get("api_keys", key_id)


def _cached_key(key_id: str) -> dict | None:
    until, record = _keys.get(key_id, (0.0, None))
    if until < time.time():
        if len(_keys) > 1000:
            _keys.clear()
        record = load_key(key_id)
        _keys[key_id] = (time.time() + KEY_CACHE_TTL, record)
    return record


def _expired(record: dict) -> bool:
    if not record.get("expires_at"):
        return False
    try:
        until = datetime.fromisoformat(str(record["expires_at"]).replace("Z", "+00:00"))
        return (until if until.tzinfo else until.replace(tzinfo=timezone.utc)) <= datetime.now(timezone.utc)
    except ValueError:
        return True


def principal(credentials: HTTPAuthorizationCredentials | None = Security(_bearer)) -> Principal:
    ask = {"WWW-Authenticate": "Bearer"}
    if credentials is None:
        raise fail(401, "missing_api_key", "Authorization bearer token is required", headers=ask)
    match = KEY.fullmatch(credentials.credentials)
    record = _cached_key(match.group(2)) if match else None
    digest = hashlib.sha256(credentials.credentials.encode()).hexdigest()
    if (not record or not hmac.compare_digest(str(record.get("key_hash") or ""), digest) or record.get("revoked")
            or _expired(record) or (record.get("environment") or match.group(1)) != match.group(1) or not record.get("organization_id")):
        raise fail(401, "invalid_api_key", "Invalid API key", headers=ask)
    scopes = record.get("scopes") or []
    scopes = [s.strip() for s in scopes.split(",") if s.strip()] if isinstance(scopes, str) else list(scopes)
    return Principal(organization_id=str(record["organization_id"]), key_id=match.group(2), environment=match.group(1), scopes=scopes)


def scope(name: str):
    def check(who: Principal = Depends(principal)) -> Principal:
        if name not in who.scopes and "*" not in who.scopes:
            raise fail(403, "insufficient_scope", f"Required scope: {name}")
        return who
    return check


READ, CREATE = Depends(scope("audits:read")), Depends(scope("audits:create"))


# --- Pomocnicze ---

def _iso(value: float) -> str | None:
    return datetime.fromtimestamp(value, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if value else None


def _job(audit_id: str, who: Principal) -> jobs.Job:
    job = jobs.get(audit_id)
    if not job or job.organization_id != who.organization_id:
        raise fail(404, "audit_not_found", "Audit not found")
    return job


def _result(audit_id: str, who: Principal) -> dict:
    job = _job(audit_id, who)
    if job.status != "done":
        raise fail(409, "audit_not_completed", "Audit result is not available yet", {"status": STATUS.get(job.status, job.status)})
    result = job.result
    if not result:
        raise fail(409, "audit_result_unavailable", "Audit completed without a result")
    return result


def _url(domain: str) -> str:
    url = net.normalize(domain)
    if not url:
        raise fail(400, "invalid_domain", f"Invalid domain or URL: {domain[:200]}")
    return url


def _target(domain: str) -> str:
    url = _url(domain)
    try:
        net.assert_public(url)
    except net.TargetError as exc:
        raise fail(400, "invalid_target", str(exc)) from exc
    return url


def _idempotent(prefix: str, who: Principal, key: str | None) -> str:
    if key is not None and not 8 <= len(key) <= 128:
        raise fail(400, "invalid_idempotency_key", "Idempotency-Key must contain 8–128 characters")
    return uuid.uuid5(uuid.NAMESPACE_URL, f"{prefix}:{who.organization_id}:{key or uuid.uuid4().hex}").hex


def _start(url: str, picks: list[dict] | None, who: Principal, audit_id: str) -> jobs.Job:
    existing = jobs.get(audit_id)
    if existing and existing.url != url:
        raise fail(409, "idempotency_conflict", "Idempotency-Key was already used with another domain")
    return existing or jobs.start(url, picks, who.organization_id, audit_id)


# --- Trasy (zwykłe def: FastAPI uruchamia je w puli wątków) ---

@v1.post("/audits", response_model=AuditAccepted, status_code=202, summary="Start an audit", responses=ERRORS)
def create_audit(payload: AuditCreate, who: Principal = CREATE, key: str | None = Header(default=None, alias="Idempotency-Key")):
    audit_id = _idempotent("kopernik", who, key)
    picks = [p.model_dump(exclude_none=True) for p in payload.picks or []] or None
    job = _start(_target(payload.domain), picks, who, audit_id)
    return AuditAccepted(audit_id=job.id, status=STATUS.get(job.status, job.status), created_at=_iso(job.created_at), url=job.url)


def _batch(batch_id: str, doc: dict | None, who: Principal) -> Batch:
    if not doc or doc.get("organization_id") != who.organization_id:
        raise fail(404, "batch_not_found", "Batch not found")
    items, counts = [], {"queued": 0, "running": 0, "completed": 0, "failed": 0}
    for audit_id in json.loads(doc["audit_ids_json"]):
        job = jobs.get(audit_id)
        status = STATUS.get(job.status, job.status) if job else "failed"
        counts[status] += 1
        items.append(BatchItem(audit_id=audit_id, url=job.url if job else "", status=status))
    ended = counts["completed"] + counts["failed"] == len(items)
    status = ("completed_with_errors" if counts["failed"] else "completed") if ended else "running" if counts["running"] else "queued"
    return Batch(batch_id=batch_id, status=status, total=len(items), audits=items, **counts)


@v1.post("/batches", response_model=Batch, status_code=202, summary="Start a batch of up to 100 audits", responses=ERRORS)
def create_batch(payload: BatchCreate, who: Principal = CREATE, key: str | None = Header(default=None, alias="Idempotency-Key")):
    batch_id = _idempotent("kopernik-batch", who, key)
    existing = store.get("audit_batches", batch_id)
    if existing:
        return _batch(batch_id, existing, who)
    domains = list(dict.fromkeys(d.strip() for d in payload.domains if d.strip()))
    if not domains:
        raise fail(400, "empty_batch", "No domains supplied")
    # Zły zapis odrzuca paczkę, zanim cokolwiek ruszy. Martwa domena kończy błędem tylko swój audyt.
    urls = list(dict.fromkeys(_url(d) for d in domains))
    ids = [_start(u, None, who, uuid.uuid5(uuid.NAMESPACE_URL, f"{batch_id}:{i}:{u}").hex).id for i, u in enumerate(urls)]
    doc = {"organization_id": who.organization_id, "audit_ids_json": json.dumps(ids), "created_at": time.time()}
    store.put("audit_batches", batch_id, doc)
    return _batch(batch_id, doc, who)


@v1.get("/batches/{batch_id}", response_model=Batch, summary="Get batch status", responses=ERRORS)
def get_batch(batch_id: str, who: Principal = READ):
    return _batch(batch_id, store.get("audit_batches", batch_id), who)


@v1.get("/audits/{audit_id}", response_model=AuditStatus, summary="Get audit status", responses=ERRORS)
def get_audit(audit_id: str, who: Principal = READ):
    job = _job(audit_id, who)
    return AuditStatus(
        audit_id=job.id, status=STATUS.get(job.status, job.status), created_at=_iso(job.created_at), completed_at=_iso(job.finished_at),
        progress=job.pct, message=job.message, url=job.url,
        error=ErrorDetail(code="audit_failed", message=job.error) if job.status == "error" else None)


@v1.get("/audits/{audit_id}/summary", response_model=Section, summary="Get audit summary", responses=ERRORS)
def get_summary(audit_id: str, who: Principal = READ):
    result = _result(audit_id, who)
    return Section(audit_id=audit_id, data={k: result.get(k) for k in SUMMARY})


def _page_of(audit_id: str, items: list[dict], page: int, size: int) -> PageOf:
    return PageOf(audit_id=audit_id, page=page, page_size=size, total=len(items), pages=math.ceil(len(items) / size),
                  items=items[(page - 1) * size:page * size])


@v1.get("/audits/{audit_id}/findings", response_model=PageOf, summary="List audit findings", responses=ERRORS)
def get_findings(audit_id: str, page: int = Query(1, ge=1), page_size: int = Query(50, ge=1, le=100), who: Principal = READ):
    return _page_of(audit_id, _result(audit_id, who)["factor_index"], page, page_size)


@v1.get("/audits/{audit_id}/pages", response_model=PageOf, summary="List audited pages", responses=ERRORS)
def get_pages(audit_id: str, page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100), who: Principal = READ):
    return _page_of(audit_id, _result(audit_id, who)["page_audits"], page, page_size)


@v1.get("/capabilities", summary="Get API capabilities", responses=ERRORS)
def capabilities(_: Principal = Depends(principal)):
    return {**Versioned().model_dump(), "max_audit_pages": MAX_PAGES, "features": {
        "automatic_page_selection": True, "custom_page_selection": True, "summary": True, "paginated_findings": True,
        "paginated_pages": True, "batch_audits": True, "batch_max_domains": 100, "idempotency": True, "usage_reporting": True}}


@v1.get("/me", response_model=Principal, summary="Get current API identity", responses=ERRORS)
def me(who: Principal = Depends(principal)):
    return who


@v1.get("/usage", response_model=Usage, summary="Get organization audit usage", responses=ERRORS)
def usage(who: Principal = Depends(scope("usage:read"))):
    rows = store.find(jobs.JOBS, "organization_id", who.organization_id, limit=5000,
                      select=["status", "pages", "created_at", "finished_at"])
    times = [float(r["finished_at"]) - float(r["created_at"]) for r in rows if r.get("status") == "done" and r.get("finished_at")]
    return Usage(organization_id=who.organization_id, total_audits=len(rows), completed=sum(r.get("status") == "done" for r in rows),
                 failed=sum(r.get("status") == "error" for r in rows), total_pages=sum(int(r.get("pages") or 0) for r in rows),
                 average_duration_seconds=round(sum(times) / len(times), 1) if times else 0)
