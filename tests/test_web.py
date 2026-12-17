"""Bramka, limity, zadania i API v1."""
import hashlib
import json
import time

import pytest
from fastapi.testclient import TestClient

from kopernik import access, api_v1, jobs, leads, store, web

client = TestClient(web.app)


def wait(job_id: str, **params) -> dict:
    for _ in range(200):
        data = client.get("/audit/result", params={"job_id": job_id, **params}).json()
        if data["status"] in ("done", "error"):
            return data
        time.sleep(0.02)
    raise AssertionError("Audyt się nie skończył")


def audit(url: str = "firma.pl", **params) -> dict:
    started = client.get("/audit/start", params={"url": url})
    assert started.status_code == 200, started.text
    return wait(started.json()["job_id"], **params)["result"]


# --- Bramka ---

def test_teaser_does_not_leak_the_report():
    teaser = audit()
    full = store.load_report("firma.pl")
    assert teaser["access"] == "teaser" and teaser["scores"]["overall"] == full["scores"]["overall"]
    raw = json.dumps(teaser, ensure_ascii=False)
    assert "Tajna luka" not in raw and "Pytanie 0" not in raw and "unlock" not in teaser
    shown = {i["id"] for i in teaser["factor_index"]}
    hidden = [i for i in full["factor_index"] if i["id"] not in shown]
    assert 3 <= len(shown) <= 9 and hidden
    assert not any(i["label_fail"] in raw for i in hidden)
    assert sum(g["issues"] for g in teaser["locked"]["groups"].values()) > 0


@pytest.mark.parametrize("params", [{"unlocked": "1"}, {"pro": ""}, {"pro": "1"}, {"t": "x"}, {"t": access.sign("inna.pl")}])
def test_gate_rejects_old_and_foreign_links(params):
    audit()
    assert client.get("/report", params={"domain": "firma.pl", **params}).json()["result"]["access"] == "teaser"


def test_signed_link_and_pro_token_open_the_report(monkeypatch):
    audit()
    query = access.unlock_link("firma.pl").split("?")[1].replace("d=", "domain=")
    assert client.get(f"/report?{query}").json()["result"]["access"] == "full"
    monkeypatch.setattr(access, "PRO_TOKEN", "sekret")
    assert client.get("/report?domain=firma.pl", headers={"X-Pro-Token": "sekret"}).json()["result"]["access"] == "full"
    part = client.get("/report?domain=firma.pl&token=sekret&fields=scores,synthesis").json()["result"]
    assert set(part) == {"scores", "synthesis"} and "Tajna luka" in str(part)


def test_fields_cannot_bypass_the_gate():
    audit()
    assert client.get("/report?domain=firma.pl&fields=synthesis,fan_out").json()["result"]["synthesis"] is None


# --- Zadania i limity ---

def test_second_audit_is_free():
    audit()
    again = client.get("/audit/start?url=https://www.firma.pl/").json()
    assert again["status"] == "done"


def test_any_instance_can_answer():
    """Dawna awaria: druga instancja nie znała zadania i odpowiadała 404."""
    job_id = client.get("/audit/start?url=firma.pl").json()["job_id"]
    wait(job_id)
    jobs._local.clear()
    assert client.get("/audit/result", params={"job_id": job_id}).json()["status"] == "done"


def test_dead_job_reports_an_error_and_frees_the_queue():
    """Dawna awaria: przerwany audyt na zawsze zajmował miejsce w kolejce."""
    store.put(jobs.JOBS, "x" * 32, {"url": "https://a.pl", "status": "running", "report_key": "", "created_at": 1.0, "updated_at": time.time() - 999})
    data = client.get("/audit/result", params={"job_id": "x" * 32}).json()
    assert data["status"] == "error" and "przerwany" in data["error"]


def test_daily_limits(monkeypatch):
    monkeypatch.setattr(jobs, "start", lambda url, picks=None: jobs.Job("j", url))
    codes = [client.get(f"/audit/start?url=firma{i}.pl").status_code for i in range(web.AUDITS_PER_IP_DAY + 1)]
    assert codes == [200] * web.AUDITS_PER_IP_DAY + [429]
    monkeypatch.setattr(web, "AUDITS_PER_DAY", 5)
    assert client.get("/audit/start?url=inna.pl", headers={"X-Forwarded-For": "9.9.9.9"}).status_code == 429


def test_errors_are_readable():
    assert client.get("/audit/start?url=abc").status_code == 400
    assert client.get("/audit/result?job_id=nic").status_code == 404
    assert client.get("/audit/candidates?url=firma.pl").status_code == 403


def test_partial_report_does_not_replace_a_good_one():
    good = {"domain": "a.pl", "scores": {"overall": 50}, "partial": False}
    store.save_report("a.pl", good)
    store.save_report("a.pl", {**good, "scores": {"overall": 1}, "partial": True})
    assert store.load_report("a.pl", fresh=True)["scores"]["overall"] == 50
    assert store.load_report("a.pl", partial=True)["scores"]["overall"] == 1


# --- Leady ---

@pytest.fixture
def mailbox(monkeypatch):
    sent = []
    monkeypatch.setattr(leads, "send", lambda to, subject, body, html="": sent.append((to, body, html)))
    monkeypatch.setattr(leads, "LEADS_EMAIL", "zespol@example.com")
    return sent


