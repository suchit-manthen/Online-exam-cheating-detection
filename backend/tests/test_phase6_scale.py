"""Phase 6 tests: Multi-Tenancy, Biometric Consent, Retention Purge, Signed Certificates & Edge Heartbeats."""

import copy
import json
import os
import sys
import uuid

import pytest

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

from app import create_app
from config import Config
from db.connection import db_cursor, init_db_pool
from db.migrate import init_db_schema
from services import auth_service, privacy_service
from services import proctoring_service as ps
from services.rate_limiter import limiter
from services.state_store import InMemoryStateStore

TEST_JWT_SECRET = "phase6-test-jwt-secret-key-at-least-32-chars!"
TEST_JWT_ISSUER = "secureexam-api"


@pytest.fixture
def db_env(monkeypatch):
    if not Config.DATABASE_URL:
        pytest.skip("DATABASE_URL not configured for PostgreSQL integration test")

    limiter.reset()
    mem_store = InMemoryStateStore(ttl_seconds=300, max_entries=200)
    rev_store = InMemoryStateStore(ttl_seconds=300, max_entries=200)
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

    created_org_ids = []
    created_attempt_ids = []

    def _headers(user_id="9001", email="admin-p6@example.com", role="admin"):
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
            "created_org_ids": created_org_ids,
            "created_attempt_ids": created_attempt_ids,
        }
    finally:
        with db_cursor(commit=True) as cur:
            if created_attempt_ids:
                cur.execute(
                    "DELETE FROM exam_attempts WHERE id = ANY(%s)",
                    (created_attempt_ids,),
                )
            if created_org_ids:
                cur.execute(
                    "DELETE FROM organizations WHERE id = ANY(%s)",
                    (created_org_ids,),
                )
        auth_service.set_revocation_store(old_rev)
        limiter.reset()


def _insert_attempt(
    created_attempt_ids,
    *,
    user_id="student-p6@example.com",
    exam_id="ai_exam_1",
    status="ONGOING",
    org_id=None,
    face_embedding=None,
    days_ago=0,
    ended_days_ago=None,
):
    with db_cursor(commit=True) as cur:
        cur.execute(
            """
            INSERT INTO exam_attempts (
                user_id, exam_id, status, org_id, face_embedding,
                started_at, ended_at, last_heartbeat_at
            )
            VALUES (
                %s, %s, %s, %s, %s,
                NOW() - make_interval(days => %s),
                CASE WHEN %s::int IS NOT NULL THEN NOW() - make_interval(days => %s::int) ELSE NULL END,
                NOW()
            )
            RETURNING id
            """,
            (
                user_id,
                exam_id,
                status,
                org_id,
                json.dumps(face_embedding) if face_embedding is not None else None,
                int(days_ago),
                ended_days_ago,
                ended_days_ago,
            ),
        )
        aid = cur.fetchone()[0]
    created_attempt_ids.append(aid)
    return aid


