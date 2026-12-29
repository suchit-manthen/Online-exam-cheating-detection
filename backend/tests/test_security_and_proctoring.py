"""
Self-contained security, anti-cheat, Redis StateStore, CV/liveness, admin,
and storage pytest suite (zero external PostgreSQL or Redis required).
"""

import base64
import os
import sys
from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock, patch

import cv2
import jwt
import numpy as np
import pytest

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

from app import create_app
from config import Config, _resolve_jwt_secret
from proctoring import face as face_mod
from proctoring import face_auth as face_auth_mod
from routes import admin as admin_routes
from routes import exam as exam_routes
from routes import face_auth as face_auth_routes
from routes import frontend_events as fe_routes
from routes import proctoring as proctoring_routes
from schemas import ValidationError, parse_login, parse_register
from services import auth_service
from services import proctoring_service as ps
from services.exam_service import ExamAlreadyExistsError
from services.rate_limiter import limiter
from services.scoring_service import check_termination_reason, compute_final_status
from services.state_store import InMemoryStateStore, RedisStateStore
from services.storage_service import DataUriThumbnailStorage, S3CompatibleStorage


def _make_jpeg_data_uri(img=None, width=160, height=120, color=120):
    if img is None:
        img = np.full((height, width, 3), color, dtype=np.uint8)
    ok, buf = cv2.imencode(".jpg", img)
    assert ok
    return "data:image/jpeg;base64," + base64.b64encode(buf).decode("ascii")


def _make_fake_landmarks(nose_shift_x=0.0, nose_shift_y=0.0, eye_open=0.30, iod=0.30):
    """Build 478 synthetic normalized landmarks suitable for liveness & EAR tests."""

    class _Lm:
        def __init__(self, x, y, z=0.0):
            self.x = float(x)
            self.y = float(y)
            self.z = float(z)

    lms = [_Lm(0.5, 0.5) for _ in range(478)]
    half_iod = iod / 2.0
    # Outer eye corners
    lms[33] = _Lm(0.5 - half_iod, 0.38)
    lms[263] = _Lm(0.5 + half_iod, 0.38)
    # Inner eye corners
    lms[133] = _Lm(0.5 - half_iod * 0.4, 0.38)
    lms[362] = _Lm(0.5 + half_iod * 0.4, 0.38)

    # 6-point eye landmarks for EAR (right: 33,160,158,133,153,144; left: 362,385,387,263,373,380)
    eye_w = half_iod * 0.6
    half_h = (eye_open * eye_w) / 2.0
    lms[160] = _Lm(0.5 - half_iod * 0.8, 0.38 - half_h)
    lms[158] = _Lm(0.5 - half_iod * 0.6, 0.38 - half_h)
    lms[153] = _Lm(0.5 - half_iod * 0.6, 0.38 + half_h)
    lms[144] = _Lm(0.5 - half_iod * 0.8, 0.38 + half_h)

    lms[385] = _Lm(0.5 + half_iod * 0.6, 0.38 - half_h)
    lms[387] = _Lm(0.5 + half_iod * 0.8, 0.38 - half_h)
    lms[373] = _Lm(0.5 + half_iod * 0.8, 0.38 + half_h)
    lms[380] = _Lm(0.5 + half_iod * 0.6, 0.38 + half_h)

    # Nose, chin, mouth
    lms[1] = _Lm(0.5 + nose_shift_x, 0.50 + nose_shift_y)
    lms[152] = _Lm(0.5, 0.76)
    lms[61] = _Lm(0.42, 0.63)
    lms[291] = _Lm(0.58, 0.63)
    return lms


def _project_model_points(pitch_deg=0.0, yaw_deg=0.0, roll_deg=0.0, frame_shape=(480, 640)):
    """Project face_mod._MODEL_POINTS_3D through a synthetic pinhole camera."""
    h, w = frame_shape
    focal = float(w)
    cam_matrix = np.array(
        [[focal, 0.0, w / 2.0], [0.0, focal, h / 2.0], [0.0, 0.0, 1.0]],
        dtype=np.float64,
    )
    dist = np.zeros((4, 1), dtype=np.float64)

    # Right-handed OpenCV camera frame (+X right, +Y down, +Z forward/away).
    # Positive pitch (chin tilts down/back toward +Z) corresponds to rotation about +X by +pitch_deg.
    px, py, pz = np.deg2rad([pitch_deg, yaw_deg, roll_deg])
    rx = np.array([[1, 0, 0], [0, np.cos(px), -np.sin(px)], [0, np.sin(px), np.cos(px)]], dtype=np.float64)
    ry = np.array([[np.cos(py), 0, np.sin(py)], [0, 1, 0], [-np.sin(py), 0, np.cos(py)]], dtype=np.float64)
    rz = np.array([[np.cos(pz), -np.sin(pz), 0], [np.sin(pz), np.cos(pz), 0], [0, 0, 1]], dtype=np.float64)
    rmat = ry @ rx @ rz
    rvec, _ = cv2.Rodrigues(rmat)
    tvec = np.array([[0.0], [0.0], [500.0]], dtype=np.float64)

    pts2d, _ = cv2.projectPoints(face_mod._MODEL_POINTS_3D, rvec, tvec, cam_matrix, dist)
    pts2d = pts2d.reshape(-1, 2)

    class _Lm:
        def __init__(self, x, y):
            self.x = float(x)
            self.y = float(y)

    lms = [_Lm(0.5, 0.5) for _ in range(300)]
    model_indices = (1, 152, 33, 263, 61, 291)
    for idx, (u, v) in zip(model_indices, pts2d):
        lms[idx] = _Lm(u / w, v / h)
    return lms


class _FakeRedis:
    """Minimal in-memory Redis double supporting hashes, sets, TTL kwargs, and optional Lua eval."""

    def __init__(self, support_eval=True):
        self.kv = {}
        self.set_ttls = {}
        self.hashes = {}
        self.sets = {}
        self.ttls = {}
        self.deleted = []
        self.eval_calls = 0
        self._support_eval = support_eval

    def hgetall(self, k):
        return dict(self.hashes.get(k, {}))

    def hget(self, k, field):
        return self.hashes.get(k, {}).get(field)

    def hset(self, k, mapping):
        self.hashes.setdefault(k, {}).update(mapping)

    def hincrby(self, k, field, amt):
        h = self.hashes.setdefault(k, {})
        h[field] = int(h.get(field, 0)) + int(amt)
        return h[field]

    def hdel(self, k, field):
        self.hashes.get(k, {}).pop(field, None)

    def get(self, k):
        return self.kv.get(k)

    def set(self, k, v, ex=None, px=None, nx=False):
        if nx and k in self.kv:
            return False
        self.kv[k] = v
        self.set_ttls[k] = {"ex": ex, "px": px}
        return True

    def sadd(self, k, member):
        self.sets.setdefault(k, set()).add(member)

    def srem(self, k, member):
        self.sets.get(k, set()).discard(member)

    def smembers(self, k):
        return set(self.sets.get(k, set()))

    def expire(self, k, ttl):
        self.ttls[k] = ttl
        return True

    def delete(self, *keys):
        self.deleted.extend(keys)
        for k in keys:
            self.kv.pop(k, None)
            self.hashes.pop(k, None)
            self.sets.pop(k, None)

    def eval(self, script, numkeys, key, field, ttl):
        if not self._support_eval:
            raise AttributeError("eval disabled")
        self.eval_calls += 1
        assert numkeys == 1
        h = self.hashes.setdefault(key, {})
        val = int(h.get(field, 0) or 0)
        if val <= 0:
            h.pop(field, None)
            return 0
        rem = int(h.get(field, 0)) - val
        if rem <= 0:
            h.pop(field, None)
        else:
            h[field] = rem
        self.ttls[key] = int(ttl)
        return val


class _FailingRedis:
    """Raises RuntimeError on every Redis command to verify in-memory fallback."""

    def __getattr__(self, name):
        def _boom(*args, **kwargs):
            raise RuntimeError(f"Redis down during {name}")

        return _boom


