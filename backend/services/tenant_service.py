"""Phase 6 Multi-Tenancy service: Organization management & public tenant branding."""

import re

import psycopg2

from config import PROCTORING_PROFILES
from db.connection import db_cursor

SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
HEX_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{3}(?:[0-9a-fA-F]{3})?$")
VALID_PROFILES = frozenset(PROCTORING_PROFILES.keys())


class OrgConflictError(ValueError):
    """Raised when creating or updating an organization violates a uniqueness constraint."""


def _validate_slug(slug) -> str:
    if not isinstance(slug, str) or not slug.strip():
        raise ValueError("slug must be a non-empty string")
    cleaned = slug.strip().lower()
    if not SLUG_RE.match(cleaned):
        raise ValueError(
            "slug must start with a lowercase letter or digit and contain only a-z, 0-9, '-', '_'"
        )
    return cleaned


def _validate_name(name) -> str:
    if not isinstance(name, str) or not name.strip():
        raise ValueError("name must be a non-empty string")
    cleaned = name.strip()
    if len(cleaned) > 128:
        raise ValueError("name must not exceed 128 characters")
    return cleaned


def _validate_brand_color(brand_color) -> str:
    if brand_color is None or (isinstance(brand_color, str) and not brand_color.strip()):
        return "#2563eb"
    if not isinstance(brand_color, str):
        raise ValueError("brand_color must be a hex color string (e.g. #2563eb)")
    cleaned = brand_color.strip()
    if not HEX_COLOR_RE.match(cleaned):
        raise ValueError("brand_color must be a valid hex color (e.g. #2563eb)")
    return cleaned.lower()


def _validate_logo_url(logo_url) -> str | None:
    if logo_url is None:
        return None
    if not isinstance(logo_url, str):
        raise ValueError("logo_url must be a string")
    cleaned = logo_url.strip()
    if not cleaned:
        return None
    if len(cleaned) > 512:
        raise ValueError("logo_url must not exceed 512 characters")
    if not (
        cleaned.startswith("https://")
        or cleaned.startswith("http://")
        or cleaned.startswith("/")
    ):
        raise ValueError("logo_url must start with https://, http://, or /")
    return cleaned


def _validate_profile(profile) -> str:
    if profile is None or (isinstance(profile, str) and not profile.strip()):
        return "balanced"
    if not isinstance(profile, str):
        raise ValueError("proctoring_profile must be a string")
    cleaned = profile.strip().lower()
    if cleaned not in VALID_PROFILES:
        raise ValueError(
            f"proctoring_profile must be one of: {', '.join(sorted(VALID_PROFILES))}"
        )
    return cleaned


def _validate_retention_days(retention_days) -> int:
    if retention_days is None:
        return 30
    if isinstance(retention_days, bool):
        raise ValueError("retention_days must be a positive integer")
    try:
        val = int(retention_days)
    except (TypeError, ValueError) as exc:
        raise ValueError("retention_days must be a positive integer") from exc
    if val < 1 or val > 3650:
        raise ValueError("retention_days must be between 1 and 3650")
    return val


def _validate_bool(value, field_name: str, default: bool = True) -> bool:
    if value is None:
        return default
    if not isinstance(value, bool):
        raise ValueError(f"{field_name} must be a boolean")
    return value


def _serialize_org_row(row, exam_count: int = 0, attempt_count: int = 0) -> dict:
    return {
        "id": row[0],
        "slug": row[1],
        "name": row[2],
        "brand_color": row[3],
        "logo_url": row[4],
        "proctoring_profile": row[5],
        "retention_days": int(row[6]),
        "require_biometric_consent": bool(row[7]),
        "is_active": bool(row[8]),
        "created_at": row[9].isoformat() if row[9] else None,
        "exam_count": int(exam_count),
        "attempt_count": int(attempt_count),
    }


def list_organizations() -> list[dict]:
    """Return all organizations with associated exam and attempt counts."""
    with db_cursor() as cur:
        cur.execute(
            """
            SELECT
                o.id,
                o.slug,
                o.name,
                o.brand_color,
                o.logo_url,
                o.proctoring_profile,
                o.retention_days,
                o.require_biometric_consent,
                o.is_active,
                o.created_at,
                COALESCE(e.exam_count, 0) AS exam_count,
                COALESCE(a.attempt_count, 0) AS attempt_count
            FROM organizations o
            LEFT JOIN (
                SELECT org_id, COUNT(*) AS exam_count
                FROM exams
                WHERE org_id IS NOT NULL
                GROUP BY org_id
            ) e ON e.org_id = o.id
            LEFT JOIN (
                SELECT org_id, COUNT(*) AS attempt_count
                FROM exam_attempts
                WHERE org_id IS NOT NULL
                GROUP BY org_id
            ) a ON a.org_id = o.id
            ORDER BY o.id ASC
            """
        )
        rows = cur.fetchall()
    return [_serialize_org_row(r, exam_count=r[10], attempt_count=r[11]) for r in rows]


