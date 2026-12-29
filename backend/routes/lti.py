"""Phase 5 routes: LTI 1.3 Tool JWKS, OIDC Login, Launch Callback & Admin Management."""

import logging

from flask import Blueprint, jsonify, redirect, request, url_for
from services.auth_service import require_auth, require_role
from services.lti_service import (
    LtiAttemptError,
    LtiExamNotFoundError,
    LtiPlatformNotFoundError,
    LtiStateError,
    LtiTokenError,
    build_frontend_callback_url,
    complete_lti_launch,
    create_lti_platform,
    delete_lti_platform,
    get_lti_launch_for_sync,
    get_tool_jwks,
    initiate_oidc_login,
    list_lti_launches,
    list_lti_platforms,
    sync_lti_grade,
)

from routes import api_error

logger = logging.getLogger(__name__)

lti_bp = Blueprint("lti", __name__)


def _wants_json_response() -> bool:
    if (request.args.get("format") or "").strip().lower() == "json":
        return True
    accept = (request.headers.get("Accept") or "").lower()
    return "application/json" in accept


def _extract_param(data: dict, name: str):
    if name in request.args and str(request.args.get(name)).strip() != "":
        return request.args.get(name)
    if name in request.form and str(request.form.get(name)).strip() != "":
        return request.form.get(name)
    if isinstance(data, dict) and data.get(name) is not None:
        return data.get(name)
    return None


# =============================================================================
# Public LTI 1.3 Tool Endpoints
# =============================================================================


@lti_bp.route("/lti/jwks", methods=["GET"])
def lti_jwks():
    resp = jsonify(get_tool_jwks())
    resp.headers["Cache-Control"] = "public, max-age=300"
    return resp


@lti_bp.route("/lti/login", methods=["GET", "POST"])
def lti_login():
    json_body = request.get_json(silent=True) or {}
    iss = _extract_param(json_body, "iss")
    login_hint = _extract_param(json_body, "login_hint")
    target_link_uri = _extract_param(json_body, "target_link_uri")
    client_id = _extract_param(json_body, "client_id")
    lti_deployment_id = _extract_param(json_body, "lti_deployment_id")
    lti_message_hint = _extract_param(json_body, "lti_message_hint")
    fmt_param = _extract_param(json_body, "format")

    launch_redirect_uri = url_for("lti.lti_launch", _external=True)

    try:
        result = initiate_oidc_login(
            iss=iss,
            login_hint=login_hint,
            target_link_uri=target_link_uri,
            launch_redirect_uri=launch_redirect_uri,
            client_id=client_id,
            lti_deployment_id=lti_deployment_id,
            lti_message_hint=lti_message_hint,
        )
    except ValueError as exc:
        return api_error(400, "VALIDATION_ERROR", str(exc))
    except LtiPlatformNotFoundError as exc:
        return api_error(404, "PLATFORM_NOT_FOUND", str(exc))

    wants_json = _wants_json_response() or (
        isinstance(fmt_param, str) and fmt_param.strip().lower() == "json"
    )
    if wants_json:
        return jsonify({
            "redirect_url": result["redirect_url"],
            "state": result["state"],
            "nonce": result["nonce"],
        })

    return redirect(result["redirect_url"], code=302)


@lti_bp.route("/lti/launch", methods=["POST"])
def lti_launch():
    json_body = request.get_json(silent=True) or {}
    id_token = _extract_param(json_body, "id_token")
    state = _extract_param(json_body, "state")

    if not state or not str(state).strip():
        return api_error(400, "INVALID_STATE", "Missing LTI state parameter")
    if not id_token or not str(id_token).strip():
        return api_error(400, "VALIDATION_ERROR", "Missing id_token parameter")

    try:
        launch_result = complete_lti_launch(id_token=str(id_token), state=str(state))
    except LtiStateError as exc:
        return api_error(400, "INVALID_STATE", str(exc))
    except LtiTokenError as exc:
        return api_error(401, "INVALID_ID_TOKEN", str(exc))
    except LtiPlatformNotFoundError as exc:
        return api_error(404, "PLATFORM_NOT_FOUND", str(exc))
    except LtiExamNotFoundError as exc:
        return api_error(404, "EXAM_NOT_FOUND", str(exc))
    except LtiAttemptError as exc:
        return api_error(403, "LTI_LAUNCH_FORBIDDEN", str(exc))

    if _wants_json_response():
        return jsonify(launch_result), 200

    return redirect(build_frontend_callback_url(launch_result), code=302)