@pytest.fixture
def test_env(monkeypatch):
    """Provide an isolated Flask test client with fresh in-memory stores & rate limiter."""
    limiter.reset()
    mem_store = InMemoryStateStore(ttl_seconds=300, max_entries=100)
    rev_store = InMemoryStateStore(ttl_seconds=300, max_entries=100)

    old_rev_store = auth_service._revocation_store
    auth_service.set_revocation_store(rev_store)
    monkeypatch.setattr(ps, "state_store", mem_store)
    monkeypatch.setattr(fe_routes, "state_store", mem_store)
    monkeypatch.setattr(Config, "DATABASE_URL", None)

    class _TestConfig(Config):
        TESTING = True
        DATABASE_URL = None
        JWT_SECRET_KEY = "unit-test-jwt-secret-key-at-least-32-chars!"
        JWT_ISSUER = "secureexam-api"
        SEED_DEMO_USERS = False

    app = create_app(_TestConfig)
    client = app.test_client()

    def _headers(user_id="1", email="student@example.com", role="student", expires_minutes=30):
        tok = auth_service.create_access_token(
            user_id,
            email,
            role,
            secret_key=_TestConfig.JWT_SECRET_KEY,
            expires_minutes=expires_minutes,
            issuer=_TestConfig.JWT_ISSUER,
        )
        return {"Authorization": f"Bearer {tok}"}, tok

    try:
        yield {
            "app": app,
            "client": client,
            "config": _TestConfig,
            "state_store": mem_store,
            "revocation_store": rev_store,
            "auth_headers": _headers,
        }
    finally:
        auth_service.set_revocation_store(old_rev_store)
        limiter.reset()


# ==============================================================================
# 1. RedisStateStore
# ==============================================================================
class TestRedisStateStore:
    def test_zero_cooldown_deletes_key_instead_of_locking_for_ttl(self):
        fake = _FakeRedis()
        store = RedisStateStore(fake, ttl_seconds=5400)

        assert store.try_acquire_cooldown(7, "PHONE_DETECTED", 10.0) is True
        cd_key = "proctor:7:cd:PHONE_DETECTED"
        idx_key = "proctor:7:cd_keys"
        assert cd_key in fake.kv
        assert cd_key in fake.sets[idx_key]

        # Zero cooldown must delete key and remove from index (never set ex=5400!)
        assert store.try_acquire_cooldown(7, "PHONE_DETECTED", 0) is True
        assert cd_key not in fake.kv
        assert cd_key not in fake.sets[idx_key]
        assert cd_key in fake.deleted
        # Positive cooldown immediately afterward must succeed
        assert store.try_acquire_cooldown(7, "PHONE_DETECTED", 5.0) is True
        assert fake.set_ttls[cd_key]["px"] == 5000

    def test_reset_cooldown_clears_key_and_index(self):
        fake = _FakeRedis()
        store = RedisStateStore(fake, ttl_seconds=300)

        assert store.try_acquire_cooldown(9, "__identity_check__", 30.0) is True
        assert store.try_acquire_cooldown(9, "__identity_check__", 30.0) is False

        store.reset_cooldown(9, "__identity_check__")
        assert "proctor:9:cd:__identity_check__" not in fake.kv
        assert "proctor:9:cd:__identity_check__" not in fake.sets.get("proctor:9:cd_keys", set())
        assert store.try_acquire_cooldown(9, "__identity_check__", 30.0) is True

    def test_atomic_drain_counter_lua_and_non_eval_paths(self):
        fake_lua = _FakeRedis(support_eval=True)
        store_lua = RedisStateStore(fake_lua, ttl_seconds=300)
        assert store_lua.increment_counter(1, "pending_frames", delta=3) == 3
        assert store_lua.drain_counter(1, "pending_frames") == 3
        assert fake_lua.eval_calls == 1
        assert store_lua.drain_counter(1, "pending_frames") == 0

        no_eval = _FakeRedis()
        # Hide `eval` on a plain wrapper so hasattr(..., "eval") is False
        class _PlainRedis:
            def __init__(self, inner):
                self._inner = inner

            def hincrby(self, *a, **kw):
                return self._inner.hincrby(*a, **kw)

            def hget(self, *a, **kw):
                return self._inner.hget(*a, **kw)

            def hdel(self, *a, **kw):
                return self._inner.hdel(*a, **kw)

            def expire(self, *a, **kw):
                return self._inner.expire(*a, **kw)

        store_plain = RedisStateStore(_PlainRedis(no_eval), ttl_seconds=300)
        assert store_plain.increment_counter(2, "pending_frames", delta=4) == 4
        assert store_plain.drain_counter(2, "pending_frames") == 4
        assert store_plain.drain_counter(2, "pending_frames") == 0

    def test_fallback_on_redis_errors(self):
        store = RedisStateStore(_FailingRedis(), ttl_seconds=300)

        store.update_state(5, {"identity_warned": True})
        assert store.get_state(5)["identity_warned"] is True

        assert store.try_acquire_cooldown(5, "NO_FACE", 10.0, now=100.0) is True
        assert store.try_acquire_cooldown(5, "NO_FACE", 10.0, now=102.0) is False
        store.reset_cooldown(5, "NO_FACE")
        assert store.try_acquire_cooldown(5, "NO_FACE", 10.0, now=103.0) is True

        assert store.increment_counter(5, "pending_frames", delta=2) == 2
        assert store.drain_counter(5, "pending_frames") == 2
        store.increment_counter(5, "x", delta=1)
        store.reset_counter(5, "x")
        assert store.drain_counter(5, "x") == 0

        store.set_cached_embedding(5, [0.1, 0.2])
        assert store.get_cached_embedding(5) == (True, [0.1, 0.2])

        store.revoke_token("jti-fallback", 60)
        assert store.is_token_revoked("jti-fallback") is True

    def test_revoke_and_check_token_revoked(self):
        fake = _FakeRedis()
        store = RedisStateStore(fake, ttl_seconds=300)

        assert store.is_token_revoked("") is False
        assert store.is_token_revoked("abc-jti") is False
        store.revoke_token("abc-jti", 120)
        assert store.is_token_revoked("abc-jti") is True
        assert fake.set_ttls["proctor:revoked_jti:abc-jti"]["ex"] == 120


# ==============================================================================
# 2. Config._resolve_jwt_secret
# ==============================================================================
class TestJwtSecretConfig:
    def test_prod_raises_when_missing_or_short(self, monkeypatch):
        monkeypatch.delenv("JWT_SECRET_KEY", raising=False)
        with pytest.raises(RuntimeError, match="at least 32 characters"):
            _resolve_jwt_secret(True)

        monkeypatch.setenv("JWT_SECRET_KEY", "   ")
        with pytest.raises(RuntimeError, match="at least 32 characters"):
            _resolve_jwt_secret(True)

        monkeypatch.setenv("JWT_SECRET_KEY", "a" * 31)
        with pytest.raises(RuntimeError, match="at least 32 characters"):
            _resolve_jwt_secret(True)

    def test_prod_succeeds_with_32_plus_chars(self, monkeypatch):
        strong = "s" * 32
        monkeypatch.setenv("JWT_SECRET_KEY", strong)
        assert _resolve_jwt_secret(True) == strong

    def test_dev_allows_ephemeral_secret(self, monkeypatch):
        monkeypatch.delenv("JWT_SECRET_KEY", raising=False)
        eph = _resolve_jwt_secret(False)
        assert isinstance(eph, str)
        assert len(eph) == 64  # secrets.token_hex(32)


# ==============================================================================
# 3. Auth, JWT, Logout Revocation, Refresh, Password Schemas
# ==============================================================================
class TestAuthAndSchemas:
    def test_pyjwt_hs256_roundtrip_claims(self):
        assert auth_service._pyjwt is not None
        secret = "test-hs256-secret-key-with-32-chars!"
        token = auth_service.create_access_token(
            42, "alice@example.com", "student", secret_key=secret, expires_minutes=5, issuer="secureexam-api"
        )
        raw = jwt.decode(token, secret, algorithms=["HS256"], issuer="secureexam-api")
        assert raw["sub"] == "42"
        assert raw["email"] == "alice@example.com"
        assert raw["role"] == "student"
        assert raw["iss"] == "secureexam-api"
        assert isinstance(raw["jti"], str) and len(raw["jti"]) >= 16
        assert raw["exp"] > raw["iat"]

        decoded = auth_service.decode_access_token(token, secret_key=secret, issuer="secureexam-api")
        assert decoded["jti"] == raw["jti"]

        with pytest.raises(auth_service.AuthError, match="issuer"):
            auth_service.decode_access_token(token, secret_key=secret, issuer="other-issuer")

    def test_logout_revokes_token_and_refresh_issues_fresh_token(self, test_env):
        client = test_env["client"]
        headers, tok = test_env["auth_headers"](user_id="7", email="bob@example.com", role="student")

        me_ok = client.get("/auth/me", headers=headers)
        assert me_ok.status_code == 200
        assert me_ok.get_json()["user"]["email"] == "bob@example.com"

        ref = client.post("/auth/refresh", headers=headers)
        assert ref.status_code == 200
        new_tok = ref.get_json()["token"]
        assert new_tok != tok
        new_claims = auth_service.decode_access_token(new_tok, secret_key=test_env["config"].JWT_SECRET_KEY)
        old_claims = auth_service.decode_access_token(tok, secret_key=test_env["config"].JWT_SECRET_KEY)
        assert new_claims["jti"] != old_claims["jti"]

        lo = client.post("/auth/logout", headers=headers)
        assert lo.status_code == 200
        assert lo.get_json()["status"] == "logged_out"

        me_revoked = client.get("/auth/me", headers=headers)
        assert me_revoked.status_code == 401
        assert me_revoked.get_json()["error"]["message"] == "Token has been revoked"

        # Freshly refreshed token with distinct jti remains valid
        assert client.get("/auth/me", headers={"Authorization": f"Bearer {new_tok}"}).status_code == 200

    def test_password_validation_register_vs_login(self):
        with pytest.raises(ValidationError, match="8 characters"):
            parse_register({"email": "new@example.com", "password": "short"})
        reg = parse_register({"email": "NEW@Example.com", "password": "validpassword"})
        assert reg.email == "new@example.com"
        assert reg.password == "validpassword"

        legacy = parse_login({"email": "student@example.com", "password": "exam123"})
        assert legacy.email == "student@example.com"
        assert legacy.password == "exam123"


