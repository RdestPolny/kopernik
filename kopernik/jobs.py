"""Kolejka audytów. Stan zadania jest w Firestore, więc na pytanie o postęp odpowie każda instancja."""
import json
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass

from . import net, pipeline, store
from .config import AUDIT_MAX_CONCURRENT, AUDIT_MAX_QUEUE, log

JOBS = "audit_jobs"
BEAT, STALE = 45, 240       # sekundy: jak często potwierdzamy pracę i kiedy uznajemy ją za przerwaną
ACTIVE = ("queued", "running")


class Busy(RuntimeError):
    pass


@dataclass
class Job:
    id: str
    url: str
    organization_id: str = ""
    picks: str = ""             # JSON
    status: str = "queued"      # queued, running, done, error
    pct: int = 0
    message: str = "Czekam w kolejce…"
    error: str = ""
    report_key: str = ""
    partial: bool = False
    pages: int = 0
    created_at: float = 0.0
    updated_at: float = 0.0
    finished_at: float = 0.0

    @property
    def result(self) -> dict | None:
        return store.load_report(self.report_key, partial=self.partial)


# Osobne pule, żeby paczka stu domen z API nie zablokowała zwykłych użytkowników.
_pools = {public: ThreadPoolExecutor(AUDIT_MAX_CONCURRENT, "audit" if public else "api") for public in (True, False)}
_local: dict[str, Job] = {}
_lock = threading.Lock()
_beating = False


def _save(job: Job) -> bool:
    job.updated_at = time.time()
    return store.put(JOBS, job.id, {k: v for k, v in asdict(job).items() if k != "id"})


def get(job_id: str) -> Job | None:
    with _lock:
        job = _local.get(job_id)
    if job:
        return job
    doc = store.get(JOBS, job_id)
    if not doc or "report_key" not in doc:      # dokumenty starej wersji mają inny kształt
        return None
    job = Job(id=job_id, **{k: doc[k] for k in Job.__dataclass_fields__ if k != "id" and doc.get(k) is not None})
    if job.status in ACTIVE and time.time() - job.updated_at > STALE:
        job.status, job.error = "error", "Audyt został przerwany po stronie serwera. Uruchom go ponownie."
        job.finished_at = job.updated_at
        _save(job)
    return job


def report_key(url: str, organization_id: str = "") -> str:
    """Dwukropek nie występuje w nazwie domeny, więc publiczne /report nie sięgnie po raport organizacji."""
    domain = net.domain_key(url)
    return f"org:{uuid.uuid5(uuid.NAMESPACE_URL, organization_id).hex[:20]}:{domain}" if organization_id else domain


def running_for(url: str) -> Job | None:
    """Trwający publiczny audyt tej domeny: drugi użytkownik dołącza, zamiast płacić drugi raz."""
    key = report_key(url)
    with _lock:
        return next((j for j in _local.values() if j.status in ACTIVE and not j.organization_id and not j.picks
                     and report_key(j.url) == key), None)


def start(url: str, picks: list[dict] | None = None, organization_id: str = "", job_id: str = "") -> Job:
    """Adres musi być już sprawdzony. Świeży raport domeny kończy zadanie od razu, bez kosztów."""
    job = Job(job_id or uuid.uuid4().hex, url, organization_id, json.dumps(picks, ensure_ascii=False) if picks else "",
              created_at=time.time())
    key = report_key(url, organization_id)
    cached = None if picks else store.load_report(key, fresh=True)
    if cached:
        job.status, job.pct, job.message, job.report_key = "done", 100, "Raport gotowy.", key
        job.pages, job.finished_at = len(cached["page_audits"]), time.time()
        _save(job)
        return job
    with _lock:
        waiting = sum(j.status in ACTIVE and not j.organization_id for j in _local.values())
        if not organization_id and waiting >= AUDIT_MAX_QUEUE:
            raise Busy
        _local[job.id] = job
    _save(job)
    _start_heartbeat()
    _pools[not organization_id].submit(_run, job, picks)
    return job


def _run(job: Job, picks: list[dict] | None) -> None:
    def progress(pct: int, message: str) -> None:
        job.pct, job.message = pct, message
        _save(job)

    job.status = "running"
    try:
        result = pipeline.run(job.url, picks, progress)
        job.partial, job.pages = result["partial"], len(result["page_audits"])
        # Ręcznie wybrane strony dają inny wynik, więc nie zastępują raportu domeny.
        job.report_key = f"job:{job.id}" if picks else report_key(job.url, job.organization_id)
        store.save_report(job.report_key, result)
        job.status, job.pct, job.message = "done", 100, "Audyt zakończony."
    except net.TargetError as exc:
        job.status, job.error = "error", str(exc)
    except Exception:  # noqa: BLE001
        log.exception("Audyt %s nie powiódł się", job.url)
        job.status, job.error = "error", "Coś poszło nie tak po naszej stronie. Spróbuj ponownie za chwilę."
    finally:
        job.finished_at = time.time()
        if _save(job):
            with _lock:
                _local.pop(job.id, None)


def _start_heartbeat() -> None:
    global _beating
    with _lock:
        if _beating:
            return
        _beating = True
    threading.Thread(target=_heartbeat, daemon=True).start()


def _heartbeat() -> None:
    global _beating
    while True:
        time.sleep(BEAT)
        with _lock:
            active = [j for j in _local.values() if j.status in ACTIVE]
            if not active:
                _beating = False
                return
        for job in active:
            _save(job)
            if job.status not in ACTIVE:    # skończyło się w trakcie zapisu: utrwal stan końcowy
                _save(job)
