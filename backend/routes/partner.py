"""Phase 4 routes: Admin Partner Management, Partner REST API, Shareable Reports & Embeddable JS SDK."""

import logging
import os

from flask import Blueprint, Response, g, jsonify, request
from services.auth_service import require_auth, require_role
from services.exam_service import exam_exists
from services.partner_service import (
    DEFAULT_REPORT_EXPIRY_DAYS,
    MAX_REPORT_EXPIRY_DAYS,
    PartnerAuthError,
    build_sanitized_report,
    create_partner,
    create_partner_session,
    create_shared_report_token,
    deactivate_partner,
    get_attempt_partner_context,
    list_partner_deliveries,
    list_partners,
    require_partner_key,
    verify_shared_report_token,
)
from services.rate_limiter import rate_limit

from routes import api_error

logger = logging.getLogger(__name__)

partner_bp = Blueprint("partner", __name__)

_STATIC_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "static")
_SDK_FILENAME = "secureexam-proctor.js"


# =============================================================================
# Admin Partner Management Endpoints
# =============================================================================


@partner_bp.route("/admin/partners", methods=["GET"])
@require_auth
@require_role("admin")
def admin_list_partners():
    return jsonify({"partners": list_partners()})


@partner_bp.route("/admin/partners", methods=["POST"])
@require_auth
@require_role("admin")
def admin_create_partner():
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return api_error(400, "VALIDATION_ERROR", "Request body must be a JSON object")

    try:
        created = create_partner(
            name=body.get("name"),
            webhook_url=body.get("webhook_url"),
        )
    except ValueError as exc:
        return api_error(400, "VALIDATION_ERROR", str(exc))

    return jsonify(created), 201


@partner_bp.route("/admin/partners/<int:partner_id>", methods=["DELETE"])
@require_auth
@require_role("admin")
def admin_delete_partner(partner_id):
    deactivated = deactivate_partner(partner_id)
    if not deactivated:
        return api_error(404, "NOT_FOUND", "Partner integration not found")
    return jsonify({
        "status": "DEACTIVATED",
        "partner_id": partner_id,
        "is_active": False,
    })


@partner_bp.route("/admin/partners/<int:partner_id>/deliveries", methods=["GET"])
@require_auth
@require_role("admin")
def admin_partner_deliveries(partner_id):
    limit_raw = request.args.get("limit", "50")
    try:
        limit = int(limit_raw)
    except (TypeError, ValueError):
        return api_error(400, "BAD_REQUEST", "limit must be an integer")
    if limit < 1:
        return api_error(400, "BAD_REQUEST", "limit must be >= 1")

    deliveries = list_partner_deliveries(partner_id, limit=min(limit, 200))
    if deliveries is None:
        return api_error(404, "NOT_FOUND", "Partner integration not found")

    return jsonify({"partner_id": partner_id, "deliveries": deliveries})


# =============================================================================
# Partner REST API Endpoints (X-Partner-API-Key)
# =============================================================================


@partner_bp.route("/api/v1/partner/sessions", methods=["POST"])
@require_partner_key
@rate_limit(limit=60, window_seconds=60, scope="partner_create_session")
def partner_create_session():
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return api_error(400, "VALIDATION_ERROR", "Request body must be a JSON object")

    exam_id = body.get("exam_id") or "ai_exam_1"
    if not isinstance(exam_id, str) or not exam_id.strip():
        return api_error(400, "VALIDATION_ERROR", "exam_id must be a non-empty string")
    exam_id = exam_id.strip()

    if not exam_exists(exam_id, require_active=False):
        return api_error(404, "EXAM_NOT_FOUND", f"Exam '{exam_id}' not found")

    try:
        session = create_partner_session(
            partner=g.current_partner,
            external_candidate_id=body.get("external_candidate_id"),
            external_session_id=body.get("external_session_id"),
            exam_id=exam_id,
            candidate_email=body.get("candidate_email"),
        )
    except ValueError as exc:
        return api_error(400, "VALIDATION_ERROR", str(exc))

    return jsonify(session), 201


@partner_bp.route("/api/v1/partner/sessions/<int:attempt_id>/report", methods=["GET"])
@require_partner_key
def partner_get_session_report(attempt_id):
    report, err = build_sanitized_report(
        attempt_id=attempt_id,
        expected_partner_id=g.current_partner["id"],
    )
    if err == "NOT_FOUND":
        return api_error(404, "NOT_FOUND", "Session attempt not found")
    if err == "FORBIDDEN":
        return api_error(403, "FORBIDDEN", "Session does not belong to this partner")

    return jsonify(report)


@partner_bp.route("/api/v1/partner/sessions/<int:attempt_id>/report-link", methods=["POST"])
@require_partner_key
def partner_create_report_link(attempt_id):
    ctx = get_attempt_partner_context(attempt_id)
    if ctx is None:
        return api_error(404, "NOT_FOUND", "Session attempt not found")
    if ctx["partner_id"] != int(g.current_partner["id"]):
        return api_error(403, "FORBIDDEN", "Session does not belong to this partner")

    body = request.get_json(silent=True) or {}
    if not isinstance(body, dict):
        return api_error(400, "VALIDATION_ERROR", "Request body must be a JSON object")

    raw_days = body.get("expires_days", DEFAULT_REPORT_EXPIRY_DAYS)
    if isinstance(raw_days, bool):
        return api_error(400, "VALIDATION_ERROR", "expires_days must be a positive integer")
    try:
        expires_days = int(raw_days)
    except (TypeError, ValueError):
        return api_error(400, "VALIDATION_ERROR", "expires_days must be a positive integer")
    if expires_days < 1 or expires_days > MAX_REPORT_EXPIRY_DAYS:
        return api_error(
            400,
            "VALIDATION_ERROR",
            f"expires_days must be between 1 and {MAX_REPORT_EXPIRY_DAYS}",
        )

    token = create_shared_report_token(
        attempt_id=attempt_id,
        partner_id=g.current_partner["id"],
        expires_days=expires_days,
    )
    return jsonify({
        "attempt_id": attempt_id,
        "report_token": token,
        "report_path": f"/report/{token}",
        "api_report_path": f"/public/report/{token}",
        "expires_in_days": expires_days,
    })


# =============================================================================
# Public Shareable Report & Embeddable JS SDK Endpoints
# =============================================================================


@partner_bp.route("/public/report/<path:token>", methods=["GET"])
def public_shared_report(token):
    try:
        claims = verify_shared_report_token(token)
    except PartnerAuthError as exc:
        return api_error(401, "INVALID_REPORT_TOKEN", str(exc))

    report, err = build_sanitized_report(
        attempt_id=claims["attempt_id"],
        expected_partner_id=claims.get("partner_id"),
    )
    if err == "NOT_FOUND":
        return api_error(404, "NOT_FOUND", "Integrity report not found")
    if err == "FORBIDDEN":
        return api_error(403, "FORBIDDEN", "Report access denied")

    resp = jsonify(report)
    resp.headers["Cache-Control"] = "no-store"
    return resp


@partner_bp.route("/sdk/secureexam-proctor.js", methods=["GET"])
def serve_proctor_sdk():
    sdk_path = os.path.join(_STATIC_DIR, _SDK_FILENAME)
    if not os.path.isfile(sdk_path):
        return api_error(404, "NOT_FOUND", "Proctoring SDK bundle not found")

    with open(sdk_path, "r", encoding="utf-8") as fh:
        js_source = fh.read()

    resp = Response(
        js_source,
        status=200,
        mimetype="application/javascript; charset=utf-8",
    )
    resp.headers["Cache-Control"] = "public, max-age=300"
    return resp