# ==============================================================================
# 4. Anti-Cheat Routes & Server-Side Fullscreen 3-Strike
# ==============================================================================
class TestAntiCheatRoutesAndScoring:
    def test_questions_exam_mismatch_and_unknown_exam_404(self, test_env, monkeypatch):
        client = test_env["client"]
        headers, _ = test_env["auth_headers"](user_id="1", email="s@example.com", role="student")

        # Unknown exam returns 404 (no silent fallback to ai_exam_1)
        monkeypatch.setattr(exam_routes, "get_exam_metadata", lambda eid: None)
        r_unknown = client.get("/exams/does_not_exist/questions?attempt_id=1", headers=headers)
        assert r_unknown.status_code == 404
        assert r_unknown.get_json()["error"]["code"] == "EXAM_NOT_FOUND"

        # Attempt belonging to another exam returns 403 EXAM_MISMATCH
        monkeypatch.setattr(
            exam_routes,
            "get_exam_metadata",
            lambda eid: {"exam_id": eid, "title": "Other", "duration_seconds": 600, "is_active": True, "question_count": 1},
        )
        monkeypatch.setattr(
            exam_routes,
            "get_attempt_owner",
            lambda aid: {
                "user_id": "s@example.com",
                "account_id": 1,
                "exam_id": "different_exam",
                "status": "ONGOING",
                "face_registered": True,
            },
        )
        r_mismatch = client.get("/exams/ai_exam_1/questions?attempt_id=55", headers=headers)
        assert r_mismatch.status_code == 403
        assert r_mismatch.get_json()["error"]["code"] == "EXAM_MISMATCH"

    @pytest.mark.parametrize(
        "record,expected_status,expected_code",
        [
            ({"created": False, "error": "EXAM_LOCKED"}, 403, "EXAM_LOCKED"),
            ({"created": False, "error": "ATTEMPT_LIMIT_REACHED"}, 403, "ATTEMPT_LIMIT_REACHED"),
            ({"created": False, "error": "ACTIVE_ATTEMPT_EXISTS", "attempt_id": 77}, 409, "ACTIVE_ATTEMPT_EXISTS"),
        ],
    )
    def test_start_exam_guards(self, test_env, monkeypatch, record, expected_status, expected_code):
        client = test_env["client"]
        headers, _ = test_env["auth_headers"](user_id="1", email="s@example.com", role="student")

        # Unknown / inactive exam -> 404
        monkeypatch.setattr(exam_routes, "exam_exists", lambda eid, require_active=True: False)
        r_missing = client.post("/start-exam", json={"exam_id": "inactive_exam"}, headers=headers)
        assert r_missing.status_code == 404
        assert r_missing.get_json()["error"]["code"] == "EXAM_NOT_FOUND"

        monkeypatch.setattr(exam_routes, "exam_exists", lambda eid, require_active=True: True)
        monkeypatch.setattr(
            exam_routes,
            "get_exam_metadata",
            lambda eid: {"exam_id": eid, "title": "AI", "duration_seconds": 1800, "is_active": True, "question_count": 10},
        )
        monkeypatch.setattr(exam_routes, "create_attempt_guarded", lambda *a, **kw: record)
        resp = client.post("/start-exam", json={"exam_id": "ai_exam_1"}, headers=headers)
        assert resp.status_code == expected_status
        assert resp.get_json()["error"]["code"] == expected_code
        if expected_status == 409:
            assert resp.get_json()["attempt_id"] == 77

    def test_end_exam_flags_single_frame_bypass_and_persists_flag_reason(self, test_env, monkeypatch):
        client = test_env["client"]
        headers, _ = test_env["auth_headers"](user_id="1", email="s@example.com", role="student")
        started_60s_ago = datetime.now(UTC) - timedelta(seconds=60)
        owner = {
            "user_id": "s@example.com",
            "account_id": 1,
            "exam_id": "ai_exam_1",
            "status": "ONGOING",
            "started_at": started_60s_ago,
            "frames_analyzed": 1,
            "cheating_score": 0,
            "face_registered": True,
        }
        logged_events = []
        end_calls = []

        monkeypatch.setattr(exam_routes, "get_attempt_owner", lambda aid: owner)
        monkeypatch.setattr(
            exam_routes,
            "get_exam_metadata",
            lambda eid: {"exam_id": eid, "title": "AI", "duration_seconds": 1800, "is_active": True, "question_count": 1},
        )
        monkeypatch.setattr(ps, "flush_pending_frames", lambda aid: 0)
        monkeypatch.setattr(ps, "clear_attempt_state", lambda aid: None)
        monkeypatch.setattr(
            exam_routes,
            "log_event_and_evaluate",
            lambda evt, aid, **kw: logged_events.append((evt, aid, kw.get("details"))),
        )
        monkeypatch.setattr(
            exam_routes,
            "grade_exam_answers",
            lambda eid, ans: {"correct": 0, "answered": 0, "total": 1, "percentage": 0.0},
        )
        monkeypatch.setattr(exam_routes, "save_submission", lambda *a, **kw: True)

        def fake_end_attempt(aid, force_flag=False, flag_reason=None):
            end_calls.append({"aid": aid, "force_flag": force_flag, "flag_reason": flag_reason})
            return {"status": "FLAGGED" if force_flag else "COMPLETED", "reason": flag_reason}

        monkeypatch.setattr(exam_routes, "end_attempt", fake_end_attempt)

        resp = client.post("/end-exam", json={"attempt_id": 101, "answers": {}}, headers=headers)
        assert resp.status_code == 200
        body = resp.get_json()
        assert body["status"] == "FLAGGED"
        assert logged_events and logged_events[0][0] == "LOW_TELEMETRY_COVERAGE"
        assert logged_events[0][2]["frames_analyzed"] == 1
        assert end_calls[0]["force_flag"] is True
        assert "Insufficient webcam telemetry coverage" in end_calls[0]["flag_reason"]

    def test_flagged_attempt_short_circuits_analyze_frame_and_log_event(self, test_env, monkeypatch):
        client = test_env["client"]
        headers, _ = test_env["auth_headers"](user_id="1", email="s@example.com", role="student")
        flagged_owner = {
            "user_id": "s@example.com",
            "account_id": 1,
            "exam_id": "ai_exam_1",
            "status": "FLAGGED",
            "cheating_score": 9,
            "face_registered": True,
        }
        monkeypatch.setattr(proctoring_routes, "get_attempt_owner", lambda aid: flagged_owner)
        monkeypatch.setattr(fe_routes, "get_attempt_owner", lambda aid: flagged_owner)

        process_mock = MagicMock()
        log_mock = MagicMock()
        monkeypatch.setattr(proctoring_routes, "process_frame", process_mock)
        monkeypatch.setattr(fe_routes, "log_event_and_evaluate", log_mock)

        rf = client.post(
            "/analyze-frame",
            json={"attempt_id": 22, "image": _make_jpeg_data_uri()},
            headers=headers,
        )
        assert rf.status_code == 200
        assert rf.get_json()["status"] == "FLAGGED"
        assert rf.get_json()["cheating_score"] == 9
        process_mock.assert_not_called()

        rl = client.post(
            "/log-event",
            json={"attempt_id": 22, "event": "TAB_SWITCH"},
            headers=headers,
        )
        assert rl.status_code == 200
        assert rl.get_json()["status"] == "FLAGGED"
        assert rl.get_json()["cheating_score"] == 9
        log_mock.assert_not_called()

    def test_server_side_three_strike_fullscreen_exit_terminates(self):
        assert check_termination_reason(6, {"FULLSCREEN_EXIT_WARNING": 1, "FULLSCREEN_EXIT_REPEAT": 1}) is None

        reason = check_termination_reason(9, {"FULLSCREEN_EXIT_WARNING": 1, "FULLSCREEN_EXIT_REPEAT": 2})
        assert reason is not None
        assert "Repeated Fullscreen Exit (3x)" in reason

        status, final_reason = compute_final_status(6, {"FULLSCREEN_EXIT_WARNING": 2, "FULLSCREEN_EXIT_REPEAT": 1})
        assert status == "TERMINATED"
        assert "Repeated Fullscreen Exit (3x)" in final_reason


