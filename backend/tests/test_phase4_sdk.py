"""Phase 4 tests: Partner REST API, HMAC-SHA256 webhooks, shareable audit reports, and embeddable JS SDK."""

import json
import os
import sys
import time
import urllib.error
import urllib.request

import pytest

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

from app import create_app
from config import Config
from db.attempts import end_attempt
from db.connection import db_cursor, init_db_pool
from db.events import log_event_and_evaluate
from db.migrate import init_db_schema
from services import auth_service, partner_service
from services import proctoring_service as ps
from services.rate_limiter import limiter
from services.state_store import InMemoryStateStore

TEST_JWT_SECRET = "phase4-test-jwt-secret-key-at-least-32-chars!"
TEST_JWT_ISSUER = "secureexam-api"


class _FakeWebhookResponse:
    def __init__(self, status=200, body=b'{"ok":true}'):
        self.status = status
        self._body = body

    def getcode(self):
        return self.status

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


@pytest.fixture
def unit_client(monkeypatch):
    limiter.reset()
    mem_store = InMemoryStateStore(ttl_seconds=300, max_entries=100)
    rev_store = InMemoryStateStore(ttl_seconds=300, max_entries=100)
    old_rev = auth_service._revocation_store
    auth_service.set_revocation_store(rev_store)
    monkeypatch.setattr(ps, "state_store", mem_store)
    monkeypatch.setattr(Config, "DATABASE_URL", None)

    class _UnitCfg(Config):
        TESTING = True
        DATABASE_URL = None
        JWT_SECRET_KEY = TEST_JWT_SECRET
        JWT_ISSUER = TEST_JWT_ISSUER
        SEED_DEMO_USERS = False

    app = create_app(_UnitCfg)
    client = app.test_client()

    def _headers(user_id="1", email="admin@example.com", role="admin"):
        tok = auth_service.create_access_token(
            user_id,
            email,
            role,
            secret_key=TEST_JWT_SECRET,
            expires_minutes=30,
            issuer=TEST_JWT_ISSUER,
        )
        return {"Authorization": f"Bearer {tok}"}

    try:
        yield {"app": app, "client": client, "headers": _headers}
    finally:
        auth_service.set_revocation_store(old_rev)
        limiter.reset()


@pytest.fixture
def db_env(monkeypatch):
    if not Config.DATABASE_URL:
        pytest.skip("DATABASE_URL not configured for PostgreSQL integration test")

    limiter.reset()
    mem_store = InMemoryStateStore(ttl_seconds=300, max_entries=100)
    rev_store = InMemoryStateStore(ttl_seconds=300, max_entries=100)
    old_rev = auth_service._revocation_store
    auth_service.set_revocation_store(rev_store)
    monkeypatch.setattr(ps, "state_store", mem_store)
    monkeypatch.setattr(Config, "JWT_SECRET_KEY", TEST_JWT_SECRET)
    monkeypatch.setattr(Config, "JWT_ISSUER", TEST_JWT_ISSUER)

    class _DbCfg(Config):
        TESTING = True
        JWT_SECRET_KEY = TEST_JWT_SECRET
        JWT_ISSUER = TEST_JWT_ISSUER
        SEED_DEMO_USERS = False
        AUTO_INIT_SCHEMA = False

    init_db_pool(database_url=Config.DATABASE_URL)
    init_db_schema()
    app = create_app(_DbCfg)
    client = app.test_client()

    created_partner_ids = []
    created_attempt_ids = []

    def _headers(user_id="99", email="admin@example.com", role="admin"):
        tok = auth_service.create_access_token(
            user_id,
            email,
            role,
            secret_key=TEST_JWT_SECRET,
            expires_minutes=30,
            issuer=TEST_JWT_ISSUER,
        )
        return {"Authorization": f"Bearer {tok}"}

    try:
        yield {
            "app": app,
            "client": client,
            "headers": _headers,
            "partner_ids": created_partner_ids,
            "attempt_ids": created_attempt_ids,
        }
    finally:
        try:
            with db_cursor(commit=True) as cur:
                if created_attempt_ids:
                    cur.execute(
                        "DELETE FROM exam_attempts WHERE id = ANY(%s)",
                        (created_attempt_ids,),
                    )
                if created_partner_ids:
                    cur.execute(
                        "DELETE FROM partner_integrations WHERE id = ANY(%s)",
                        (created_partner_ids,),
                    )
        except Exception:
            pass
        auth_service.set_revocation_store(old_rev)
        limiter.reset()


