"""Phase 5 tests: LTI 1.3 OIDC Login, RS256/JWKS Verification, Tool JWKS, and AGS Grade Passback."""

import base64
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

from app import create_app
from config import Config
from db.connection import db_cursor, init_db_pool
from db.migrate import init_db_schema
from services import auth_service, lti_service
from services import proctoring_service as ps
from services.rate_limiter import limiter
from services.state_store import InMemoryStateStore

TEST_JWT_SECRET = "phase5-test-jwt-secret-key-at-least-32-chars!"
TEST_JWT_ISSUER = "secureexam-api"


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _generate_rsa_keypair_and_jwk(kid: str = "platform-key-1"):
    priv = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pub_nums = priv.public_key().public_numbers()
    n_bytes = pub_nums.n.to_bytes((pub_nums.n.bit_length() + 7) // 8, "big")
    e_bytes = pub_nums.e.to_bytes((pub_nums.e.bit_length() + 7) // 8, "big")
    jwk = {
        "kty": "RSA",
        "use": "sig",
        "alg": "RS256",
        "kid": kid,
        "n": _b64url(n_bytes),
        "e": _b64url(e_bytes),
    }
    pem = priv.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode("utf-8")
    return priv, jwk, pem


class _FakeHttpResponse:
    def __init__(self, status=200, body=b"{}"):
        self.status = status
        self._body = body if isinstance(body, bytes) else json.dumps(body).encode("utf-8")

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
    lti_service.clear_jwks_cache()
    lti_service._reset_ephemeral_keypair()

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
        lti_service.clear_jwks_cache()
        lti_service._reset_ephemeral_keypair()
        limiter.reset()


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
    lti_service.clear_jwks_cache()
    lti_service._reset_ephemeral_keypair()

    class _DbCfg(Config):
        TESTING = True
        JWT_SECRET_KEY = TEST_JWT_SECRET
        JWT_ISSUER = TEST_JWT_ISSUER
        SEED_DEMO_USERS = False
        AUTO_INIT_SCHEMA = False
        FRONTEND_BASE_URL = "http://localhost:5173"

    init_db_pool(database_url=Config.DATABASE_URL)
    init_db_schema()
    app = create_app(_DbCfg)
    client = app.test_client()

    created_platform_ids = []
    created_attempt_ids = []
    created_user_emails = []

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
            "platform_ids": created_platform_ids,
            "attempt_ids": created_attempt_ids,
            "user_emails": created_user_emails,
        }
    finally:
        try:
            with db_cursor(commit=True) as cur:
                if created_attempt_ids:
                    cur.execute(
                        "DELETE FROM exam_attempts WHERE id = ANY(%s)",
                        (created_attempt_ids,),
                    )
                if created_platform_ids:
                    cur.execute(
                        "DELETE FROM lti_platforms WHERE id = ANY(%s)",
                        (created_platform_ids,),
                    )
                if created_user_emails:
                    cur.execute(
                        "DELETE FROM users WHERE email = ANY(%s)",
                        (created_user_emails,),
                    )
        except Exception:
            pass
        auth_service.set_revocation_store(old_rev)
        lti_service.clear_jwks_cache()
        lti_service._reset_ephemeral_keypair()
        limiter.reset()


def _build_id_token(
    private_key,
    kid: str,
    issuer: str,
    client_id: str,
    deployment_id: str,
    nonce: str,
    sub: str = "lms-user-42",
    email: str = "learner42@university.edu",
    roles=None,
    custom=None,
    ags_lineitem_url: str = "https://lms.example.test/api/lti/courses/10/line_items/55",
    exp_offset: int = 300,
    message_type: str = "LtiResourceLinkRequest",
    version: str = "1.3.0",
):
    now = int(time.time())
    payload = {
        "iss": issuer,
        "sub": sub,
        "aud": client_id,
        "iat": now,
        "exp": now + exp_offset,
        "nonce": nonce,
        "email": email,
        lti_service.LTI_MESSAGE_TYPE_CLAIM: message_type,
        lti_service.LTI_VERSION_CLAIM: version,
        lti_service.LTI_DEPLOYMENT_ID_CLAIM: deployment_id,
        lti_service.LTI_ROLES_CLAIM: (
            roles
            if roles is not None
            else ["http://purl.imsglobal.org/vocab/lis/v2/membership#Learner"]
        ),
        lti_service.LTI_RESOURCE_LINK_CLAIM: {"id": "rl-101", "title": "Midterm Quiz"},
    }
    if custom is not None:
        payload[lti_service.LTI_CUSTOM_CLAIM] = custom
    if ags_lineitem_url is not None:
        payload[lti_service.LTI_AGS_ENDPOINT_CLAIM] = {
            "scope": [lti_service.LTI_AGS_SCORE_SCOPE],
            "lineitem": ags_lineitem_url,
        }
    tok = jwt.encode(payload, private_key, algorithm="RS256", headers={"kid": kid})
    return tok.decode("utf-8") if isinstance(tok, bytes) else tok


class TestLtiToolJwksUnit:
    def test_jwks_endpoint_returns_valid_rfc7517_rsa_key(self, unit_client):
        res = unit_client["client"].get("/lti/jwks")
        assert res.status_code == 200
        assert res.headers.get("Cache-Control") == "public, max-age=300"
        body = res.get_json()
        assert "keys" in body and len(body["keys"]) == 1
        jwk = body["keys"][0]
        assert jwk["kty"] == "RSA"
        assert jwk["use"] == "sig"
        assert jwk["alg"] == "RS256"
        assert jwk["kid"]
        assert jwk["n"] and "=" not in jwk["n"]
        assert jwk["e"] and "=" not in jwk["e"]

        # Verify a JWT signed with the tool private key using the public JWK from /lti/jwks
        priv_key, kid, _ = lti_service.get_tool_private_key_and_kid()
        signed = jwt.encode(
            {"iss": "client-1", "sub": "client-1", "aud": "https://lms.test/token", "exp": int(time.time()) + 60},
            priv_key,
            algorithm="RS256",
            headers={"kid": kid},
        )
        pub_key = jwt.algorithms.RSAAlgorithm.from_jwk(json.dumps(jwk))
        decoded = jwt.decode(signed, pub_key, algorithms=["RS256"], audience="https://lms.test/token")
        assert decoded["iss"] == "client-1"

    def test_configured_private_key_pem_and_kid(self, monkeypatch):
        _, _, pem = _generate_rsa_keypair_and_jwk("custom-kid")
        monkeypatch.setattr(Config, "LTI_TOOL_PRIVATE_KEY_PEM", pem)
        monkeypatch.setattr(Config, "LTI_TOOL_KEY_ID", "tool-key-2026")
        lti_service._reset_ephemeral_keypair()

        jwks = lti_service.get_tool_jwks()
        assert jwks["keys"][0]["kid"] == "tool-key-2026"

        app = create_app(Config)
        res = app.test_client().get("/lti/jwks")
        assert res.status_code == 200
        assert res.get_json()["keys"][0]["kid"] == "tool-key-2026"


class TestLtiAdminAndOidcFlowIntegration:
    def test_admin_lti_crud_and_role_protection(self, db_env):
        client = db_env["client"]
        student_headers = db_env["headers"](user_id="10", email="student@example.com", role="student")
        admin_headers = db_env["headers"]()

        # Student cannot access admin LTI routes
        assert client.get("/admin/lti/platforms", headers=student_headers).status_code == 403
        assert client.get("/admin/lti/launches", headers=student_headers).status_code == 403

        # Register a platform
        payload = {
            "name": "Canvas Test LMS",
            "issuer": f"https://canvas-{int(time.time() * 1000)}.example.test",
            "client_id": "canvas-client-100",
            "deployment_id": "dep-1",
            "auth_login_url": "https://canvas.example.test/api/lti/authorize_redirect",
            "auth_token_url": "https://canvas.example.test/login/oauth2/token",
            "jwks_url": "https://canvas.example.test/api/lti/security/jwks",
            "default_exam_id": "ai_exam_1",
        }
        create_res = client.post("/admin/lti/platforms", headers=admin_headers, json=payload)
        assert create_res.status_code == 201
        created = create_res.get_json()["platform"]
        db_env["platform_ids"].append(created["id"])
        assert created["name"] == "Canvas Test LMS"

        # Duplicate (issuer, client_id, deployment_id) rejected cleanly
        dup_res = client.post("/admin/lti/platforms", headers=admin_headers, json=payload)
        assert dup_res.status_code == 400

        # List platforms returns tool_urls
        list_res = client.get("/admin/lti/platforms", headers=admin_headers)
        assert list_res.status_code == 200
        list_body = list_res.get_json()
        assert any(p["id"] == created["id"] for p in list_body["platforms"])
        assert list_body["tool_urls"]["login_url"].endswith("/lti/login")
        assert list_body["tool_urls"]["launch_url"].endswith("/lti/launch")
        assert list_body["tool_urls"]["jwks_url"].endswith("/lti/jwks")

        # Delete platform
        del_res = client.delete(f"/admin/lti/platforms/{created['id']}", headers=admin_headers)
        assert del_res.status_code == 200
        assert del_res.get_json()["status"] == "DELETED"
        db_env["platform_ids"].remove(created["id"])

        assert client.delete(f"/admin/lti/platforms/{created['id']}", headers=admin_headers).status_code == 404

    def test_oidc_login_and_full_launch_security_and_sso(self, db_env, monkeypatch):
        client = db_env["client"]
        admin_headers = db_env["headers"]()
        plat_priv, plat_jwk, _ = _generate_rsa_keypair_and_jwk("moodle-key-1")
        other_priv, _, _ = _generate_rsa_keypair_and_jwk("attacker-key")

        unique_suffix = str(int(time.time() * 1000))
        issuer = f"https://moodle-{unique_suffix}.example.test"
        client_id = f"moodle-client-{unique_suffix}"
        deployment_id = "dep-moodle-1"
        jwks_url = f"{issuer}/mod/lti/certs.php"

        create_res = client.post(
            "/admin/lti/platforms",
            headers=admin_headers,
            json={
                "name": "Moodle Dev",
                "issuer": issuer,
                "client_id": client_id,
                "deployment_id": deployment_id,
                "auth_login_url": f"{issuer}/mod/lti/auth.php",
                "auth_token_url": f"{issuer}/mod/lti/token.php",
                "jwks_url": jwks_url,
                "default_exam_id": "ai_exam_1",
            },
        )
        assert create_res.status_code == 201
        platform = create_res.get_json()["platform"]
        db_env["platform_ids"].append(platform["id"])

        # Mock platform JWKS endpoint
        def _fake_urlopen(req, timeout=5):
            url = req.full_url if hasattr(req, "full_url") else str(req)
            if url == jwks_url:
                return _FakeHttpResponse(200, {"keys": [plat_jwk]})
            raise AssertionError(f"Unexpected outbound HTTP URL: {url}")

        monkeypatch.setattr(urllib.request, "urlopen", _fake_urlopen)

        # Step 1a: OIDC Login via GET -> 302 redirect
        login_302 = client.get(
            "/lti/login",
            query_string={
                "iss": issuer,
                "login_hint": "user-hint-99",
                "target_link_uri": "http://localhost/lti/launch",
                "client_id": client_id,
                "lti_deployment_id": deployment_id,
                "lti_message_hint": "msg-hint-1",
            },
        )
        assert login_302.status_code == 302
        location = login_302.headers["Location"]
        parsed_loc = urllib.parse.urlparse(location)
        qs = urllib.parse.parse_qs(parsed_loc.query)
        assert qs["scope"] == ["openid"]
        assert qs["response_type"] == ["id_token"]
        assert qs["response_mode"] == ["form_post"]
        assert qs["prompt"] == ["none"]
        assert qs["client_id"] == [client_id]
        assert qs["login_hint"] == ["user-hint-99"]
        assert qs["lti_message_hint"] == ["msg-hint-1"]
        assert qs["state"][0] and qs["nonce"][0]

        # Step 1b: OIDC Login via POST with Accept: application/json
        login_json_res = client.post(
            "/lti/login",
            data={
                "iss": issuer,
                "login_hint": "learner-hint-1",
                "target_link_uri": "http://localhost/lti/launch",
                "client_id": client_id,
            },
            headers={"Accept": "application/json"},
        )
        assert login_json_res.status_code == 200
        login_data = login_json_res.get_json()
        state = login_data["state"]
        nonce = login_data["nonce"]

        # Reject missing state with 400
        missing_state_res = client.post("/lti/launch", data={"id_token": "abc"}, headers={"Accept": "application/json"})
        assert missing_state_res.status_code == 400

        # Reject invalid RS256 signature (consumes that state)
        bad_sig_token = _build_id_token(
            other_priv,
            "moodle-key-1",
            issuer,
            client_id,
            deployment_id,
            nonce,
        )
        bad_sig_res = client.post(
            "/lti/launch",
            data={"state": state, "id_token": bad_sig_token},
            headers={"Accept": "application/json"},
        )
        assert bad_sig_res.status_code == 401

        # Replaying the same state is rejected with 400
        replay_state_res = client.post(
            "/lti/launch",
            data={"state": state, "id_token": bad_sig_token},
            headers={"Accept": "application/json"},
        )
        assert replay_state_res.status_code == 400

        # Fresh OIDC login for valid student launch (browser 302 redirect)
        login_2 = client.get(
            "/lti/login",
            query_string={
                "iss": issuer,
                "login_hint": "learner-hint-2",
                "target_link_uri": "http://localhost/lti/launch",
                "format": "json",
            },
        ).get_json()
        student_email = f"sso_learner_{unique_suffix}@university.edu"
        db_env["user_emails"].append(student_email)

        valid_id_token = _build_id_token(
            plat_priv,
            "moodle-key-1",
            issuer,
            client_id,
            deployment_id,
            login_2["nonce"],
            sub=f"sub-{unique_suffix}",
            email=student_email,
        )
        launch_302 = client.post(
            "/lti/launch",
            data={"state": login_2["state"], "id_token": valid_id_token},
        )
        assert launch_302.status_code == 302
        cb_url = launch_302.headers["Location"]
        assert cb_url.startswith("http://localhost:5173/lti/callback#")
        frag_params = urllib.parse.parse_qs(urllib.parse.urlparse(cb_url).fragment)
        assert frag_params["email"] == [student_email]
        assert frag_params["role"] == ["student"]
        assert frag_params["exam_id"] == ["ai_exam_1"]
        attempt_id = int(frag_params["attempt_id"][0])
        db_env["attempt_ids"].append(attempt_id)

        # Verify minted SecureExam JWT works on protected routes
        jwt_claims = auth_service.decode_access_token(
            frag_params["token"][0],
            secret_key=TEST_JWT_SECRET,
            issuer=TEST_JWT_ISSUER,
        )
        assert jwt_claims["email"] == student_email
        assert jwt_claims["role"] == "student"

        # Verify SSO user has an unguessable password hash and cannot login with empty password
        assert client.post("/auth/login", json={"email": student_email, "password": ""}).status_code == 400

        # Verify nonce replay rejection: get a fresh state, but send the already-used nonce
        login_3 = client.get(
            "/lti/login",
            query_string={
                "iss": issuer,
                "login_hint": "learner-hint-3",
                "target_link_uri": "http://localhost/lti/launch",
                "format": "json",
            },
        ).get_json()
        replayed_nonce_token = _build_id_token(
            plat_priv,
            "moodle-key-1",
            issuer,
            client_id,
            deployment_id,
            login_2["nonce"],  # Already consumed!
            sub=f"sub-{unique_suffix}",
            email=student_email,
        )
        nonce_replay_res = client.post(
            "/lti/launch",
            data={"state": login_3["state"], "id_token": replayed_nonce_token},
            headers={"Accept": "application/json"},
        )
        assert nonce_replay_res.status_code == 401

        # Verify Instructor role maps to admin without creating an attempt
        login_inst = client.get(
            "/lti/login",
            query_string={
                "iss": issuer,
                "login_hint": "prof-1",
                "target_link_uri": "http://localhost/lti/launch",
                "format": "json",
            },
        ).get_json()
        inst_email = f"instructor_{unique_suffix}@university.edu"
        db_env["user_emails"].append(inst_email)
        inst_token = _build_id_token(
            plat_priv,
            "moodle-key-1",
            issuer,
            client_id,
            deployment_id,
            login_inst["nonce"],
            sub=f"inst-{unique_suffix}",
            email=inst_email,
            roles=["http://purl.imsglobal.org/vocab/lis/v2/membership#Instructor"],
            ags_lineitem_url=None,
        )
        inst_res = client.post(
            "/lti/launch",
            data={"state": login_inst["state"], "id_token": inst_token},
            headers={"Accept": "application/json"},
        )
        assert inst_res.status_code == 200
        inst_body = inst_res.get_json()
        assert inst_body["role"] == "admin"
        assert inst_body["attempt_id"] is None


class TestLtiAgsGradePassbackIntegration:
    def test_end_exam_triggers_ags_passback_and_manual_retry_handles_failures(self, db_env, monkeypatch):
        client = db_env["client"]
        admin_headers = db_env["headers"]()
        plat_priv, plat_jwk, _ = _generate_rsa_keypair_and_jwk("canvas-key-1")

        unique_suffix = str(int(time.time() * 1000))
        issuer = f"https://canvas-{unique_suffix}.example.test"
        client_id = f"canvas-cid-{unique_suffix}"
        deployment_id = "dep-canvas-1"
        jwks_url = f"{issuer}/api/lti/security/jwks"
        token_url = f"{issuer}/login/oauth2/token"
        lineitem_url = f"{issuer}/api/lti/courses/7/line_items/99"

        create_res = client.post(
            "/admin/lti/platforms",
            headers=admin_headers,
            json={
                "name": "Canvas AGS Test",
                "issuer": issuer,
                "client_id": client_id,
                "deployment_id": deployment_id,
                "auth_login_url": f"{issuer}/api/lti/authorize_redirect",
                "auth_token_url": token_url,
                "jwks_url": jwks_url,
                "default_exam_id": "ai_exam_1",
            },
        )
        assert create_res.status_code == 201
        platform = create_res.get_json()["platform"]
        db_env["platform_ids"].append(platform["id"])

        outbound_calls = []
        fail_score_post = {"enabled": False}

        def _fake_urlopen(req, timeout=5):
            url = req.full_url if hasattr(req, "full_url") else str(req)
            if url == jwks_url:
                return _FakeHttpResponse(200, {"keys": [plat_jwk]})
            if url == token_url:
                raw_form = req.data.decode("utf-8") if isinstance(req.data, bytes) else str(req.data)
                form = urllib.parse.parse_qs(raw_form)
                outbound_calls.append({"type": "token", "url": url, "form": form})
                return _FakeHttpResponse(200, {"access_token": "lms-ags-access-token-123"})
            if url == f"{lineitem_url}/scores":
                body = json.loads(req.data.decode("utf-8"))
                headers = {k.lower(): v for k, v in req.header_items()}
                outbound_calls.append({"type": "score", "url": url, "body": body, "headers": headers})
                if fail_score_post["enabled"]:
                    raise urllib.error.HTTPError(url, 502, "LMS Bad Gateway", {}, None)
                return _FakeHttpResponse(200, {"result": "ok"})
            raise AssertionError(f"Unexpected URL: {url}")

        monkeypatch.setattr(urllib.request, "urlopen", _fake_urlopen)

        # Perform OIDC login + launch
        login_res = client.get(
            "/lti/login",
            query_string={
                "iss": issuer,
                "login_hint": "ags-student-1",
                "target_link_uri": "http://localhost/lti/launch",
                "format": "json",
            },
        ).get_json()
        student_email = f"ags_student_{unique_suffix}@university.edu"
        db_env["user_emails"].append(student_email)
        lms_sub = f"ags-sub-{unique_suffix}"

        id_token = _build_id_token(
            plat_priv,
            "canvas-key-1",
            issuer,
            client_id,
            deployment_id,
            login_res["nonce"],
            sub=lms_sub,
            email=student_email,
            ags_lineitem_url=lineitem_url,
        )
        launch_res = client.post(
            "/lti/launch",
            data={"state": login_res["state"], "id_token": id_token},
            headers={"Accept": "application/json"},
        )
        assert launch_res.status_code == 200
        launch_data = launch_res.get_json()
        attempt_id = launch_data["attempt_id"]
        launch_id = launch_data["launch_id"]
        db_env["attempt_ids"].append(attempt_id)
        student_headers = {"Authorization": f"Bearer {launch_data['token']}"}

        # Submit /end-exam as the LTI student -> triggers AGS grade passback automatically
        end_res = client.post(
            "/end-exam",
            headers=student_headers,
            json={"attempt_id": attempt_id, "answers": {"0": 0}},
        )
        assert end_res.status_code == 200

        # Verify OAuth2 client_credentials assertion JWT against /lti/jwks
        token_calls = [c for c in outbound_calls if c["type"] == "token"]
        score_calls = [c for c in outbound_calls if c["type"] == "score"]
        assert len(token_calls) == 1
        assert token_calls[0]["form"]["grant_type"] == ["client_credentials"]
        assert token_calls[0]["form"]["client_assertion_type"] == [lti_service.OAUTH_CLIENT_ASSERTION_TYPE]
        assert token_calls[0]["form"]["scope"] == [lti_service.LTI_AGS_SCORE_SCOPE]

        assertion_jwt = token_calls[0]["form"]["client_assertion"][0]
        tool_jwks = client.get("/lti/jwks").get_json()
        tool_pub = jwt.algorithms.RSAAlgorithm.from_jwk(json.dumps(tool_jwks["keys"][0]))
        assertion_claims = jwt.decode(
            assertion_jwt,
            tool_pub,
            algorithms=["RS256"],
            audience=token_url,
            issuer=client_id,
        )
        assert assertion_claims["sub"] == client_id

        assert len(score_calls) == 1
        assert score_calls[0]["headers"]["authorization"] == "Bearer lms-ags-access-token-123"
        assert score_calls[0]["headers"]["content-type"] == "application/vnd.ims.lis.v1.score+json"
        score_body = score_calls[0]["body"]
        assert score_body["userId"] == lms_sub
        assert score_body["activityProgress"] == "Completed"
        assert score_body["gradingProgress"] == "FullyGraded"
        assert "SecureExam proctoring status:" in score_body["comment"]

        # Verify launch record shows grade_sync_status == 'synced'
        launches_res = client.get("/admin/lti/launches", headers=admin_headers)
        assert launches_res.status_code == 200
        launch_row = next(item for item in launches_res.get_json()["launches"] if item["id"] == launch_id)
        assert launch_row["grade_sync_status"] == "synced"
        assert launch_row["grade_synced_at"] is not None

        # Verify manual grading hook triggers AGS sync and updates grade_sync_status
        manual_grade_res = client.post(
            f"/admin/attempts/{attempt_id}/grade",
            headers=admin_headers,
            json={"grades": {"0": {"earned_points": 1, "feedback": "Verified"}}},
        )
        assert manual_grade_res.status_code == 200
        assert len([c for c in outbound_calls if c["type"] == "score"]) == 2

        # Simulate AGS failure on manual retry -> updates status to 'failed' without crashing
        fail_score_post["enabled"] = True
        retry_fail_res = client.post(
            f"/admin/lti/launches/{launch_id}/sync-grade",
            headers=admin_headers,
        )
        assert retry_fail_res.status_code == 200
        retry_body = retry_fail_res.get_json()
        assert retry_body["sync_result"]["status"] == "failed"
        assert retry_body["launch"]["grade_sync_status"] == "failed"
        assert "502" in retry_body["launch"]["grade_sync_error"]