# ==============================================================================
# 5. CV, Liveness, Pose, and Proctoring Service
# ==============================================================================
class TestCvLivenessAndProctoringService:
    def test_capture_face_guards_and_lite_mode_honesty(self, test_env, monkeypatch):
        client = test_env["client"]
        headers, _ = test_env["auth_headers"](user_id="1", email="s@example.com", role="student")
        frame_a = _make_jpeg_data_uri(color=120)
        frame_b = _make_jpeg_data_uri(color=120)  # identical static frame

        # 1) Already registered -> 409 FACE_ALREADY_REGISTERED
        monkeypatch.setattr(
            face_auth_routes,
            "get_attempt_owner",
            lambda aid: {
                "user_id": "s@example.com",
                "account_id": 1,
                "status": "ONGOING",
                "face_registered": True,
            },
        )
        r_dup = client.post("/capture-face", json={"attempt_id": 10, "frame": frame_a}, headers=headers)
        assert r_dup.status_code == 409
        assert r_dup.get_json()["error"]["code"] == "FACE_ALREADY_REGISTERED"

        # Switch owner to unregistered ongoing attempt
        monkeypatch.setattr(
            face_auth_routes,
            "get_attempt_owner",
            lambda aid: {
                "user_id": "s@example.com",
                "account_id": 1,
                "status": "ONGOING",
                "face_registered": False,
            },
        )
        monkeypatch.setattr(Config, "ENABLE_LIVENESS_CHECK", True)
        monkeypatch.setattr(Config, "ENABLE_FACE_IDENTITY", True)
        fake_crop = np.full((128, 128, 3), 120, dtype=np.uint8)
        monkeypatch.setattr(
            face_auth_routes,
            "extract_face",
            lambda img, return_landmarks=True: (fake_crop, 1, None, None),
        )

        # 2) Single frame rejected with 400 LIVENESS_FAILED
        r_single = client.post("/capture-face", json={"attempt_id": 10, "frame": frame_a}, headers=headers)
        assert r_single.status_code == 400
        assert r_single.get_json()["error"]["code"] == "LIVENESS_FAILED"

        # 3) Static identical multi-frame payload rejected with 400 LIVENESS_FAILED
        r_static = client.post(
            "/capture-face",
            json={"attempt_id": 10, "frame": frame_a, "frames": [frame_a, frame_b]},
            headers=headers,
        )
        assert r_static.status_code == 400
        assert r_static.get_json()["error"]["code"] == "LIVENESS_FAILED"

        # 4) Dynamic multi-frame passes liveness; unavailable neural backend reports honest unavailable_lite_mode
        img1 = np.full((128, 128, 3), 90, dtype=np.uint8)
        img2 = np.full((128, 128, 3), 160, dtype=np.uint8)
        dyn_crops = iter([img1, img2])
        monkeypatch.setattr(
            face_auth_routes,
            "extract_face",
            lambda img, return_landmarks=True: (next(dyn_crops), 1, None, None),
        )
        monkeypatch.setattr(face_auth_routes, "is_identity_model_available", lambda: False)
        persisted = {}
        monkeypatch.setattr(
            face_auth_routes,
            "save_face_embedding",
            lambda aid, emb, liveness_verified=False: persisted.update(emb=emb, live=liveness_verified) or True,
        )
        r_lite = client.post(
            "/capture-face",
            json={"attempt_id": 10, "frames": [_make_jpeg_data_uri(img1), _make_jpeg_data_uri(img2)]},
            headers=headers,
        )
        assert r_lite.status_code == 200
        body = r_lite.get_json()
        assert body["identity_tracking"] == "unavailable_lite_mode"
        assert body["liveness"]["passed"] is True
        assert persisted["emb"] == face_auth_mod.LITE_PRESENCE_SENTINEL
        assert persisted["live"] is True
        assert face_auth_mod.is_valid_biometric_embedding(persisted["emb"]) is False

        # 5) No fake HSV histogram fallback in face_auth.get_face_embedding
        with (
            patch.object(face_auth_mod, "_ensure_identity_backend_locked", return_value="none"),
            patch.object(Config, "ENABLE_FACE_IDENTITY", True),
        ):
            assert face_auth_mod.get_face_embedding(img1) is None

    def test_pnp_pitch_estimation_straight_down_up_and_with_yaw(self):
        shape = (480, 640, 3)

        straight = face_mod._estimate_pitch_degrees_pnp(_project_model_points(0, 0, 0), shape)
        assert straight is not None and abs(straight) < 3.0

        down = face_mod._estimate_pitch_degrees_pnp(_project_model_points(28, 0, 0), shape)
        assert down is not None and down > 20.0

        up = face_mod._estimate_pitch_degrees_pnp(_project_model_points(-25, 0, 0), shape)
        assert up is not None and up < -15.0

        # Ensure pitch remains accurate under substantial head yaw
        down_yaw = face_mod._estimate_pitch_degrees_pnp(_project_model_points(28, 25, 0), shape)
        assert down_yaw is not None and down_yaw > 20.0

        up_yaw = face_mod._estimate_pitch_degrees_pnp(_project_model_points(-25, -25, 0), shape)
        assert up_yaw is not None and up_yaw < -15.0

    def test_check_enrollment_liveness_frozen_vs_motion(self):
        crop_a = np.full((128, 128, 3), 100, dtype=np.uint8)
        crop_b = np.full((128, 128, 3), 100, dtype=np.uint8)

        single = face_mod.check_enrollment_liveness([crop_a], [crop_a], [_make_fake_landmarks()])
        assert single["passed"] is False
        assert single["mode"] == "single_frame"

        frozen = face_mod.check_enrollment_liveness(
            [crop_a, crop_b], [crop_a, crop_b], [_make_fake_landmarks(), _make_fake_landmarks()]
        )
        assert frozen["passed"] is False
        assert frozen["motion_detected"] is False

        # Genuine motion + blink
        moved_a = np.full((128, 128, 3), 90, dtype=np.uint8)
        moved_b = np.full((128, 128, 3), 120, dtype=np.uint8)
        cv2.circle(moved_b, (64, 64), 24, (200, 200, 200), -1)
        lm_open = _make_fake_landmarks(nose_shift_x=0.0, eye_open=0.32)
        lm_blink = _make_fake_landmarks(nose_shift_x=0.02, eye_open=0.14)
        live = face_mod.check_enrollment_liveness([moved_a, moved_b], [moved_a, moved_b], [lm_open, lm_blink])
        assert live["passed"] is True
        assert live["blink_detected"] is True
        assert live["motion_detected"] is True

    @pytest.mark.parametrize(
        "frame",
        [
            np.full((120, 160), 128, dtype=np.uint8),       # 2D grayscale
            np.full((120, 160, 1), 128, dtype=np.uint8),    # 3D single-channel
            np.full((120, 160, 4), 128, dtype=np.uint8),    # 4-ch BGRA
        ],
    )
    def test_grayscale_and_bgra_frames_do_not_crash(self, frame, monkeypatch):
        rgb = face_mod._to_rgb(frame)
        assert rgb.shape == (120, 160, 3)

        gray = face_mod._to_gray(frame)
        assert gray.shape == (120, 160)

        hint = face_mod.assess_face_quality(frame)
        assert hint is None or isinstance(hint, str)

        monkeypatch.setattr(face_mod, "_get_thread_mediapipe", lambda: (None, None))
        monkeypatch.setattr(face_mod, "_haar_detect_faces", lambda f: [])
        res = face_mod.analyze_face(frame)
        assert res["faces"] == 0
        assert res["event"] == "NO_FACE"

    def test_face_mismatch_always_includes_non_none_cheating_score(self, monkeypatch):
        store = InMemoryStateStore(ttl_seconds=300, max_entries=50)
        monkeypatch.setattr(ps, "state_store", store)
        aid = 5001
        ref = [1.0, 0.0, 0.0]
        diff = [0.0, 1.0, 0.0]
        frame = np.zeros((120, 160, 3), dtype=np.uint8)
        face_ok = {"faces": 1, "direction": "CENTER", "gaze": "CENTER", "gaze_event": None, "event": None, "face_crop": frame}

        store.update_state(aid, {"identity_warned": True, "last_eval": {"status": None, "warning": "WARNING", "cheating_score": 11}})

        # Case 1: log_event_and_evaluate returns cheating_score (production contract)
        with (
            patch.object(ps, "flush_attempt_telemetry"),
            patch.object(ps, "get_face_embedding", return_value=ref),
            patch.object(ps, "detect_phone", return_value=False),
            patch.object(ps, "analyze_face", return_value=face_ok),
            patch.object(ps, "extract_embedding", return_value=diff),
            patch.object(ps, "log_event_and_evaluate", return_value={"status": "TERMINATED", "warning": None, "cheating_score": 15}),
            patch.object(ps, "evaluate_attempt", return_value={"status": None, "warning": None, "cheating_score": 15}),
            patch.object(ps, "terminate_attempt"),
            patch.object(ps.time, "time") as m_time,
        ):
            r = None
            for i in range(ps.FACE_MISMATCH_CONSECUTIVE):
                m_time.return_value = 100.0 + i * 6.0
                r = ps.process_frame(aid, frame)

            assert r["status"] == "TERMINATED"
            assert r["confirmed_event"] == "FACE_MISMATCH"
            assert r["cheating_score"] == 15

        # Case 2: legacy fake returning None falls back to cached last_eval / evaluate_attempt
        store2 = InMemoryStateStore(ttl_seconds=300, max_entries=50)
        monkeypatch.setattr(ps, "state_store", store2)
        aid2 = 5004
        store2.update_state(aid2, {"identity_warned": True, "last_eval": {"status": None, "warning": "WARNING", "cheating_score": 11}})
        with (
            patch.object(ps, "flush_attempt_telemetry"),
            patch.object(ps, "get_face_embedding", return_value=ref),
            patch.object(ps, "detect_phone", return_value=False),
            patch.object(ps, "analyze_face", return_value=face_ok),
            patch.object(ps, "extract_embedding", return_value=diff),
            patch.object(ps, "log_event_and_evaluate", return_value=None),
            patch.object(ps, "evaluate_attempt", return_value={"status": None, "warning": None, "cheating_score": 11}),
            patch.object(ps, "terminate_attempt"),
            patch.object(ps.time, "time") as m_time,
        ):
            r2 = None
            for i in range(ps.FACE_MISMATCH_CONSECUTIVE):
                m_time.return_value = 100.0 + i * 6.0
                r2 = ps.process_frame(aid2, frame)

            assert r2["status"] == "TERMINATED"
            assert r2["cheating_score"] == 11

    def test_batched_telemetry_flush_first_heartbeat_and_clear(self, monkeypatch):
        store = InMemoryStateStore(ttl_seconds=300, max_entries=50)
        monkeypatch.setattr(ps, "state_store", store)
        aid = 5002
        frame = np.zeros((120, 160, 3), dtype=np.uint8)
        face_ok = {"faces": 1, "direction": "CENTER", "gaze": "CENTER", "gaze_event": None, "event": None, "face_crop": None}

        flush_mock = MagicMock()
        with (
            patch.object(ps, "flush_attempt_telemetry", flush_mock),
            patch.object(ps, "get_face_embedding", return_value=None),
            patch.object(ps, "detect_phone", return_value=False),
            patch.object(ps, "analyze_face", return_value=face_ok),
            patch.object(ps, "evaluate_attempt", return_value={"status": None, "warning": None, "cheating_score": 0}),
            patch.object(ps.time, "time") as m_time,
        ):
            # 1st frame flushes immediately
            m_time.return_value = 1000.0
            ps.process_frame(aid, frame)
            assert flush_mock.call_count == 1
            assert flush_mock.call_args_list[0].kwargs["frame_delta"] == 1

            # Next 2 frames within heartbeat interval buffer without DB write
            m_time.return_value = 1002.0
            ps.process_frame(aid, frame)
            m_time.return_value = 1005.0
            ps.process_frame(aid, frame)
            assert flush_mock.call_count == 1

            # Frame at +HEARTBEAT_INTERVAL_SECONDS flushes buffered delta (2 + 1 = 3)
            m_time.return_value = 1016.0
            ps.process_frame(aid, frame)
            assert flush_mock.call_count == 2
            assert flush_mock.call_args_list[1].kwargs["frame_delta"] == 3

            # Another buffered frame is flushed during clear_attempt_state
            m_time.return_value = 1018.0
            ps.process_frame(aid, frame)
            assert flush_mock.call_count == 2
            ps.clear_attempt_state(aid)
            assert flush_mock.call_count == 3
            assert flush_mock.call_args_list[2].kwargs["frame_delta"] == 1

    def test_blurry_none_live_embedding_rearms_force_identity_recheck(self, monkeypatch):
        store = InMemoryStateStore(ttl_seconds=300, max_entries=50)
        monkeypatch.setattr(ps, "state_store", store)
        aid = 5003
        ref = [1.0, 0.0, 0.0]
        frame = np.zeros((120, 160, 3), dtype=np.uint8)
        face_ok = {"faces": 1, "direction": "CENTER", "gaze": "CENTER", "gaze_event": None, "event": None, "face_crop": frame}

        extract_mock = MagicMock(side_effect=[None, ref])
        with (
            patch.object(ps, "flush_attempt_telemetry"),
            patch.object(ps, "get_face_embedding", return_value=ref),
            patch.object(ps, "detect_phone", return_value=False),
            patch.object(ps, "analyze_face", return_value=face_ok),
            patch.object(ps, "extract_embedding", extract_mock),
            patch.object(ps, "evaluate_attempt", return_value={"status": None, "warning": None, "cheating_score": 0}),
            patch.object(ps.time, "time") as m_time,
        ):
            m_time.return_value = 200.0
            ps.process_frame(aid, frame)
            assert extract_mock.call_count == 1
            assert store.get_state(aid).get("force_identity_recheck") is True

            # Only 0.5s later (well below identity_check_interval), it must re-check immediately
            m_time.return_value = 200.5
            ps.process_frame(aid, frame)
            assert extract_mock.call_count == 2
            assert store.get_state(aid).get("force_identity_recheck") is False