class TestHmacWebhookEngineUnit:
    def test_sign_and_verify_webhook_signature(self):
        secret = "whsec_test_secret_123456"
        body = b'{"attempt_id":42,"event":"session.terminated"}'
        ts = int(time.time())

        sig = partner_service.sign_webhook_payload(secret, ts, body)
        assert sig.startswith(f"t={ts},v1=")
        assert partner_service.verify_webhook_signature(secret, sig, body, now=ts) is True

        # Tampered body fails
        assert partner_service.verify_webhook_signature(secret, sig, body + b" ", now=ts) is False
        # Wrong secret fails
        assert partner_service.verify_webhook_signature("whsec_wrong", sig, body, now=ts) is False
        # Expired timestamp outside tolerance fails
        assert (
            partner_service.verify_webhook_signature(
                secret, sig, body, tolerance_seconds=300, now=ts + 301
            )
            is False
        )
        # Malformed header fails safely
        assert partner_service.verify_webhook_signature(secret, "garbage", body, now=ts) is False

    def test_shared_report_token_validation_and_tamper_rejection(self):
        token = partner_service.create_shared_report_token(
            attempt_id=77,
            partner_id=5,
            expires_days=7,
            secret_key=TEST_JWT_SECRET,
            issuer=TEST_JWT_ISSUER,
        )
        claims = partner_service.verify_shared_report_token(
            token, secret_key=TEST_JWT_SECRET, issuer=TEST_JWT_ISSUER
        )
        assert claims["purpose"] == "shared_report"
        assert claims["attempt_id"] == 77
        assert claims["partner_id"] == 5

        # Tampered signature rejected
        tampered = token[:-4] + ("AAAA" if not token.endswith("AAAA") else "BBBB")
        with pytest.raises(partner_service.PartnerAuthError):
            partner_service.verify_shared_report_token(
                tampered, secret_key=TEST_JWT_SECRET, issuer=TEST_JWT_ISSUER
            )

        # Expired token rejected
        expired_token = partner_service.create_shared_report_token(
            attempt_id=77,
            partner_id=5,
            expires_days=-1,
            secret_key=TEST_JWT_SECRET,
            issuer=TEST_JWT_ISSUER,
        )
        with pytest.raises(partner_service.PartnerAuthError, match="expired"):
            partner_service.verify_shared_report_token(
                expired_token, secret_key=TEST_JWT_SECRET, issuer=TEST_JWT_ISSUER
            )

        # Regular user JWT cannot be used as shared_report token
        user_jwt = auth_service.create_access_token(
            "1",
            "student@example.com",
            "student",
            secret_key=TEST_JWT_SECRET,
            issuer=TEST_JWT_ISSUER,
        )
        with pytest.raises(partner_service.PartnerAuthError):
            partner_service.verify_shared_report_token(
                user_jwt, secret_key=TEST_JWT_SECRET, issuer=TEST_JWT_ISSUER
            )


class TestSdkDeliveryEndpoint:
    def test_sdk_js_bundle_headers_and_exports(self, unit_client):
        res = unit_client["client"].get("/sdk/secureexam-proctor.js")
        assert res.status_code == 200
        assert "application/javascript" in res.headers.get("Content-Type", "")
        assert res.headers.get("Cache-Control") == "public, max-age=300"

        body = res.get_data(as_text=True)
        assert "SecureExamProctor" in body
        assert "/capture-face" in body
        assert "/analyze-frame" in body
        assert "/log-event" in body
        assert "ui_active" in body