def test_lead_gets_a_working_link(mailbox):
    audit()
    assert client.post("/lead", json={"email": "jan@example.com", "url": "https://firma.pl", "score": 1}).json()["status"] == "sent"
    team, user = mailbox
    assert team[0] == "zespol@example.com" and "Wynik: 1\n" not in team[1]
    assert access.sign("firma.pl") in user[1] and access.sign("firma.pl") in user[2] and "border-left" not in user[2]
    assert client.post("/lead", json={"email": "jan@example.com", "url": "firma.pl"}).json()["status"] == "sent"
    audit("firma.pl")
    store.save_report("inna.pl", {**store.load_report("firma.pl"), "domain": "inna.pl"})
    assert client.post("/lead", json={"email": "jan@example.com", "url": "inna.pl"}).json()["status"] == "already_seen"


def test_failed_mail_does_not_burn_the_address(monkeypatch):
    audit()

    def broken(*_a, **_k):
        raise leads.MailError("x")
    monkeypatch.setattr(leads, "send", broken)
    assert client.post("/lead", json={"email": "jan@example.com", "url": "firma.pl"}).status_code == 502
    assert store.get("lead_emails", "jan_example_com") is None


@pytest.mark.parametrize("email", ["x", "a@b", "a@b.pl\nBcc: c@d.pl", "<a@b.pl>"])
def test_bad_emails(email):
    assert client.post("/lead", json={"email": email, "url": "firma.pl"}).status_code == 400


def test_admin_endpoints_are_closed_by_default():
    for path in ("/leads", "/reports", "/lead/test"):
        assert client.get(path).status_code == 403


# --- API v1 ---

KEYS = {name: "_".join(("kop", "test", name, "abcdefghijklmnopqrstuvwxyz123456")) for name in ("testkey01", "otherkey1")}


@pytest.fixture
def auth(monkeypatch):
    records = {k: {"key_hash": hashlib.sha256(v.encode()).hexdigest(), "organization_id": f"org-{k}", "environment": "test",
                   "scopes": ["audits:create", "audits:read", "usage:read"], "revoked": False} for k, v in KEYS.items()}
    api_v1._keys.clear()
    monkeypatch.setattr(api_v1, "load_key", records.get)
    return {**{k: {"Authorization": f"Bearer {v}"} for k, v in KEYS.items()}, "records": records}


def api_audit(headers: dict) -> str:
    created = client.post("/v1/audits", json={"domain": "firma.pl"}, headers=headers)
    assert created.status_code == 202 and created.json()["schema_version"] == "1.0"
    audit_id = created.json()["audit_id"]
    for _ in range(200):
        if client.get(f"/v1/audits/{audit_id}", headers=headers).json()["status"] == "completed":
            return audit_id
        time.sleep(0.02)
    raise AssertionError


def test_v1_sections_and_pagination(auth):
    audit_id, me = api_audit(auth["testkey01"]), auth["testkey01"]
    data = client.get(f"/v1/audits/{audit_id}/summary", headers=me).json()["data"]
    assert data["scores"]["overall"] and "factor_index" not in data
    page = client.get(f"/v1/audits/{audit_id}/findings?page=2&page_size=10", headers=me).json()
    assert page["total"] > 20 and len(page["items"]) == 10
    assert client.get(f"/v1/audits/{audit_id}/pages?page_size=1", headers=me).json()["pages"] == 7
    assert client.get("/v1/usage", headers=me).json()["completed"] == 1


def test_v1_isolation(auth):
    audit_id = api_audit(auth["testkey01"])
    hidden = client.get(f"/v1/audits/{audit_id}", headers=auth["otherkey1"])
    assert hidden.status_code == 404 and hidden.json()["error"]["code"] == "audit_not_found"
    assert client.get("/audit/result", params={"job_id": audit_id}).status_code == 404
    key = jobs.report_key("firma.pl", "org-testkey01")
    assert store.load_report(key) and not client.get("/report", params={"domain": key}).json()["found"]
    assert not client.get("/report?domain=firma.pl").json()["found"]


def test_v1_auth(auth):
    missing = client.get("/v1/me")
    assert missing.status_code == 401 and missing.json()["error"]["code"] == "missing_api_key" and missing.headers["www-authenticate"] == "Bearer"
    auth["records"]["testkey01"]["scopes"] = ["audits:read"]
    denied = client.post("/v1/audits", json={"domain": "firma.pl"}, headers=auth["testkey01"])
    assert denied.status_code == 403 and denied.json()["error"]["code"] == "insufficient_scope"
    auth["records"]["otherkey1"]["revoked"] = True
    assert client.get("/v1/me", headers=auth["otherkey1"]).json()["error"]["code"] == "invalid_api_key"


def test_v1_idempotency_and_validation(auth):
    me = {**auth["testkey01"], "Idempotency-Key": "audit-test-001"}
    first, second = (client.post("/v1/audits", json={"domain": "firma.pl"}, headers=me).json()["audit_id"] for _ in range(2))
    assert first == second
    assert client.post("/v1/audits", json={"domain": "inna.pl"}, headers=me).json()["error"]["code"] == "idempotency_conflict"
    assert client.post("/v1/audits", json={}, headers=me).json()["error"]["code"] == "validation_error"


def test_v1_batch_survives_a_dead_domain(auth):
    me = auth["testkey01"]
    batch = client.post("/v1/batches", json={"domains": ["firma.pl", "martwa.pl", "firma.pl"]}, headers=me)
    assert batch.status_code == 202 and batch.json()["total"] == 2
    for _ in range(200):
        data = client.get(f"/v1/batches/{batch.json()['batch_id']}", headers=me).json()
        if data["status"] == "completed_with_errors":
            break
        time.sleep(0.02)
    assert (data["completed"], data["failed"]) == (1, 1)


def test_openapi():
    schema = client.get("/openapi.json").json()
    assert schema["info"]["version"] == "1.0"
    assert {"/v1/audits", "/v1/audits/{audit_id}/findings", "/v1/batches", "/v1/usage"} <= set(schema["paths"])