def test_org_crud_default_org_and_public_branding(db_env):
    client = db_env["client"]
    admin_hdrs = db_env["headers"](role="admin")
    student_hdrs = db_env["headers"](user_id="9002", email="stu@example.com", role="student")

    # Student cannot list/create orgs
    assert client.get("/admin/organizations", headers=student_hdrs).status_code == 403
    assert client.post("/admin/organizations", headers=student_hdrs, json={"slug": "x", "name": "X"}).status_code == 403

    # Default org is seeded idempotently & exposed via /tenant/branding
    res_default = client.get("/tenant/branding")
    assert res_default.status_code == 200
    default_body = res_default.get_json()
    assert default_body["slug"] == "default"
    assert default_body["name"] == "Default Organization"
    assert default_body["brand_color"] == "#2563eb"
    assert default_body["require_biometric_consent"] is True
    assert default_body["retention_days"] >= 1

    # Unknown org returns 404
    assert client.get("/tenant/branding?slug=does-not-exist-999").status_code == 404

    # Create a new tenant org
    unique_slug = f"acme-{uuid.uuid4().hex[:8]}"
    res_create = client.post(
        "/admin/organizations",
        headers=admin_hdrs,
        json={
            "slug": unique_slug,
            "name": "Acme University",
            "brand_color": "#0f766e",
            "logo_url": "https://acme.example.edu/logo.png",
            "proctoring_profile": "strict",
            "retention_days": 14,
            "require_biometric_consent": True,
        },
    )
    assert res_create.status_code == 201
    created_org = res_create.get_json()["organization"]
    org_id = created_org["id"]
    db_env["created_org_ids"].append(org_id)

    assert created_org["slug"] == unique_slug
    assert created_org["brand_color"] == "#0f766e"
    assert created_org["proctoring_profile"] == "strict"
    assert created_org["retention_days"] == 14

    # Duplicate slug yields 409
    res_dup = client.post(
        "/admin/organizations",
        headers=admin_hdrs,
        json={"slug": unique_slug, "name": "Duplicate Acme"},
    )
    assert res_dup.status_code == 409

    # Update org settings
    res_update = client.put(
        f"/admin/organizations/{org_id}",
        headers=admin_hdrs,
        json={
            "name": "Acme Tech Institute",
            "brand_color": "#7c3aed",
            "proctoring_profile": "relaxed",
            "retention_days": 45,
            "require_biometric_consent": False,
        },
    )
    assert res_update.status_code == 200
    updated_org = res_update.get_json()["organization"]
    assert updated_org["name"] == "Acme Tech Institute"
    assert updated_org["brand_color"] == "#7c3aed"
    assert updated_org["proctoring_profile"] == "relaxed"
    assert updated_org["retention_days"] == 45
    assert updated_org["require_biometric_consent"] is False

    # Public branding reflects updates
    res_brand = client.get(f"/tenant/branding?slug={unique_slug}")
    assert res_brand.status_code == 200
    brand_body = res_brand.get_json()
    assert brand_body == {
        "slug": unique_slug,
        "name": "Acme Tech Institute",
        "brand_color": "#7c3aed",
        "logo_url": "https://acme.example.edu/logo.png",
        "require_biometric_consent": False,
        "retention_days": 45,
    }

    # Admin list includes default + created org with counts
    res_list = client.get("/admin/organizations", headers=admin_hdrs)
    assert res_list.status_code == 200
    orgs = res_list.get_json()["organizations"]
    slugs = {o["slug"] for o in orgs}
    assert "default" in slugs
    assert unique_slug in slugs
    matched = next(o for o in orgs if o["slug"] == unique_slug)
    assert matched["exam_count"] == 0
    assert matched["attempt_count"] == 0


def test_biometric_consent_recording_and_ownership(db_env):
    client = db_env["client"]
    owner_email = "consent-owner@example.com"
    owner_hdrs = db_env["headers"](user_id="9101", email=owner_email, role="student")
    other_hdrs = db_env["headers"](user_id="9102", email="other@example.com", role="student")
    admin_hdrs = db_env["headers"](user_id="9100", email="admin@example.com", role="admin")

    aid = _insert_attempt(db_env["created_attempt_ids"], user_id=owner_email, status="ONGOING")

    # Before consent, GET returns consented: False
    res_before = client.get(f"/attempts/{aid}/consent", headers=owner_hdrs)
    assert res_before.status_code == 200
    assert res_before.get_json()["consented"] is False

    # Other student cannot post or read consent
    assert client.post(f"/attempts/{aid}/consent", headers=other_hdrs, json={"accepted": True}).status_code == 403
    assert client.get(f"/attempts/{aid}/consent", headers=other_hdrs).status_code == 403

    # Owner records consent
    res_post = client.post(
        f"/attempts/{aid}/consent",
        headers={**owner_hdrs, "User-Agent": "SecureExamTestAgent/1.0"},
        json={"consent_version": "v1.2", "accepted": True},
    )
    assert res_post.status_code == 200
    consent = res_post.get_json()["consent"]
    assert consent["attempt_id"] == aid
    assert consent["consent_version"] == "v1.2"
    assert consent["accepted"] is True
    assert consent["user_agent"] == "SecureExamTestAgent/1.0"
    assert consent["consented_at"] is not None

    # Admin can inspect consent
    res_get = client.get(f"/attempts/{aid}/consent", headers=admin_hdrs)
    assert res_get.status_code == 200
    body = res_get.get_json()
    assert body["consented"] is True
    assert body["consent_version"] == "v1.2"
    assert body["consented_at"] is not None