# ==============================================================================
# 6. Admin Endpoints, CSV Formula Injection & Storage
# ==============================================================================
class TestAdminAndStorage:
    @pytest.mark.parametrize(
        "raw,expected",
        [
            ("=cmd", "'=cmd"),
            ("+1", "'+1"),
            ("-1", "'-1"),
            ("@SUM", "'@SUM"),
            ("\t=1", "'\t=1"),
            ("\n=1", "'\n=1"),
            (" =1", "' =1"),
            ("\r=1", "'\r=1"),
            ("clean text", "clean text"),
            (42, 42),
            (None, ""),
        ],
    )
    def test_csv_formula_injection_neutralization(self, raw, expected):
        assert admin_routes._sanitize_csv_cell(raw) == expected

    def test_s3_storage_prefix_and_presign_and_data_uri_passthrough(self):
        frame = np.full((120, 160, 3), 140, dtype=np.uint8)
        s3_client = MagicMock()
        s3_client.generate_presigned_url.return_value = "https://signed.example.com/ev.webp?sig=abc"

        s3_store = S3CompatibleStorage(bucket="proctor-bucket", region="us-east-1", public_base_url="")
        s3_store._client = s3_client

        stored = s3_store.save_snapshot(99, "PHONE_DETECTED", frame)
        assert stored is not None and stored.startswith("s3key:evidence/99/phone_detected_")
        s3_client.put_object.assert_called_once()

        resolved = s3_store.resolve_evidence_url(stored, expires_in=600)
        assert resolved == "https://signed.example.com/ev.webp?sig=abc"
        s3_client.generate_presigned_url.assert_called_once()
        _, kw = s3_client.generate_presigned_url.call_args
        assert kw["Params"]["Bucket"] == "proctor-bucket"
        assert kw["ExpiresIn"] == 600

        data_store = DataUriThumbnailStorage()
        uri = data_store.save_snapshot(99, "PHONE_DETECTED", frame)
        assert uri.startswith("data:image/")
        assert data_store.resolve_evidence_url(uri) == uri

    def test_admin_exam_create_duplicate_and_put_ongoing_guard(self, test_env, monkeypatch):
        client = test_env["client"]
        headers, _ = test_env["auth_headers"](user_id="99", email="admin@example.com", role="admin")

        # Duplicate exam_id on POST -> 409 EXAM_ALREADY_EXISTS
        monkeypatch.setattr(admin_routes, "exam_exists", lambda eid, require_active=False: True)
        r_dup = client.post(
            "/admin/exams",
            json={"exam_id": "ai_exam_1", "title": "Dup", "questions": [{"question": "Q", "options": ["A", "B"], "correct_index": 0}]},
            headers=headers,
        )
        assert r_dup.status_code == 409
        assert r_dup.get_json()["error"]["code"] == "EXAM_ALREADY_EXISTS"

        # Race condition ExamAlreadyExistsError -> 409 EXAM_ALREADY_EXISTS
        monkeypatch.setattr(admin_routes, "exam_exists", lambda eid, require_active=False: False)
        monkeypatch.setattr(
            admin_routes,
            "create_exam_with_questions",
            MagicMock(side_effect=ExamAlreadyExistsError("Already exists")),
        )
        r_race = client.post(
            "/admin/exams",
            json={"exam_id": "race_exam", "title": "Race", "questions": [{"question": "Q", "options": ["A", "B"], "correct_index": 0}]},
            headers=headers,
        )
        assert r_race.status_code == 409
        assert r_race.get_json()["error"]["code"] == "EXAM_ALREADY_EXISTS"

        # PUT with ongoing attempts -> 409 ONGOING_ATTEMPTS unless force=true
        monkeypatch.setattr(admin_routes, "exam_exists", lambda eid, require_active=False: True)
        monkeypatch.setattr(admin_routes, "count_ongoing_attempts_for_exam", lambda eid: 2)
        update_mock = MagicMock(return_value={"exam_id": "ai_exam_1", "title": "Updated", "question_count": 1})
        monkeypatch.setattr(admin_routes, "update_exam_with_questions", update_mock)

        r_blocked = client.put(
            "/admin/exams/ai_exam_1",
            json={"title": "Updated", "questions": [{"question": "Q", "options": ["A", "B"], "correct_index": 0}]},
            headers=headers,
        )
        assert r_blocked.status_code == 409
        assert r_blocked.get_json()["error"]["code"] == "ONGOING_ATTEMPTS"
        update_mock.assert_not_called()

        r_forced = client.put(
            "/admin/exams/ai_exam_1",
            json={"title": "Updated", "force": True, "is_active": True, "questions": [{"question": "Q", "options": ["A", "B"], "correct_index": 0}]},
            headers=headers,
        )
        assert r_forced.status_code == 200
        assert r_forced.get_json()["exam"]["title"] == "Updated"
        update_mock.assert_called_once()

    def test_admin_attempts_total_header_and_review_endpoint(self, test_env, monkeypatch):
        client = test_env["client"]
        headers, _ = test_env["auth_headers"](user_id="99", email="admin@example.com", role="admin")

        monkeypatch.setattr(
            admin_routes,
            "list_attempts_paginated",
            lambda **kw: ([{"id": 1, "status": "FLAGGED", "cheating_score": 8}], 73),
        )
        r_list = client.get("/admin/attempts?limit=25&offset=0&status=FLAGGED", headers=headers)
        assert r_list.status_code == 200
        assert r_list.headers.get("X-Total-Count") == "73"
        assert len(r_list.get_json()) == 1

        monkeypatch.setattr(admin_routes, "flush_pending_frames", lambda aid: 0)
        clear_mock = MagicMock()
        monkeypatch.setattr(admin_routes, "clear_attempt_state", clear_mock)
        review_mock = MagicMock(
            return_value={
                "attempt": {
                    "attempt_id": 12,
                    "status": "COMPLETED",
                    "reviewed_by": "admin@example.com",
                    "review_note": "Cleared glare false positive",
                },
                "events": [],
            }
        )
        monkeypatch.setattr(admin_routes, "review_attempt", review_mock)

        r_rev = client.post(
            "/admin/attempts/12/review",
            json={"status": "COMPLETED", "review_note": "Cleared glare false positive"},
            headers=headers,
        )
        assert r_rev.status_code == 200
        body = r_rev.get_json()
        assert body["attempt"]["status"] == "COMPLETED"
        assert body["attempt"]["review_note"] == "Cleared glare false positive"
        review_mock.assert_called_once_with(
            attempt_id=12,
            new_status="COMPLETED",
            reviewer_email="admin@example.com",
            review_note="Cleared glare false positive",
        )
        clear_mock.assert_called_once_with(12)