class TestPartnerApiAndWebhooksIntegration:
    def test_partner_crud_secret_hiding_and_revocation(self, db_env):
        client = db_env["client"]
        admin_hdrs = db_env["headers"](role="admin")
        student_hdrs = db_env["headers"](user_id="2", email="stu@example.com", role="student")

        # Non-admin denied
        assert client.get("/admin/partners", headers=student_hdrs).status_code == 403
        assert (
            client.post("/admin/partners", json={"name": "Nope"}, headers=student_hdrs).status_code
            == 403
        )

        # Invalid webhook URL rejected
        bad_res = client.post(
            "/admin/partners",
            json={"name": "Bad Hook", "webhook_url": "ftp://evil.example.com/hook"},
            headers=admin_hdrs,
        )
        assert bad_res.status_code == 400

        # Create partner
        create_res = client.post(
            "/admin/partners",
            json={
                "name": "Phase4 Test LMS",
                "webhook_url": "https://partner.example.test/webhooks/secureexam",
            },
            headers=admin_hdrs,
        )
        assert create_res.status_code == 201
        created = create_res.get_json()
        partner = created["partner"]
        db_env["partner_ids"].append(partner["id"])

        raw_key = created["api_key"]
        raw_secret = created["webhook_secret"]
        assert raw_key.startswith("sk_live_")
        assert raw_secret.startswith("whsec_")
        assert partner["api_key_prefix"] == raw_key[:16]
        assert partner["has_webhook_secret"] is True

        # List partners MUST NOT expose api_key_hash or raw webhook_secret
        list_res = client.get("/admin/partners", headers=admin_hdrs)
        assert list_res.status_code == 200
        partners = list_res.get_json()["partners"]
        found = next((p for p in partners if p["id"] == partner["id"]), None)
        assert found is not None
        assert "api_key_hash" not in found
        assert "webhook_secret" not in found
        assert "api_key" not in found
        assert found["api_key_prefix"] == raw_key[:16]
        assert found["has_webhook_secret"] is True

        # Deactivate partner and verify key is immediately rejected
        del_res = client.delete(f"/admin/partners/{partner['id']}", headers=admin_hdrs)
        assert del_res.status_code == 200
        assert del_res.get_json()["is_active"] is False

        rejected = client.post(
            "/api/v1/partner/sessions",
            json={"external_candidate_id": "cand-after-revoke"},
            headers={"X-Partner-API-Key": raw_key},
        )
        assert rejected.status_code == 401

    def test_partner_session_lifecycle_isolation_and_shared_report(self, db_env):
        client = db_env["client"]
        admin_hdrs = db_env["headers"](role="admin")

        # Missing/bad partner key -> 401
        assert client.post("/api/v1/partner/sessions", json={"external_candidate_id": "c1"}).status_code == 401
        assert (
            client.post(
                "/api/v1/partner/sessions",
                json={"external_candidate_id": "c1"},
                headers={"X-Partner-API-Key": "sk_live_invalid"},
            ).status_code
            == 401
        )

        # Create two independent partners
        p1_data = client.post(
            "/admin/partners",
            json={"name": "Partner Alpha", "webhook_url": "https://alpha.example.test/hook"},
            headers=admin_hdrs,
        ).get_json()
        p2_data = client.post(
            "/admin/partners",
            json={"name": "Partner Beta"},
            headers=admin_hdrs,
        ).get_json()
        db_env["partner_ids"].extend([p1_data["partner"]["id"], p2_data["partner"]["id"]])

        p1_hdrs = {"X-Partner-API-Key": p1_data["api_key"]}
        p2_hdrs = {"X-Partner-API-Key": p2_data["api_key"]}

        # Partner Alpha creates a session
        sess_res = client.post(
            "/api/v1/partner/sessions",
            json={
                "external_candidate_id": "cand-alpha-01",
                "external_session_id": "lms-sess-9001",
                "candidate_email": "alice@alpha.edu",
            },
            headers=p1_hdrs,
        )
        assert sess_res.status_code == 201
        sess = sess_res.get_json()
        attempt_id = sess["attempt_id"]
        db_env["attempt_ids"].append(attempt_id)

        assert sess["exam_id"] == "ai_exam_1"
        assert sess["sdk_url"] == "/sdk/secureexam-proctor.js"
        assert sess["session_token"]
        assert sess["report_token"]
        assert sess["report_path"] == f"/report/{sess['report_token']}"

        # Minted session_token works with student proctoring endpoints (/log-event)
        student_hdrs = {"Authorization": f"Bearer {sess['session_token']}"}
        log_res = client.post(
            "/log-event",
            json={"attempt_id": attempt_id, "event": "TAB_SWITCH"},
            headers=student_hdrs,
        )
        assert log_res.status_code == 200
        assert log_res.get_json()["cheating_score"] >= 3

        # Partner Alpha can read its own session report
        rep_res = client.get(f"/api/v1/partner/sessions/{attempt_id}/report", headers=p1_hdrs)
        assert rep_res.status_code == 200
        rep = rep_res.get_json()
        assert rep["attempt_id"] == attempt_id
        assert rep["external_candidate_id"] == "cand-alpha-01"
        assert rep["external_session_id"] == "lms-sess-9001"
        assert rep["cheating_score"] >= 3
        assert len(rep["events"]) == 1
        assert rep["events"][0]["event_type"] == "TAB_SWITCH"
        assert "password_hash" not in json.dumps(rep)
        assert "api_key_hash" not in json.dumps(rep)
        assert "webhook_secret" not in json.dumps(rep)

        # Cross-partner isolation: Partner Beta gets 403 for Alpha's report & report-link
        assert (
            client.get(f"/api/v1/partner/sessions/{attempt_id}/report", headers=p2_hdrs).status_code
            == 403
        )
        assert (
            client.post(
                f"/api/v1/partner/sessions/{attempt_id}/report-link",
                json={"expires_days": 3},
                headers=p2_hdrs,
            ).status_code
            == 403
        )

        # Partner Alpha can mint a fresh shareable report link
        link_res = client.post(
            f"/api/v1/partner/sessions/{attempt_id}/report-link",
            json={"expires_days": 5},
            headers=p1_hdrs,
        )
        assert link_res.status_code == 200
        link_data = link_res.get_json()
        assert link_data["expires_in_days"] == 5
        report_token = link_data["report_token"]

        # Public report endpoint serves sanitized report without user auth
        pub_res = client.get(f"/public/report/{report_token}")
        assert pub_res.status_code == 200
        pub_rep = pub_res.get_json()
        assert pub_rep["attempt_id"] == attempt_id
        assert pub_rep["candidate_label"] == "cand-alpha-01"
        assert len(pub_rep["events"]) == 1

        # Public report rejects tampered & expired tokens
        tampered = report_token[:-3] + ("xyz" if not report_token.endswith("xyz") else "abc")
        assert client.get(f"/public/report/{tampered}").status_code == 401

        expired_tok = partner_service.create_shared_report_token(
            attempt_id=attempt_id,
            partner_id=p1_data["partner"]["id"],
            expires_days=-1,
            secret_key=TEST_JWT_SECRET,
            issuer=TEST_JWT_ISSUER,
        )
        assert client.get(f"/public/report/{expired_tok}").status_code == 401

    def test_webhook_dispatch_records_delivery_and_handles_failures_safely(self, db_env, monkeypatch):
        client = db_env["client"]
        admin_hdrs = db_env["headers"](role="admin")

        created = client.post(
            "/admin/partners",
            json={
                "name": "Webhook Receiver Partner",
                "webhook_url": "https://hooks.partner.test/events",
            },
            headers=admin_hdrs,
        ).get_json()
        partner_id = created["partner"]["id"]
        webhook_secret = created["webhook_secret"]
        db_env["partner_ids"].append(partner_id)

        sess = client.post(
            "/api/v1/partner/sessions",
            json={"external_candidate_id": "cand-wh-1", "external_session_id": "ext-wh-1"},
            headers={"X-Partner-API-Key": created["api_key"]},
        ).get_json()
        attempt_id = sess["attempt_id"]
        db_env["attempt_ids"].append(attempt_id)

        captured_requests = []

        def _fake_urlopen_ok(req, timeout=5):
            captured_requests.append({
                "url": req.full_url,
                "headers": dict(req.header_items()),
                "body": req.data,
                "timeout": timeout,
            })
            return _FakeWebhookResponse(status=200)

        monkeypatch.setattr(urllib.request, "urlopen", _fake_urlopen_ok)

        # 1) Synchronous success delivery
        ok_res = partner_service.dispatch_partner_webhook(
            attempt_id,
            "session.flagged",
            {"status": "FLAGGED", "cheating_score": 18},
            async_send=False,
        )
        assert ok_res["status"] == "delivered"
        assert ok_res["http_status"] == 200
        assert len(captured_requests) == 1

        req_info = captured_requests[0]
        assert req_info["url"] == "https://hooks.partner.test/events"
        assert req_info["timeout"] == 5
        hdrs_lower = {k.lower(): v for k, v in req_info["headers"].items()}
        assert hdrs_lower["x-secureexam-event"] == "session.flagged"
        assert partner_service.verify_webhook_signature(
            webhook_secret, hdrs_lower["x-secureexam-signature"], req_info["body"]
        )

        # 2) Synchronous network error delivery — never raises and marks failed
        def _fake_urlopen_fail(req, timeout=5):
            raise urllib.error.URLError("connection refused")

        monkeypatch.setattr(urllib.request, "urlopen", _fake_urlopen_fail)
        fail_res = partner_service.dispatch_partner_webhook(
            attempt_id,
            "report.ready",
            {"status": "COMPLETED"},
            async_send=False,
        )
        assert fail_res["status"] == "failed"
        assert fail_res["http_status"] is None
        assert "connection refused" in (fail_res["last_error"] or "")

        # 3) Admin deliveries endpoint exposes both deliveries
        deliv_res = client.get(f"/admin/partners/{partner_id}/deliveries", headers=admin_hdrs)
        assert deliv_res.status_code == 200
        deliveries = deliv_res.get_json()["deliveries"]
        assert len(deliveries) >= 2
        statuses = {d["event_name"]: d["status"] for d in deliveries}
        assert statuses["session.flagged"] == "delivered"
        assert statuses["report.ready"] == "failed"

        # 4) Hook verification: end_attempt and termination trigger dispatch_partner_webhook
        hooked_events = []
        monkeypatch.setattr(
            partner_service,
            "dispatch_partner_webhook",
            lambda aid, ev, data=None, async_send=True: hooked_events.append((aid, ev, data)),
        )

        # Trigger termination via FULLSCREEN_TERMINATED (weight 15, repeat or high score)
        log_event_and_evaluate("FULLSCREEN_TERMINATED", attempt_id, threshold=10)
        assert any(aid == attempt_id and ev == "session.terminated" for aid, ev, _ in hooked_events)

        # Create a second attempt and finish it as FLAGGED via end_attempt
        sess2 = client.post(
            "/api/v1/partner/sessions",
            json={"external_candidate_id": "cand-wh-2"},
            headers={"X-Partner-API-Key": created["api_key"]},
        ).get_json()
        attempt_id_2 = sess2["attempt_id"]
        db_env["attempt_ids"].append(attempt_id_2)

        hooked_events.clear()
        end_res = end_attempt(attempt_id_2, force_flag=True, flag_reason="Flagged: Manual test")
        assert end_res["status"] == "FLAGGED"
        emitted_names = [ev for aid, ev, _ in hooked_events if aid == attempt_id_2]
        assert "session.flagged" in emitted_names
        assert "report.ready" in emitted_names
