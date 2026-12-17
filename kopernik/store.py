"""Trwały zapis: Firestore przez REST, a bez FIRESTORE_PROJECT pamięć procesu.

Zapisy są synchroniczne. Cloud Run zamraża procesor po wysłaniu odpowiedzi, więc zapis
zostawiony w tle potrafi się nigdy nie wykonać.
"""
import base64
import gzip
import json
import threading
import time
from urllib.parse import quote

import requests

from .config import FIRESTORE_PROJECT, REPORT_TTL_DAYS, SCORING_VERSION, log

_memory: dict[tuple[str, str], dict] = {}
_lock = threading.Lock()
_token = {"value": "", "until": 0.0}
_http = requests.Session()
MEMORY_MAX = 1000


def _auth() -> dict:
    if _token["until"] < time.time():
        res = _http.get("http://metadata.google.internal/computeMetadata/v1/instance/service-accounts/default/token",
                        headers={"Metadata-Flavor": "Google"}, timeout=5)
        res.raise_for_status()
        data = res.json()
        _token.update(value=data["access_token"], until=time.time() + data.get("expires_in", 600) - 120)
    return {"Authorization": f"Bearer {_token['value']}"}


def _root() -> str:
    return f"projects/{FIRESTORE_PROJECT}/databases/(default)/documents"


def _call(method: str, path: str, **kwargs) -> requests.Response:
    for attempt in (0, 1):
        try:
            res = _http.request(method, f"https://firestore.googleapis.com/v1/{_root()}{path}", headers=_auth(), timeout=12, **kwargs)
        except requests.RequestException:
            if attempt:
                raise
            continue
        if res.status_code < 500 or attempt:
            break
        time.sleep(0.5)
    return res


def _encode(value) -> dict:
    if isinstance(value, bool):
        return {"booleanValue": value}
    if isinstance(value, int):
        return {"integerValue": str(value)}
    if isinstance(value, float):
        return {"doubleValue": value}
    if isinstance(value, list):
        return {"arrayValue": {"values": [_encode(v) for v in value]}}
    return {"nullValue": None} if value is None else {"stringValue": str(value)}


def _decode(field: dict):
    kind, value = next(iter(field.items()), ("nullValue", None))
    if kind == "integerValue":
        return int(value)
    if kind == "arrayValue":
        return [_decode(v) for v in value.get("values", [])]
    return None if kind == "nullValue" else value


def _remember(collection: str, key: str, fields: dict) -> None:
    with _lock:
        _memory.pop((collection, key), None)
        _memory[collection, key] = dict(fields)
        while len(_memory) > MEMORY_MAX:
            _memory.pop(next(iter(_memory)))


def put(collection: str, key: str, fields: dict) -> bool:
    _remember(collection, key, fields)
    if not FIRESTORE_PROJECT:
        return True
    try:
        res = _call("PATCH", f"/{collection}/{quote(key, safe='')}", json={"fields": {k: _encode(v) for k, v in fields.items()}})
        res.raise_for_status()
        return True
    except (requests.RequestException, ValueError, KeyError) as exc:
        log.error("Firestore, zapis %s: %s", collection, type(exc).__name__)
        return False


def get(collection: str, key: str) -> dict | None:
    """Firestore ma pierwszeństwo przed pamięcią, bo dokument mogła zmienić inna instancja."""
    if FIRESTORE_PROJECT:
        try:
            res = _call("GET", f"/{collection}/{quote(key, safe='')}")
            if res.status_code == 404:
                return None
            res.raise_for_status()
            return {k: _decode(v) for k, v in res.json().get("fields", {}).items()}
        except (requests.RequestException, ValueError, KeyError) as exc:
            log.error("Firestore, odczyt %s: %s", collection, type(exc).__name__)
    with _lock:
        found = _memory.get((collection, key))
        return dict(found) if found else None


def find(collection: str, field: str = "", value: str = "", limit: int = 500, select: list[str] | None = None) -> list[dict]:
    """Dokumenty kolekcji, opcjonalnie z warunkiem field == value. Klucz dokumentu trafia do `_id`."""
    if FIRESTORE_PROJECT:
        query: dict = {"from": [{"collectionId": collection}], "limit": limit}
        if field:
            query["where"] = {"fieldFilter": {"field": {"fieldPath": field}, "op": "EQUAL", "value": _encode(value)}}
        if select:
            query["select"] = {"fields": [{"fieldPath": f} for f in select]}
        try:
            res = _call("POST", ":runQuery", json={"structuredQuery": query})
            res.raise_for_status()
            return [{"_id": d["name"].rsplit("/", 1)[-1], **{k: _decode(v) for k, v in d.get("fields", {}).items()}}
                    for d in (row.get("document") for row in res.json()) if d]
        except (requests.RequestException, ValueError, KeyError) as exc:
            log.error("Firestore, lista %s: %s", collection, type(exc).__name__)
    with _lock:
        return [{"_id": k, **v} for (c, k), v in _memory.items() if c == collection and (not field or v.get(field) == value)][:limit]


def increment(collection: str, key: str) -> int:
    """Licznik atomowy między instancjami. Zwraca nową wartość."""
    if FIRESTORE_PROJECT:
        name = f"{_root()}/{collection}/{key}"
        try:
            res = _call("POST", ":commit", json={"writes": [{"transform": {"document": name, "fieldTransforms": [
                {"fieldPath": "count", "increment": {"integerValue": "1"}}]}}]})
            res.raise_for_status()
            return int(res.json()["writeResults"][0]["transformResults"][0]["integerValue"])
        except (requests.RequestException, ValueError, KeyError, IndexError) as exc:
            log.error("Firestore, licznik: %s", type(exc).__name__)
    with _lock:
        row = _memory.setdefault((collection, key), {"count": 0})
        row["count"] += 1
        return row["count"]


# --- Raporty: jeden dokument na domenę, spakowany, bo Firestore ogranicza dokument do 1 MiB ---

REPORTS = "reports_v3"


def save_report(key: str, result: dict) -> None:
    """Raport niepełny (awaria modelu) trafia obok, żeby nie nadpisał dobrego."""
    packed = base64.b64encode(gzip.compress(json.dumps(result, ensure_ascii=False).encode(), 6)).decode()
    put(REPORTS, key + ("~partial" if result.get("partial") else ""), {
        "domain": key, "data_gz_b64": packed, "saved_at": time.time(), "overall": result["scores"]["overall"],
        "scoring_version": SCORING_VERSION})


def load_report(key: str, *, fresh: bool = False, partial: bool = False) -> dict | None:
    """fresh: tylko pełny raport policzony obecnym modelem w ciągu REPORT_TTL_DAYS."""
    doc = get(REPORTS, key + ("~partial" if partial else "")) if key else None
    if not doc or fresh and (doc.get("scoring_version") != SCORING_VERSION or time.time() - doc["saved_at"] > REPORT_TTL_DAYS * 86400):
        return None
    try:
        return json.loads(gzip.decompress(base64.b64decode(doc["data_gz_b64"])))
    except (ValueError, OSError, KeyError):
        log.error("Uszkodzony raport: %s", key)
        return None