# =============================================================================
# Admin LTI Management Endpoints
# =============================================================================


@lti_bp.route("/admin/lti/platforms", methods=["GET"])
@require_auth
@require_role("admin")
def admin_list_lti_platforms():
    base = request.url_root.rstrip("/")
    return jsonify({
        "platforms": list_lti_platforms(),
        "tool_urls": {
            "login_url": f"{base}/lti/login",
            "launch_url": f"{base}/lti/launch",
            "jwks_url": f"{base}/lti/jwks",
        },
    })


@lti_bp.route("/admin/lti/platforms", methods=["POST"])
@require_auth
@require_role("admin")
def admin_create_lti_platform():
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return api_error(400, "VALIDATION_ERROR", "Request body must be a JSON object")

    try:
        created = create_lti_platform(
            name=body.get("name"),
            issuer=body.get("issuer"),
            client_id=body.get("client_id"),
            deployment_id=body.get("deployment_id"),
            auth_login_url=body.get("auth_login_url"),
            auth_token_url=body.get("auth_token_url"),
            jwks_url=body.get("jwks_url"),
            default_exam_id=body.get("default_exam_id"),
            is_active=bool(body.get("is_active", True)),
        )
    except ValueError as exc:
        return api_error(400, "VALIDATION_ERROR", str(exc))

    return jsonify({"platform": created}), 201


@lti_bp.route("/admin/lti/platforms/<int:platform_id>", methods=["DELETE"])
@require_auth
@require_role("admin")
def admin_delete_lti_platform(platform_id):
    deleted = delete_lti_platform(platform_id)
    if not deleted:
        return api_error(404, "NOT_FOUND", "LTI platform not found")
    return jsonify({"status": "DELETED", "platform_id": platform_id})


@lti_bp.route("/admin/lti/launches", methods=["GET"])
@require_auth
@require_role("admin")
def admin_list_lti_launches():
    limit_raw = request.args.get("limit", "50")
    try:
        limit = int(limit_raw)
    except (TypeError, ValueError):
        return api_error(400, "BAD_REQUEST", "limit must be an integer")
    if limit < 1:
        return api_error(400, "BAD_REQUEST", "limit must be >= 1")

    return jsonify({"launches": list_lti_launches(limit=min(limit, 200))})


@lti_bp.route("/admin/lti/launches/<int:launch_id>/sync-grade", methods=["POST"])
@require_auth
@require_role("admin")
def admin_sync_lti_launch_grade(launch_id):
    launch_ctx = get_lti_launch_for_sync(launch_id)
    if launch_ctx is None:
        return api_error(404, "NOT_FOUND", "LTI launch not found")
    if not launch_ctx.get("ags_lineitem_url"):
        return api_error(400, "VALIDATION_ERROR", "This LTI launch does not include an AGS lineitem URL")
    if launch_ctx.get("attempt_id") is None:
        return api_error(400, "VALIDATION_ERROR", "This LTI launch is not linked to a student exam attempt")
    if not launch_ctx.get("has_submission"):
        return api_error(400, "VALIDATION_ERROR", "No graded submission exists yet for this attempt")

    sync_result = sync_lti_grade(
        attempt_id=launch_ctx["attempt_id"],
        score_given=launch_ctx["score_given"],
        score_maximum=launch_ctx["score_maximum"],
        proctoring_status=launch_ctx["attempt_status"],
        grading_status=launch_ctx["grading_status"],
        launch_id=launch_id,
    )
    refreshed = next((item for item in list_lti_launches(limit=200) if item["id"] == launch_id), None)
    return jsonify({
        "sync_result": sync_result,
        "launch": refreshed,
    })
