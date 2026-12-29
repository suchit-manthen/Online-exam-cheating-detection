"""Phase 6 Privacy, Biometric Consent, Retention Purge & Tamper-Evident Integrity Certificates."""

from collections import defaultdict
from datetime import UTC, datetime
import hashlib
import hmac
import json
import logging

from flask import current_app, has_app_context

from config import Config
from db.connection import db_cursor
from services.scoring_service import summarize_attempt_reason
from services.storage_service import get_storage_service

logger = logging.getLogger(__name__)

CLOSED_ATTEMPT_STATUSES = ("COMPLETED", "FLAGGED", "TERMINATED")
DEFAULT_RETENTION_DAYS = 30
CERTIFICATE_ALGORITHM = "HMAC-SHA256"


def _get_signing_secret(secret_key: str | None = None) -> str:
    if secret_key:
        return secret_key
    if has_app_context():
        val = current_app.config.get("JWT_SECRET_KEY")
        if val:
            return val
    return Config.JWT_SECRET_KEY


def _get_issuer() -> str:
    if has_app_context():
        val = current_app.config.get("JWT_ISSUER")
        if val:
            return val
    return Config.JWT_ISSUER


# =============================================================================
# Biometric Consent
# =============================================================================


def record_biometric_consent(
    attempt_id: int,
    user_id: str,
    consent_version: str = "v1.0",
    accepted: bool = True,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> dict:
    """Upsert biometric privacy consent for an exam attempt."""
    if not isinstance(consent_version, str) or not consent_version.strip():
        raise ValueError("consent_version must be a non-empty string")
    clean_version = consent_version.strip()[:64]
    if not isinstance(accepted, bool):
        raise ValueError("accepted must be a boolean")
    clean_ip = str(ip_address).strip()[:128] if ip_address else None
    clean_ua = str(user_agent).strip()[:512] if user_agent else None

    with db_cursor(commit=True) as cur:
        cur.execute(
            """
            INSERT INTO biometric_consents (
                attempt_id, user_id, consent_version, accepted, ip_address, user_agent, consented_at
            )
            VALUES (%s, %s, %s, %s, %s, %s, NOW())
            ON CONFLICT (attempt_id) DO UPDATE
                SET user_id = EXCLUDED.user_id,
                    consent_version = EXCLUDED.consent_version,
                    accepted = EXCLUDED.accepted,
                    ip_address = EXCLUDED.ip_address,
                    user_agent = EXCLUDED.user_agent,
                    consented_at = NOW()
            RETURNING id, attempt_id, user_id, consent_version, accepted,
                      ip_address, user_agent, consented_at
            """,
            (attempt_id, str(user_id), clean_version, accepted, clean_ip, clean_ua),
        )
        row = cur.fetchone()

    return {
        "id": row[0],
        "attempt_id": row[1],
        "user_id": row[2],
        "consent_version": row[3],
        "accepted": bool(row[4]),
        "ip_address": row[5],
        "user_agent": row[6],
        "consented_at": row[7].isoformat() if row[7] else None,
    }


def get_biometric_consent(attempt_id: int) -> dict:
    """Return biometric consent status and timestamp for an attempt."""
    with db_cursor() as cur:
        cur.execute(
            """
            SELECT attempt_id, user_id, consent_version, accepted, ip_address, user_agent, consented_at
            FROM biometric_consents
            WHERE attempt_id = %s
            """,
            (attempt_id,),
        )
        row = cur.fetchone()

    if not row:
        return {
            "attempt_id": attempt_id,
            "consented": False,
            "accepted": False,
            "consent_version": None,
            "consented_at": None,
        }

    return {
        "attempt_id": row[0],
        "user_id": row[1],
        "consented": bool(row[3]),
        "accepted": bool(row[3]),
        "consent_version": row[2],
        "ip_address": row[4],
        "user_agent": row[5],
        "consented_at": row[6].isoformat() if row[6] else None,
    }


# =============================================================================
# Automated Biometric & Snapshot Retention Purge
# =============================================================================


def _resolve_retention_days(retention_days, org_id) -> int:
    if retention_days is not None:
        if isinstance(retention_days, bool):
            raise ValueError("retention_days must be a positive integer")
        try:
            days = int(retention_days)
        except (TypeError, ValueError) as exc:
            raise ValueError("retention_days must be a positive integer") from exc
        if days < 1 or days > 3650:
            raise ValueError("retention_days must be between 1 and 3650")
        return days

    if org_id is not None:
        with db_cursor() as cur:
            cur.execute("SELECT retention_days FROM organizations WHERE id = %s", (org_id,))
            row = cur.fetchone()
            if row and row[0]:
                return max(1, int(row[0]))

    return DEFAULT_RETENTION_DAYS


def purge_expired_biometric_data(
    retention_days: int | None = None,
    org_id: int | None = None,
    dry_run: bool = False,
) -> dict:
    """
    Find closed (COMPLETED/FLAGGED/TERMINATED) attempts older than retention_days
    holding face_embedding or cheating_events.evidence_url.

    When dry_run=False, performs best-effort S3 deletion for s3key: URLs and nulls
    both face_embedding and cheating_events.evidence_url. Never touches ONGOING attempts.
    """
    if not isinstance(dry_run, bool):
        raise ValueError("dry_run must be a boolean")

    resolved_org_id = None
    if org_id is not None:
        if isinstance(org_id, bool):
            raise ValueError("org_id must be a positive integer")
        try:
            resolved_org_id = int(org_id)
        except (TypeError, ValueError) as exc:
            raise ValueError("org_id must be a positive integer") from exc
        if resolved_org_id < 1:
            raise ValueError("org_id must be a positive integer")

    resolved_days = _resolve_retention_days(retention_days, resolved_org_id)

    where_clauses = [
        "ea.status IN ('COMPLETED', 'FLAGGED', 'TERMINATED')",
        "COALESCE(ea.ended_at, ea.started_at) < NOW() - make_interval(days => %s)",
        """(
            ea.face_embedding IS NOT NULL
            OR EXISTS (
                SELECT 1
                FROM cheating_events ce
                WHERE ce.attempt_id = ea.id AND ce.evidence_url IS NOT NULL
            )
        )""",
    ]
    params: list = [resolved_days]
    if resolved_org_id is not None:
        where_clauses.append("ea.org_id = %s")
        params.append(resolved_org_id)

    where_sql = " AND ".join(where_clauses)

    with db_cursor() as cur:
        cur.execute(
            f"""
            SELECT ea.id, ea.face_embedding IS NOT NULL AS has_embedding
            FROM exam_attempts ea
            WHERE {where_sql}
            ORDER BY ea.id ASC
            """,
            tuple(params),
        )
        attempt_rows = cur.fetchall()

        attempt_ids = [r[0] for r in attempt_rows]
        embedding_count = sum(1 for r in attempt_rows if r[1])

        snapshot_urls: list[str] = []
        if attempt_ids:
            cur.execute(
                """
                SELECT evidence_url
                FROM cheating_events
                WHERE attempt_id = ANY(%s) AND evidence_url IS NOT NULL
                """,
                (attempt_ids,),
            )
            snapshot_urls = [r[0] for r in cur.fetchall() if r[0]]

    snapshot_count = len(snapshot_urls)

    if not dry_run and attempt_ids:
        storage = get_storage_service()
        delete_fn = getattr(storage, "delete_snapshot", None)
        if callable(delete_fn):
            for url in snapshot_urls:
                if isinstance(url, str) and url.startswith("s3key:"):
                    try:
                        delete_fn(url)
                    except Exception as exc:
                        logger.warning("Best-effort S3 purge failed for %r: %s", url, exc)

        with db_cursor(commit=True) as cur:
            cur.execute(
                """
                UPDATE exam_attempts
                SET face_embedding = NULL
                WHERE id = ANY(%s)
                  AND status IN ('COMPLETED', 'FLAGGED', 'TERMINATED')
                  AND face_embedding IS NOT NULL
                """,
                (attempt_ids,),
            )
            embedding_count = cur.rowcount

            cur.execute(
                """
                UPDATE cheating_events ce
                SET evidence_url = NULL
                FROM exam_attempts ea
                WHERE ce.attempt_id = ea.id
                  AND ce.attempt_id = ANY(%s)
                  AND ea.status IN ('COMPLETED', 'FLAGGED', 'TERMINATED')
                  AND ce.evidence_url IS NOT NULL
                """,
                (attempt_ids,),
            )
            snapshot_count = cur.rowcount

    return {
        "dry_run": dry_run,
        "retention_days": resolved_days,
        "org_id": resolved_org_id,
        "expired_attempts": len(attempt_ids),
        "purged_embeddings": int(embedding_count),
        "purged_snapshots": int(snapshot_count),
    }


# =============================================================================
# Tamper-Evident Signed Integrity Certificate (Canonical JSON + HMAC-SHA256)
# =============================================================================


def _canonical_json_bytes(certificate: dict) -> bytes:
    return json.dumps(
        certificate,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")


def sign_certificate_payload(certificate: dict, secret_key: str | None = None) -> str:
    secret = _get_signing_secret(secret_key)
    if not secret:
        raise RuntimeError("JWT_SECRET_KEY is required to sign integrity certificates")
    payload_bytes = _canonical_json_bytes(certificate)
    return hmac.new(secret.encode("utf-8"), payload_bytes, hashlib.sha256).hexdigest()


def verify_signed_certificate(
    certificate,
    signature,
    secret_key: str | None = None,
) -> bool:
    """Verify a certificate's HMAC-SHA256 signature using timing-safe comparison."""
    if not isinstance(certificate, dict) or not isinstance(signature, str):
        return False
    cleaned_sig = signature.strip().lower()
    if not cleaned_sig:
        return False
    try:
        expected = sign_certificate_payload(certificate, secret_key=secret_key)
    except Exception:
        return False
    return hmac.compare_digest(expected, cleaned_sig)


def build_signed_certificate(attempt_id: int, secret_key: str | None = None) -> dict | None:
    """Assemble and HMAC-SHA256 sign a tamper-evident integrity certificate for an attempt."""
    with db_cursor() as cur:
        cur.execute(
            """
            SELECT
                ea.id,
                ea.user_id,
                ea.exam_id,
                COALESCE(e.title, ea.exam_id) AS exam_title,
                o.slug AS org_slug,
                ea.status,
                ea.cheating_score,
                ea.flag_reason,
                ea.frames_analyzed,
                ea.liveness_verified,
                ea.face_embedding IS NOT NULL AS face_registered,
                ea.reviewed_by,
                ea.reviewed_at,
                ea.started_at,
                ea.ended_at,
                s.score,
                s.total_questions,
                s.earned_points,
                s.max_points,
                s.grading_status,
                s.submitted_at,
                bc.accepted AS consent_accepted,
                bc.consent_version,
                bc.consented_at
            FROM exam_attempts ea
            LEFT JOIN exams e ON e.id = ea.exam_id
            LEFT JOIN organizations o ON o.id = ea.org_id
            LEFT JOIN submissions s ON s.attempt_id = ea.id
            LEFT JOIN biometric_consents bc ON bc.attempt_id = ea.id
            WHERE ea.id = %s
            """,
            (attempt_id,),
        )
        row = cur.fetchone()
        if not row:
            return None

        cur.execute(
            """
            SELECT event_type, COUNT(*)
            FROM cheating_events
            WHERE attempt_id = %s
            GROUP BY event_type
            ORDER BY event_type ASC
            """,
            (attempt_id,),
        )
        event_counts = defaultdict(int)
        for ev_type, cnt in cur.fetchall():
            event_counts[ev_type] = int(cnt)
        event_counts_dict = dict(event_counts)

    total_events = sum(event_counts_dict.values())
    status = row[5]
    score = int(row[6] or 0)
    flag_reason = row[7] or summarize_attempt_reason(status, score, event_counts_dict)

    submission = None
    if row[15] is not None and row[16] is not None:
        earned = float(row[17]) if row[17] is not None else float(row[15])
        max_pts = float(row[18]) if row[18] is not None else float(row[16])
        if max_pts > 0:
            pct = round((earned / max_pts) * 100.0, 1)
        elif row[16]:
            pct = round((row[15] / row[16]) * 100.0, 1)
        else:
            pct = 0.0
        submission = {
            "score": int(row[15]),
            "total_questions": int(row[16]),
            "earned_points": earned,
            "max_points": max_pts,
            "percentage": pct,
            "grading_status": row[19] or "graded",
            "submitted_at": row[20].isoformat() if row[20] else None,
        }

    certificate = {
        "certificate_version": "1.0",
        "issuer": _get_issuer(),
        "issued_at": datetime.now(UTC).isoformat(),
        "attempt_id": row[0],
        "user_id": row[1],
        "exam_id": row[2],
        "exam_title": row[3],
        "org_slug": row[4] or "default",
        "status": status,
        "cheating_score": score,
        "flag_reason": flag_reason,
        "frames_analyzed": int(row[8] or 0),
        "liveness_verified": bool(row[9]),
        "face_registered": bool(row[10]),
        "reviewed_by": row[11],
        "reviewed_at": row[12].isoformat() if row[12] else None,
        "started_at": row[13].isoformat() if row[13] else None,
        "ended_at": row[14].isoformat() if row[14] else None,
        "event_count": total_events,
        "event_counts": event_counts_dict,
        "biometric_consent": {
            "accepted": bool(row[21]) if row[21] is not None else False,
            "consent_version": row[22],
            "consented_at": row[23].isoformat() if row[23] else None,
        },
        "submission": submission,
    }

    signature = sign_certificate_payload(certificate, secret_key=secret_key)
    return {
        "certificate": certificate,
        "signature": signature,
        "algorithm": CERTIFICATE_ALGORITHM,
    }