# ==============================================================================
# 7. Final Polish Security Hardening & Reliability Tests
# ==============================================================================
class TestFinalPolishSecurityFixes:
    def test_end_exam_blocks_blackout_plus_burst_frame_bypass(self, test_env, monkeypatch):
        client = test_env["client"]
        headers, _ = test_env["auth_headers"](user_id="1", email="s@example.com", role="student")
        started_30m_ago = datetime.now(UTC) - timedelta(minutes=30)

        logged_events = []
        end_calls = []

        monkeypatch.setattr(
            exam_routes,
            "get_exam_metadata",
            lambda eid: {"exam_id": eid, "title": "AI", "duration_seconds": 1800, "is_active": True, "question_count": 1},
        )
        monkeypatch.setattr(ps, "flush_pending_frames", lambda aid: 0)
        monkeypatch.setattr(ps, "clear_attempt_state", lambda aid: None)
        monkeypatch.setattr(
            exam_routes,
            "log_event_and_evaluate",
            lambda evt, aid, **kw: logged_events.append((evt, aid, kw.get("details"))),
        )
        monkeypatch.setattr(
            exam_routes,
            "grade_exam_answers",
            lambda eid, ans: {"correct": 1, "answered": 1, "total": 1, "percentage": 100.0},
        )
        monkeypatch.setattr(exam_routes, "save_submission", lambda *a, **kw: True)
        monkeypatch.setattr(
            exam_routes,
            "end_attempt",
            lambda aid, force_flag=False, flag_reason=None: (
                end_calls.append({"force_flag": force_flag, "flag_reason": flag_reason})
                or {"status": "FLAGGED" if force_flag else "COMPLETED", "reason": flag_reason}
            ),
        )

        # Case A: 120 burst frames pass min_expected, but max_frame_gap_seconds >= 90 flags session
        owner_inter_gap = {
            "user_id": "s@example.com",
            "account_id": 1,
            "exam_id": "ai_exam_1",
            "status": "ONGOING",
            "started_at": started_30m_ago,
            "frames_analyzed": 120,
            "last_frame_at": datetime.now(UTC) - timedelta(seconds=5),
            "max_frame_gap_seconds": 150.0,
            "cheating_score": 0,
            "face_registered": True,
        }
        monkeypatch.setattr(exam_routes, "get_attempt_owner", lambda aid: owner_inter_gap)
        r_gap = client.post("/end-exam", json={"attempt_id": 201, "answers": {}}, headers=headers)
        assert r_gap.status_code == 200
        assert r_gap.get_json()["status"] == "FLAGGED"
        assert logged_events[-1][0] == "LOW_TELEMETRY_COVERAGE"
        assert logged_events[-1][2]["max_gap_seconds"] == 150.0
        assert "blackout gap" in end_calls[-1]["flag_reason"]

        # Case B: max_frame_gap_seconds=10, but tail gap (now - last_frame_at) >= 90 flags session
        logged_events.clear()
        end_calls.clear()
        owner_tail_gap = {
            "user_id": "s@example.com",
            "account_id": 1,
            "exam_id": "ai_exam_1",
            "status": "ONGOING",
            "started_at": started_30m_ago,
            "frames_analyzed": 120,
            "last_frame_at": datetime.now(UTC) - timedelta(seconds=120),
            "max_frame_gap_seconds": 10.0,
            "cheating_score": 0,
            "face_registered": True,
        }
        monkeypatch.setattr(exam_routes, "get_attempt_owner", lambda aid: owner_tail_gap)
        r_tail = client.post("/end-exam", json={"attempt_id": 202, "answers": {}}, headers=headers)
        assert r_tail.status_code == 200
        assert r_tail.get_json()["status"] == "FLAGGED"
        assert logged_events[-1][0] == "LOW_TELEMETRY_COVERAGE"
        assert logged_events[-1][2]["max_gap_seconds"] >= 119.0
        assert "blackout gap" in end_calls[-1]["flag_reason"]

    def test_proctoring_service_tracks_and_flushes_max_frame_gap(self, monkeypatch):
        store = InMemoryStateStore(ttl_seconds=300, max_entries=50)
        monkeypatch.setattr(ps, "state_store", store)
        aid = 6001
        frame = np.zeros((120, 160, 3), dtype=np.uint8)
        face_ok = {"faces": 1, "direction": "CENTER", "gaze": "CENTER", "gaze_event": None, "event": None, "face_crop": None}

        flush_mock = MagicMock()
        with (
            patch.object(ps, "flush_attempt_telemetry", flush_mock),
            patch.object(ps, "get_face_embedding", return_value=None),
            patch.object(ps, "detect_phone", return_value=False),
            patch.object(ps, "analyze_face", return_value=face_ok),
            patch.object(ps, "evaluate_attempt", return_value={"status": None, "warning": None, "cheating_score": 0}),
            patch.object(ps.time, "time") as m_time,
        ):
            m_time.return_value = 100.0
            ps.process_frame(aid, frame)
            assert flush_mock.call_args_list[0].kwargs["max_gap_seconds"] == 0.0

            # Simulate 120s blackout followed by a burst frame
            m_time.return_value = 220.0
            ps.process_frame(aid, frame)
            assert flush_mock.call_args_list[1].kwargs["max_gap_seconds"] == 120.0

            # Subsequent quick frames preserve the high-water max_gap_seconds
            m_time.return_value = 221.0
            ps.process_frame(aid, frame)
            ps.clear_attempt_state(aid)
            assert flush_mock.call_args_list[2].kwargs["max_gap_seconds"] == 120.0

    def test_camera_disconnected_allowed_in_log_event(self, test_env, monkeypatch):
        client = test_env["client"]
        headers, _ = test_env["auth_headers"](user_id="1", email="s@example.com", role="student")
        monkeypatch.setattr(
            fe_routes,
            "get_attempt_owner",
            lambda aid: {
                "user_id": "s@example.com",
                "account_id": 1,
                "exam_id": "ai_exam_1",
                "status": "ONGOING",
                "cheating_score": 0,
            },
        )
        log_mock = MagicMock(
            return_value={
                "found": True,
                "status": None,
                "warning": None,
                "termination_reason": None,
                "cheating_score": 3,
            }
        )
        monkeypatch.setattr(fe_routes, "log_event_and_evaluate", log_mock)

        resp = client.post(
            "/log-event",
            json={"attempt_id": 33, "event": "CAMERA_DISCONNECTED"},
            headers=headers,
        )
        assert resp.status_code == 200
        assert resp.get_json()["cheating_score"] == 3
        log_mock.assert_called_once_with("CAMERA_DISCONNECTED", 33)

    def test_auth_refresh_enforces_and_preserves_auth_time(self, test_env):
        import time as _time

        client = test_env["client"]
        secret = test_env["config"].JWT_SECRET_KEY
        issuer = test_env["config"].JWT_ISSUER
        max_hours = test_env["config"].JWT_MAX_SESSION_HOURS

        # Valid session preserves original auth_time across refresh
        orig_auth_time = int(_time.time()) - 3600
        valid_tok = auth_service.create_access_token(
            "7",
            "bob@example.com",
            "student",
            secret_key=secret,
            expires_minutes=30,
            issuer=issuer,
            auth_time=orig_auth_time,
        )
        r_ok = client.post("/auth/refresh", headers={"Authorization": f"Bearer {valid_tok}"})
        assert r_ok.status_code == 200
        refreshed_claims = auth_service.decode_access_token(r_ok.get_json()["token"], secret_key=secret, issuer=issuer)
        assert refreshed_claims["auth_time"] == orig_auth_time

        # Session exceeding JWT_MAX_SESSION_HOURS is rejected with 401
        stale_auth_time = int(_time.time()) - (max_hours * 3600 + 60)
        stale_tok = auth_service.create_access_token(
            "7",
            "bob@example.com",
            "student",
            secret_key=secret,
            expires_minutes=30,
            issuer=issuer,
            auth_time=stale_auth_time,
        )
        r_expired = client.post("/auth/refresh", headers={"Authorization": f"Bearer {stale_tok}"})
        assert r_expired.status_code == 401
        assert "maximum lifetime" in r_expired.get_json()["error"]["message"]

    def test_is_token_revoked_skips_db_when_healthy_redis_returns_false(self, monkeypatch):
        fake_redis = _FakeRedis()
        redis_store = RedisStateStore(fake_redis, ttl_seconds=300)
        old_store = auth_service._revocation_store
        auth_service.set_revocation_store(redis_store)
        monkeypatch.setattr(Config, "DATABASE_URL", "postgresql://fake/db")

        try:
            db_check = MagicMock(return_value=False)
            with patch("db.users.is_token_revoked_db", db_check):
                assert auth_service.is_token_revoked("healthy-unrevoked-jti") is False
                db_check.assert_not_called()

                redis_store.revoke_token("healthy-revoked-jti", 120)
                assert auth_service.is_token_revoked("healthy-revoked-jti") is True
                db_check.assert_not_called()

            # When Redis errors, fall back to PostgreSQL check
            auth_service.set_revocation_store(RedisStateStore(_FailingRedis(), ttl_seconds=300))
            db_fallback = MagicMock(return_value=True)
            with patch("db.users.is_token_revoked_db", db_fallback):
                assert auth_service.is_token_revoked("fallback-jti") is True
                db_fallback.assert_called_once_with("fallback-jti")
        finally:
            auth_service.set_revocation_store(old_store)

    def test_yolo_transient_failure_retries_after_cooldown(self, monkeypatch):
        import types

        from proctoring import phone as phone_mod

        monkeypatch.setattr(Config, "ENABLE_PHONE_DETECTION", True)
        monkeypatch.setattr(phone_mod, "_model", None)
        monkeypatch.setattr(phone_mod, "_yolo_available", None)
        monkeypatch.setattr(phone_mod, "_yolo_retry_after", 0.0)

        attempts = {"count": 0}

        class _FlakyYOLO:
            def __init__(self, weights):
                attempts["count"] += 1
                if attempts["count"] == 1:
                    raise RuntimeError("transient download timeout")

        fake_ultralytics = types.SimpleNamespace(YOLO=_FlakyYOLO)
        monkeypatch.setitem(sys.modules, "ultralytics", fake_ultralytics)

        clock = {"t": 1000.0}
        monkeypatch.setattr(phone_mod.time, "monotonic", lambda: clock["t"])

        # First call fails transiently and schedules retry
        assert phone_mod._ensure_yolo_locked() is False
        assert attempts["count"] == 1
        assert phone_mod._yolo_retry_after == 1060.0

        # Within cooldown window: does not retry
        clock["t"] = 1030.0
        assert phone_mod._ensure_yolo_locked() is False
        assert attempts["count"] == 1

        # After cooldown window: retries and succeeds
        clock["t"] = 1061.0
        assert phone_mod._ensure_yolo_locked() is True
        assert attempts["count"] == 2

    def test_threshold_30_and_all_webcam_events_capture_snapshots(self):
        assert Config.TERMINATION_SCORE_THRESHOLD == 30
        assert check_termination_reason(29, {}) is None
        reason = check_termination_reason(30, {})
        assert reason is not None and "30/30" in reason

        expected_snapshot_events = {
            "PHONE_DETECTED",
            "MULTIPLE_FACES",
            "IDENTITY_MISMATCH_WARNING",
            "FACE_MISMATCH",
            "NO_FACE",
            "LOOKING_LEFT",
            "LOOKING_RIGHT",
            "LOOKING_DOWN",
            "GAZE_LEFT",
            "GAZE_RIGHT",
        }
        assert expected_snapshot_events.issubset(ps.HIGH_SEVERITY_EVIDENCE_EVENTS)

        frame = np.full((120, 160, 3), 100, dtype=np.uint8)
        ps.state_store.clear_attempt(99901)
        try:
            for event_type in ("LOOKING_LEFT", "LOOKING_RIGHT", "LOOKING_DOWN", "GAZE_LEFT", "GAZE_RIGHT", "NO_FACE"):
                url = ps._capture_evidence(99901, event_type, frame, now=1000.0)
                assert url is not None and url.startswith("data:image/")
        finally:
            ps.state_store.clear_attempt(99901)

    def test_soft_behavioral_events_never_auto_terminate(self):
        soft_counts = {"LOOKING_LEFT": 12, "LOOKING_RIGHT": 6, "GAZE_LEFT": 8, "NO_FACE": 4}
        # Even at 52 total points, soft-only signals flag for human review rather than auto-terminating
        assert check_termination_reason(52, soft_counts, threshold=30) is None
        status, reason = compute_final_status(52, soft_counts, threshold=30)
        assert status == "FLAGGED"
        assert reason is None

        # Even with 1 minor hard event (+3 pts) + 40 soft pts, hard_score=3 < 30 must not auto-terminate
        mixed_counts = {"TAB_SWITCH": 1, "LOOKING_LEFT": 20}
        assert check_termination_reason(43, mixed_counts, threshold=30, hard_score=3) is None
        status_mixed, _ = compute_final_status(43, mixed_counts, threshold=30, hard_score=3)
        assert status_mixed == "FLAGGED"

        # Hard violations reaching threshold (or repeat hard rules) MUST auto-terminate
        hard_reason = check_termination_reason(30, {"TAB_SWITCH": 10}, threshold=30, hard_score=30)
        assert hard_reason is not None and "30/30" in hard_reason
        phone_reason = check_termination_reason(
            10, {"PHONE_DETECTED": Config.PHONE_REPEAT_LIMIT}, threshold=30, hard_score=10
        )
        assert phone_reason is not None and "Phone Detected" in phone_reason

    def test_dwell_time_filters_brief_fidgets_and_hand_scratches(self, monkeypatch):
        aid = 99902
        frame = np.full((120, 160, 3), 90, dtype=np.uint8)
        logged = []

        def fake_log(evt, attempt_id, evidence_url=None, details=None):
            logged.append((evt, details))
            return {"status": None, "warning": None, "cheating_score": len(logged) * 2}

        clock = {"t": 2000.0}
        monkeypatch.setattr(ps.time, "time", lambda: clock["t"])
        monkeypatch.setattr(ps, "flush_attempt_telemetry", lambda *a, **k: None)
        monkeypatch.setattr(ps, "get_face_embedding", lambda *a, **k: None)
        monkeypatch.setattr(ps, "detect_phone", lambda *a, **k: False)
        monkeypatch.setattr(ps, "log_event_and_evaluate", fake_log)
        monkeypatch.setattr(ps, "evaluate_attempt", lambda *a, **k: {"status": None, "warning": None})

        no_face = {"faces": 0, "direction": "NONE", "gaze": "NONE", "gaze_event": None, "event": "NO_FACE", "face_crop": None}
        center = {"faces": 1, "direction": "CENTER", "gaze": "CENTER", "gaze_event": None, "event": None, "face_crop": None}
        look_left = {"faces": 1, "direction": "LEFT", "gaze": "CENTER", "gaze_event": None, "event": "LOOKING_LEFT", "face_crop": None}

        ps.state_store.clear_attempt(aid)
        try:
            # Brief 2.5s hand scratch (NO_FACE for 3 frames over 2.5s < 4.0s dwell) -> ignored!
            monkeypatch.setattr(ps, "analyze_face", lambda *a, **k: no_face)
            for dt in (0.0, 1.2, 2.5):
                clock["t"] = 2000.0 + dt
                ps.process_frame(aid, frame)
            assert logged == []

            # Return to centered face -> resets dwell timer
            monkeypatch.setattr(ps, "analyze_face", lambda *a, **k: center)
            clock["t"] = 2004.5
            ps.process_frame(aid, frame)

            # Brief 1.5s head turn (< 3.0s dwell) -> ignored!
            monkeypatch.setattr(ps, "analyze_face", lambda *a, **k: look_left)
            for dt in (0.0, 1.5):
                clock["t"] = 2010.0 + dt
                ps.process_frame(aid, frame)
            assert logged == []

            # Sustained head turn reaching >= 3.0s dwell -> logged with dwell_seconds & soft_window_count!
            clock["t"] = 2013.5
            ps.process_frame(aid, frame)
            assert len(logged) == 1
            assert logged[0][0] == "LOOKING_LEFT"
            assert logged[0][1]["dwell_seconds"] >= 3.0
            assert logged[0][1]["soft_window_count"] == 1
        finally:
            ps.state_store.clear_attempt(aid)

    def test_ui_active_suppresses_gaze_and_calibrated_bounds_prevent_false_positives(self, monkeypatch):
        aid = 99903
        frame = np.full((120, 160, 3), 90, dtype=np.uint8)
        logged = []

        def fake_log(evt, attempt_id, evidence_url=None, details=None):
            logged.append((evt, details))
            return {"status": None, "warning": None, "cheating_score": len(logged)}

        clock = {"t": 3000.0}
        monkeypatch.setattr(ps.time, "time", lambda: clock["t"])
        monkeypatch.setattr(ps, "flush_attempt_telemetry", lambda *a, **k: None)
        monkeypatch.setattr(ps, "get_face_embedding", lambda *a, **k: None)
        monkeypatch.setattr(ps, "detect_phone", lambda *a, **k: False)
        monkeypatch.setattr(ps, "log_event_and_evaluate", fake_log)
        monkeypatch.setattr(ps, "evaluate_attempt", lambda *a, **k: {"status": None, "warning": None})

        gaze_left = {
            "faces": 1,
            "direction": "CENTER",
            "gaze": "LEFT",
            "gaze_event": "GAZE_LEFT",
            "event": "GAZE_LEFT",
            "face_crop": None,
        }
        monkeypatch.setattr(ps, "analyze_face", lambda *a, **k: gaze_left)

        ps.state_store.clear_attempt(aid)
        try:
            # While student is actively moving mouse/clicking options (ui_active=True), gaze is suppressed
            for dt in (0.0, 2.0, 4.0, 6.5, 9.0):
                clock["t"] = 3000.0 + dt
                ps.process_frame(aid, frame, ui_active=True)
            assert logged == []

            # When idle (ui_active=False) and staring continuously off-screen >= 4.5s -> logged!
            for dt in (0.0, 1.5, 3.0, 5.0):
                clock["t"] = 3020.0 + dt
                ps.process_frame(aid, frame, ui_active=False)
            assert len(logged) == 1
            assert logged[0][0] == "GAZE_LEFT"
            assert logged[0][1]["dwell_seconds"] >= 4.5
        finally:
            ps.state_store.clear_attempt(aid)

        # Calibrated screen-edge gaze bounds prevent flagging normal reading near left edge
        lms = _make_fake_landmarks()
        # Position left/right irises at ratio ~0.22 (would trigger default <0.25 without calibration)
        lms[468].x = lms[33].x + 0.22 * (lms[133].x - lms[33].x)
        lms[473].x = lms[362].x + 0.22 * (lms[263].x - lms[362].x)
        assert face_mod.analyze_eye_gaze(lms)[1] == "GAZE_LEFT"
        assert face_mod.analyze_eye_gaze(lms, calibrated_bounds={"min": 0.22, "max": 0.78}) == ("CENTER", None)

    def test_personal_baseline_and_clamped_ema_adaptation(self):
        # Off-center camera / resting posture (+0.10 yaw) is calibrated out by baseline_yaw
        lms = _make_fake_landmarks(nose_shift_x=0.06)
        lms[234].x = 0.25
        lms[454].x = 0.75
        # Raw offset = (0.60 - 0.50) / 0.50 = 0.20 > 0.17 balanced threshold -> triggers without baseline
        lms[1].x = 0.60
        assert face_mod.analyze_head_direction(lms, baseline_yaw=0.0)[1] == "LOOKING_LEFT"
        assert face_mod.analyze_head_direction(lms, baseline_yaw=0.10) == ("CENTER", None)

        # EMA updates smoothly during clean frames and stays clamped to safe anatomical bounds
        aid = 99904
        ps.state_store.clear_attempt(aid)
        try:
            ps.set_attempt_baseline(aid, {"yaw": 0.0, "pitch_ratio": 0.48, "pitch_deg": 0.0})
            for _ in range(200):
                ps._update_baseline_ema(aid, {"yaw_offset": 0.45, "pitch_ratio": 0.75, "pitch_deg": 35.0})
            adapted = ps.get_attempt_baseline(aid)
            assert adapted["yaw"] <= face_mod.BASELINE_YAW_CLAMP
            assert adapted["pitch_ratio"] <= face_mod.BASELINE_PITCH_RATIO_MAX
            assert adapted["pitch_deg"] <= face_mod.BASELINE_PITCH_DEG_CLAMP
        finally:
            ps.state_store.clear_attempt(aid)