def test_privacy_retention_purge_dry_run_and_live_safety(db_env, monkeypatch):
    client = db_env["client"]
    admin_hdrs = db_env["headers"](role="admin")

    # Create a dedicated org so we isolate purge scope from any other DB rows
    unique_slug = f"purge-org-{uuid.uuid4().hex[:8]}"
    res_org = client.post(
        "/admin/organizations",
        headers=admin_hdrs,
        json={"slug": unique_slug, "name": "Purge Test Org", "retention_days": 30},
    )
    assert res_org.status_code == 201
    org_id = res_org.get_json()["organization"]["id"]
    db_env["created_org_ids"].append(org_id)

    # 1. Expired closed attempt (ended 45 days ago) -> MUST be purged
    expired_closed_id = _insert_attempt(
        db_env["created_attempt_ids"],
        user_id="expired@example.com",
        status="COMPLETED",
        org_id=org_id,
        face_embedding=[0.1, 0.2, 0.3],
        days_ago=46,
        ended_days_ago=45,
    )
    # 2. Recent closed attempt (ended 5 days ago) -> MUST NOT be purged
    recent_closed_id = _insert_attempt(
        db_env["created_attempt_ids"],
        user_id="recent@example.com",
        status="FLAGGED",
        org_id=org_id,
        face_embedding=[0.4, 0.5, 0.6],
        days_ago=6,
        ended_days_ago=5,
    )
    # 3. Old ONGOING attempt (started 60 days ago) -> MUST NEVER be touched!
    old_ongoing_id = _insert_attempt(
        db_env["created_attempt_ids"],
        user_id="ongoing@example.com",
        status="ONGOING",
        org_id=org_id,
        face_embedding=[0.7, 0.8, 0.9],
        days_ago=60,
        ended_days_ago=None,
    )

    with db_cursor(commit=True) as cur:
        cur.execute(
            """
            INSERT INTO cheating_events (attempt_id, event_type, weight, evidence_url)
            VALUES
                (%s, 'PHONE_DETECTED', 5, 's3key:evidence/expired/phone_1.webp'),
                (%s, 'NO_FACE', 2, 'data:image/webp;base64,QUFB'),
                (%s, 'PHONE_DETECTED', 5, 's3key:evidence/recent/phone_2.webp'),
                (%s, 'PHONE_DETECTED', 5, 's3key:evidence/ongoing/phone_3.webp')
            """,
            (expired_closed_id, expired_closed_id, recent_closed_id, old_ongoing_id),
        )

    deleted_s3_keys = []

    class _FakeStorage:
        def delete_snapshot(self, url):
            deleted_s3_keys.append(url)
            return True

    monkeypatch.setattr(privacy_service, "get_storage_service", lambda: _FakeStorage())

    # Dry-run preview: counts match expired attempt only, DB untouched
    res_dry = client.post(
        "/admin/privacy/purge-expired",
        headers=admin_hdrs,
        json={"retention_days": 30, "org_id": org_id, "dry_run": True},
    )
    assert res_dry.status_code == 200
    dry = res_dry.get_json()
    assert dry["dry_run"] is True
    assert dry["retention_days"] == 30
    assert dry["expired_attempts"] == 1
    assert dry["purged_embeddings"] == 1
    assert dry["purged_snapshots"] == 2
    assert deleted_s3_keys == []

    # Live purge: clears ONLY expired closed attempt & invokes S3 delete for s3key: URL
    res_live = client.post(
        "/admin/privacy/purge-expired",
        headers=admin_hdrs,
        json={"retention_days": 30, "org_id": org_id, "dry_run": False},
    )
    assert res_live.status_code == 200
    live = res_live.get_json()
    assert live["dry_run"] is False
    assert live["expired_attempts"] == 1
    assert live["purged_embeddings"] == 1
    assert live["purged_snapshots"] == 2
    assert deleted_s3_keys == ["s3key:evidence/expired/phone_1.webp"]

    # Verify DB state directly
    with db_cursor() as cur:
        cur.execute(
            "SELECT id, face_embedding FROM exam_attempts WHERE id = ANY(%s)",
            ([expired_closed_id, recent_closed_id, old_ongoing_id],),
        )
        emb_by_id = dict(cur.fetchall())
        assert emb_by_id[expired_closed_id] is None
        assert emb_by_id[recent_closed_id] is not None
        assert emb_by_id[old_ongoing_id] is not None

        cur.execute(
            "SELECT attempt_id, COUNT(*) FROM cheating_events WHERE attempt_id = ANY(%s) AND evidence_url IS NOT NULL GROUP BY attempt_id",
            ([expired_closed_id, recent_closed_id, old_ongoing_id],),
        )
        snap_by_id = dict(cur.fetchall())
        assert snap_by_id.get(expired_closed_id, 0) == 0
        assert snap_by_id.get(recent_closed_id, 0) == 1
        assert snap_by_id.get(old_ongoing_id, 0) == 1

    # Subsequent dry-run finds 0 expired records
    res_after = client.post(
        "/admin/privacy/purge-expired",
        headers=admin_hdrs,
        json={"retention_days": 30, "org_id": org_id, "dry_run": True},
    )
    assert res_after.status_code == 200
    assert res_after.get_json()["expired_attempts"] == 0


