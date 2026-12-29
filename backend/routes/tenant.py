"""Phase 6 routes: Multi-Tenant Organizations, Biometric Privacy/Purge & Signed Integrity Certificates."""

from flask import Blueprint, g, jsonify, request

from db.attempts import get_attempt_owner
from routes import api_error
from services.auth_service import require_auth, require_role, user_owns_attempt
from services.privacy_service import (
    build_signed_certificate,
    get_biometric_consent,
    purge_expired_biometric_data,
    record_biometric_consent,
    verify_signed_certificate,
)
from services.tenant_service import (
    OrgConflictError,
    create_organization,
    get_public_branding,
    list_organizations,
    update_organization,
)

tenant_bp = Blueprint("tenant", __name__)


# =============================================================================
# Organizations / Multi-Tenancy
# =============================================================================


@tenant_bp.route("/admin/organizations", methods=["GET"])
@require_auth
@require_role("admin")
def admin_list_organizations():
    return jsonify({"organizations": list_organizations()})


@tenant_bp.route("/admin/organizations", methods=["POST"])
@require_auth
@require_role("admin")
def admin_create_organization():
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return api_error(400, "VALIDATION_ERROR", "Request body must be a JSON object")

    try:
        org = create_organization(
            slug=body.get("slug"),
            name=body.get("name"),
            brand_color=body.get("brand_color", "#2563eb"),
            logo_url=body.get("logo_url"),
            proctoring_profile=body.get("proctoring_profile", "balanced"),
            retention_days=body.get("retention_days", 30),
            require_biometric_consent=body.get("require_biometric_consent", True),
        )
    except OrgConflictError as exc:
        return api_error(409, "CONFLICT", str(exc))
    except ValueError as exc:
        return api_error(400, "VALIDATION_ERROR", str(exc))

    return jsonify({"organization": org}), 201


@tenant_bp.route("/admin/organizations/<int:org_id>", methods=["PUT"])
@require_auth
@require_role("admin")
def admin_update_organization(org_id):
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return api_error(400, "VALIDATION_ERROR", "Request body must be a JSON object")

    try:
        org = update_organization(org_id, body)
    except OrgConflictError as exc:
        return api_error(409, "CONFLICT", str(exc))
    except ValueError as exc:
        return api_error(400, "VALIDATION_ERROR", str(exc))

    if org is None:
        return api_error(404, "NOT_FOUND", "Organization not found")

    return jsonify({"organization": org})


@tenant_bp.route("/tenant/branding", methods=["GET"])
def public_tenant_branding():
    slug = request.args.get("slug", "default")
    branding = get_public_branding(slug=slug)
    if branding is None:
        return api_error(404, "NOT_FOUND", f"Organization '{slug}' not found")
    return jsonify(branding)


# =============================================================================
# Biometric Privacy Consent & Automated Retention Purge
# =============================================================================


@tenant_bp.route("/attempts/<int:attempt_id>/consent", methods=["POST"])
@require_auth
def post_attempt_consent(attempt_id):
    owner = get_attempt_owner(attempt_id)
    if owner is None:
        return api_error(404, "NOT_FOUND", "Attempt not found")
    if not user_owns_attempt(owner["user_id"], owner["account_id"]):
        return api_error(403, "FORBIDDEN", "Access denied")

    body = request.get_json(silent=True)
    if body is None:
        body = {}
    if not isinstance(body, dict):
        return api_error(400, "VALIDATION_ERROR", "Request body must be a JSON object")

    forwarded_for = request.headers.get("X-Forwarded-For", "")
    client_ip = forwarded_for.split(",")[0].strip() if forwarded_for else request.remote_addr
    user_agent = request.headers.get("User-Agent", "")

    try:
        consent = record_biometric_consent(
            attempt_id=attempt_id,
            user_id=owner["user_id"] or g.current_user.get("email", ""),
            consent_version=body.get("consent_version", "v1.0"),
            accepted=body.get("accepted", True),
            ip_address=client_ip,
            user_agent=user_agent,
        )
    except ValueError as exc:
        return api_error(400, "VALIDATION_ERROR", str(exc))

    return jsonify({"consent": consent})


@tenant_bp.route("/attempts/<int:attempt_id>/consent", methods=["GET"])
@require_auth
def get_attempt_consent(attempt_id):
    owner = get_attempt_owner(attempt_id)
    if owner is None:
        return api_error(404, "NOT_FOUND", "Attempt not found")
    if not user_owns_attempt(owner["user_id"], owner["account_id"]):
        return api_error(403, "FORBIDDEN", "Access denied")

    return jsonify(get_biometric_consent(attempt_id))


@tenant_bp.route("/admin/privacy/purge-expired", methods=["POST"])
@require_auth
@require_role("admin")
def admin_purge_expired():
    body = request.get_json(silent=True)
    if body is None:
        body = {}
    if not isinstance(body, dict):
        return api_error(400, "VALIDATION_ERROR", "Request body must be a JSON object")

    try:
        result = purge_expired_biometric_data(
            retention_days=body.get("retention_days"),
            org_id=body.get("org_id"),
            dry_run=body.get("dry_run", False),
        )
    except ValueError as exc:
        return api_error(400, "VALIDATION_ERROR", str(exc))

    return jsonify(result)


# =============================================================================
# Tamper-Evident Signed Integrity Certificates
# =============================================================================


@tenant_bp.route("/admin/attempt/<int:attempt_id>/certificate", methods=["GET"])
@require_auth
@require_role("admin")
def admin_get_attempt_certificate(attempt_id):
    signed = build_signed_certificate(attempt_id)
    if signed is None:
        return api_error(404, "NOT_FOUND", "Attempt not found")
    return jsonify(signed)


@tenant_bp.route("/public/verify-certificate", methods=["POST"])
def public_verify_certificate():
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return api_error(400, "VALIDATION_ERROR", "Request body must be a JSON object")

    certificate = body.get("certificate")
    signature = body.get("signature")
    valid = verify_signed_certificate(certificate, signature)
    return jsonify({"valid": valid})