def get_organization_by_id(org_id: int) -> dict | None:
    with db_cursor() as cur:
        cur.execute(
            """
            SELECT
                o.id, o.slug, o.name, o.brand_color, o.logo_url,
                o.proctoring_profile, o.retention_days, o.require_biometric_consent,
                o.is_active, o.created_at,
                (SELECT COUNT(*) FROM exams WHERE org_id = o.id),
                (SELECT COUNT(*) FROM exam_attempts WHERE org_id = o.id)
            FROM organizations o
            WHERE o.id = %s
            """,
            (org_id,),
        )
        row = cur.fetchone()
    if not row:
        return None
    return _serialize_org_row(row, exam_count=row[10], attempt_count=row[11])


def create_organization(
    slug,
    name,
    brand_color="#2563eb",
    logo_url=None,
    proctoring_profile="balanced",
    retention_days=30,
    require_biometric_consent=True,
) -> dict:
    clean_slug = _validate_slug(slug)
    clean_name = _validate_name(name)
    clean_color = _validate_brand_color(brand_color)
    clean_logo = _validate_logo_url(logo_url)
    clean_profile = _validate_profile(proctoring_profile)
    clean_retention = _validate_retention_days(retention_days)
    clean_consent = _validate_bool(
        require_biometric_consent, "require_biometric_consent", default=True
    )

    try:
        with db_cursor(commit=True) as cur:
            cur.execute(
                """
                INSERT INTO organizations (
                    slug, name, brand_color, logo_url,
                    proctoring_profile, retention_days, require_biometric_consent
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                RETURNING id, slug, name, brand_color, logo_url,
                          proctoring_profile, retention_days, require_biometric_consent,
                          is_active, created_at
                """,
                (
                    clean_slug,
                    clean_name,
                    clean_color,
                    clean_logo,
                    clean_profile,
                    clean_retention,
                    clean_consent,
                ),
            )
            row = cur.fetchone()
    except psycopg2.IntegrityError as exc:
        raise OrgConflictError(f"Organization with slug '{clean_slug}' already exists") from exc

    return _serialize_org_row(row, exam_count=0, attempt_count=0)


def update_organization(org_id: int, updates: dict) -> dict | None:
    if not isinstance(updates, dict) or not updates:
        raise ValueError("Request body must include at least one updatable field")

    assignments = []
    params = []

    if "slug" in updates:
        assignments.append("slug = %s")
        params.append(_validate_slug(updates["slug"]))
    if "name" in updates:
        assignments.append("name = %s")
        params.append(_validate_name(updates["name"]))
    if "brand_color" in updates:
        assignments.append("brand_color = %s")
        params.append(_validate_brand_color(updates["brand_color"]))
    if "logo_url" in updates:
        assignments.append("logo_url = %s")
        params.append(_validate_logo_url(updates["logo_url"]))
    if "proctoring_profile" in updates:
        assignments.append("proctoring_profile = %s")
        params.append(_validate_profile(updates["proctoring_profile"]))
    if "retention_days" in updates:
        assignments.append("retention_days = %s")
        params.append(_validate_retention_days(updates["retention_days"]))
    if "require_biometric_consent" in updates:
        assignments.append("require_biometric_consent = %s")
        params.append(
            _validate_bool(
                updates["require_biometric_consent"], "require_biometric_consent"
            )
        )
    if "is_active" in updates:
        assignments.append("is_active = %s")
        params.append(_validate_bool(updates["is_active"], "is_active"))

    if not assignments:
        raise ValueError("No valid updatable organization fields provided")

    params.append(org_id)

    try:
        with db_cursor(commit=True) as cur:
            cur.execute(
                f"""
                UPDATE organizations
                SET {", ".join(assignments)}
                WHERE id = %s
                RETURNING id
                """,
                tuple(params),
            )
            row = cur.fetchone()
    except psycopg2.IntegrityError as exc:
        raise OrgConflictError("Organization slug already exists") from exc

    if not row:
        return None
    return get_organization_by_id(org_id)


def get_public_branding(slug: str = "default") -> dict | None:
    """Return public branding & privacy policy metadata for an active organization slug."""
    cleaned_slug = (slug or "default").strip().lower() or "default"
    with db_cursor() as cur:
        cur.execute(
            """
            SELECT slug, name, brand_color, logo_url, require_biometric_consent, retention_days
            FROM organizations
            WHERE slug = %s AND is_active = TRUE
            LIMIT 1
            """,
            (cleaned_slug,),
        )
        row = cur.fetchone()
    if not row:
        return None
    return {
        "slug": row[0],
        "name": row[1],
        "brand_color": row[2],
        "logo_url": row[3],
        "require_biometric_consent": bool(row[4]),
        "retention_days": int(row[5]),
    }