def test_tamper_evident_certificate_signing_and_verification(db_env):
    client = db_env["client"]
    admin_hdrs = db_env["headers"](role="admin")

    aid = _insert_attempt(
        db_env["created_attempt_ids"],
        user_id="cert-student@example.com",
        status="COMPLETED",
        days_ago=1,
        ended_days_ago=0,
    )

    # Admin generates signed integrity certificate
    res_cert = client.get(f"/admin/attempt/{aid}/certificate", headers=admin_hdrs)
    assert res_cert.status_code == 200
    payload = res_cert.get_json()
    assert payload["algorithm"] == "HMAC-SHA256"
    assert isinstance(payload["signature"], str) and len(payload["signature"]) == 64
    assert payload["certificate"]["attempt_id"] == aid
    assert payload["certificate"]["user_id"] == "cert-student@example.com"
    assert payload["certificate"]["status"] == "COMPLETED"

    # Public verify endpoint validates intact certificate
    res_ok = client.post(
        "/public/verify-certificate",
        json={"certificate": payload["certificate"], "signature": payload["signature"]},
    )
    assert res_ok.status_code == 200
    assert res_ok.get_json() == {"valid": True}

    # Tampering with any certificate field fails verification
    tampered = copy.deepcopy(payload["certificate"])
    tampered["cheating_score"] = 999
    res_tampered = client.post(
        "/public/verify-certificate",
        json={"certificate": tampered, "signature": payload["signature"]},
    )
    assert res_tampered.status_code == 200
    assert res_tampered.get_json() == {"valid": False}

    # Tampering with signature fails verification
    bad_sig = ("0" if payload["signature"][0] != "0" else "1") + payload["signature"][1:]
    res_bad_sig = client.post(
        "/public/verify-certificate",
        json={"certificate": payload["certificate"], "signature": bad_sig},
    )
    assert res_bad_sig.status_code == 200
    assert res_bad_sig.get_json() == {"valid": False}

    # Non-existent attempt returns 404
    assert client.get("/admin/attempt/999999999/certificate", headers=admin_hdrs).status_code == 404


def test_analyze_frame_edge_heartbeat_skips_heavy_cv_and_updates_telemetry(db_env, monkeypatch):
    client = db_env["client"]
    student_email = "edge-student@example.com"
    student_hdrs = db_env["headers"](user_id="9201", email=student_email, role="student")

    aid = _insert_attempt(
        db_env["created_attempt_ids"],
        user_id=student_email,
        status="ONGOING",
    )

    def _boom(*args, **kwargs):
        raise AssertionError("Heavy server CV should not be invoked on edge_heartbeat!")

    monkeypatch.setattr(ps, "detect_phone", _boom)
    monkeypatch.setattr(ps, "analyze_face", _boom)
    monkeypatch.setattr(ps, "extract_embedding", _boom)

    # edge_heartbeat works WITHOUT an image and skips heavy CV
    res = client.post(
        "/analyze-frame",
        headers=student_hdrs,
        json={
            "attempt_id": aid,
            "mode": "edge_heartbeat",
            "edge_hint": {"faces": 1, "suspicious": False},
            "ui_active": True,
        },
    )
    assert res.status_code == 200
    body = res.get_json()
    assert body["inference_mode"] == "edge_heartbeat"
    assert body["faces_detected"] == 1
    assert body["phone_detected"] is False
    assert body["ui_active"] is True

    # Telemetry was recorded & flushed immediately on first frame
    with db_cursor() as cur:
        cur.execute(
            "SELECT frames_analyzed, last_frame_at FROM exam_attempts WHERE id = %s",
            (aid,),
        )
        frames_analyzed, last_frame_at = cur.fetchone()
        assert frames_analyzed >= 1
        assert last_frame_at is not None

    # Default mode="full" still requires image
    res_missing_img = client.post(
        "/analyze-frame",
        headers=student_hdrs,
        json={"attempt_id": aid},
    )
    assert res_missing_img.status_code == 400
