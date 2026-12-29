-- =============================================================================
-- AI-Based Online Exam Proctoring System — PostgreSQL Schema (Idempotent)
-- Run against your database with:
--   psql "$DATABASE_URL" -f backend/db/schema.sql
-- =============================================================================

-- Users table (prepared for Phase 3 JWT authentication)
CREATE TABLE IF NOT EXISTS users (
    id              SERIAL PRIMARY KEY,
    email           TEXT UNIQUE NOT NULL,
    password_hash   TEXT NOT NULL,
    role            TEXT NOT NULL DEFAULT 'student' CHECK (role IN ('student', 'admin')),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Revoked JWT tokens (for logout & forced session invalidation)
CREATE TABLE IF NOT EXISTS revoked_tokens (
    jti             TEXT PRIMARY KEY,
    expires_at      TIMESTAMPTZ NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_revoked_tokens_expires_at
    ON revoked_tokens (expires_at);

-- Exam attempts
CREATE TABLE IF NOT EXISTS exam_attempts (
    id                  SERIAL PRIMARY KEY,
    user_id             TEXT NOT NULL,
    account_id          INTEGER REFERENCES users(id) ON DELETE SET NULL,
    exam_id             TEXT NOT NULL,
    status              TEXT NOT NULL DEFAULT 'ONGOING'
                        CHECK (status IN ('ONGOING', 'COMPLETED', 'FLAGGED', 'TERMINATED')),
    cheating_score      INTEGER NOT NULL DEFAULT 0,
    face_embedding      TEXT,
    draft_answers       JSONB NOT NULL DEFAULT '{}'::jsonb,
    frames_analyzed         INTEGER NOT NULL DEFAULT 0,
    last_frame_at           TIMESTAMPTZ,
    max_frame_gap_seconds   DOUBLE PRECISION NOT NULL DEFAULT 0,
    flag_reason             TEXT,
    liveness_verified       BOOLEAN NOT NULL DEFAULT FALSE,
    reviewed_by             TEXT,
    review_note             TEXT,
    reviewed_at             TIMESTAMPTZ,
    started_at              TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    last_heartbeat_at       TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    ended_at                TIMESTAMPTZ
);

-- Safe migrations for existing databases
ALTER TABLE exam_attempts
    ADD COLUMN IF NOT EXISTS last_heartbeat_at TIMESTAMPTZ NOT NULL DEFAULT NOW();

ALTER TABLE exam_attempts
    ADD COLUMN IF NOT EXISTS account_id INTEGER REFERENCES users(id) ON DELETE SET NULL;

ALTER TABLE exam_attempts
    ADD COLUMN IF NOT EXISTS draft_answers JSONB NOT NULL DEFAULT '{}'::jsonb;

ALTER TABLE exam_attempts
    ADD COLUMN IF NOT EXISTS frames_analyzed INTEGER NOT NULL DEFAULT 0;

ALTER TABLE exam_attempts
    ADD COLUMN IF NOT EXISTS last_frame_at TIMESTAMPTZ;

ALTER TABLE exam_attempts
    ADD COLUMN IF NOT EXISTS max_frame_gap_seconds DOUBLE PRECISION NOT NULL DEFAULT 0;

ALTER TABLE exam_attempts
    ADD COLUMN IF NOT EXISTS flag_reason TEXT;

ALTER TABLE exam_attempts
    ADD COLUMN IF NOT EXISTS liveness_verified BOOLEAN NOT NULL DEFAULT FALSE;

ALTER TABLE exam_attempts
    ADD COLUMN IF NOT EXISTS reviewed_by TEXT;

ALTER TABLE exam_attempts
    ADD COLUMN IF NOT EXISTS review_note TEXT;

ALTER TABLE exam_attempts
    ADD COLUMN IF NOT EXISTS reviewed_at TIMESTAMPTZ;

UPDATE exam_attempts ea
SET account_id = u.id
FROM users u
WHERE ea.account_id IS NULL
  AND ea.user_id = u.email;

CREATE INDEX IF NOT EXISTS idx_exam_attempts_status_heartbeat
    ON exam_attempts (status, last_heartbeat_at)
    WHERE status = 'ONGOING';

CREATE INDEX IF NOT EXISTS idx_exam_attempts_started_at
    ON exam_attempts (started_at DESC);

CREATE INDEX IF NOT EXISTS idx_exam_attempts_user_id
    ON exam_attempts (user_id);

CREATE INDEX IF NOT EXISTS idx_exam_attempts_account_id
    ON exam_attempts (account_id);

CREATE INDEX IF NOT EXISTS idx_exam_attempts_exam_id_status
    ON exam_attempts (exam_id, status);

-- Cheating events audit log
CREATE TABLE IF NOT EXISTS cheating_events (
    id              SERIAL PRIMARY KEY,
    attempt_id      INTEGER NOT NULL REFERENCES exam_attempts(id) ON DELETE CASCADE,
    event_type      TEXT NOT NULL,
    weight          INTEGER NOT NULL DEFAULT 1,
    evidence_url    TEXT,
    details         JSONB,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Safe migrations for existing databases
ALTER TABLE cheating_events
    ADD COLUMN IF NOT EXISTS evidence_url TEXT;

ALTER TABLE cheating_events
    ADD COLUMN IF NOT EXISTS details JSONB;

CREATE INDEX IF NOT EXISTS idx_cheating_events_attempt_created
    ON cheating_events (attempt_id, created_at);

-- Configurable event weights
CREATE TABLE IF NOT EXISTS event_weights (
    event_type      TEXT PRIMARY KEY,
    weight          INTEGER NOT NULL CHECK (weight >= 0)
);

INSERT INTO event_weights (event_type, weight) VALUES
    ('NO_FACE', 2),
    ('MULTIPLE_FACES', 5),
    ('LOOKING_LEFT', 2),
    ('LOOKING_RIGHT', 2),
    ('LOOKING_DOWN', 2),
    ('GAZE_LEFT', 1),
    ('GAZE_RIGHT', 1),
    ('PHONE_DETECTED', 5),
    ('TAB_SWITCH', 3),
    ('WINDOW_BLUR', 1),
    ('COPY_ATTEMPT', 3),
    ('PASTE_ATTEMPT', 3),
    ('COPY_PASTE', 4),
    ('DEVTOOLS_OPEN', 4),
    ('PAGE_EXIT', 3),
    ('FULLSCREEN_EXIT_WARNING', 2),
    ('FULLSCREEN_EXIT_REPEAT', 4),
    ('FULLSCREEN_TERMINATED', 15),
    ('IDENTITY_MISMATCH_WARNING', 2),
    ('FACE_MISMATCH', 6),
    ('TIME_LIMIT_EXCEEDED', 0),
    ('LOW_TELEMETRY_COVERAGE', 0),
    ('RIGHT_CLICK_ATTEMPT', 1),
    ('CAMERA_DISCONNECTED', 3)
ON CONFLICT (event_type) DO NOTHING;

-- Exams & questions (DB-backed exam catalog + server-side grading)
CREATE TABLE IF NOT EXISTS exams (
    id               TEXT PRIMARY KEY,
    title            TEXT NOT NULL,
    description      TEXT NOT NULL DEFAULT '',
    duration_seconds INTEGER NOT NULL DEFAULT 1800,
    is_active        BOOLEAN NOT NULL DEFAULT TRUE,
    pool_size        INTEGER,
    shuffle_options  BOOLEAN NOT NULL DEFAULT FALSE,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

ALTER TABLE exams
    ADD COLUMN IF NOT EXISTS pool_size INTEGER;

ALTER TABLE exams
    ADD COLUMN IF NOT EXISTS shuffle_options BOOLEAN NOT NULL DEFAULT FALSE;

CREATE TABLE IF NOT EXISTS questions (
    id              SERIAL PRIMARY KEY,
    exam_id         TEXT NOT NULL REFERENCES exams(id) ON DELETE CASCADE,
    prompt          TEXT NOT NULL,
    options         JSONB DEFAULT '[]'::jsonb,
    correct_index   INTEGER,
    question_type   TEXT NOT NULL DEFAULT 'mcq_single'
                    CHECK (question_type IN ('mcq_single', 'mcq_multi', 'short_answer', 'coding', 'exercise_upload')),
    points          INTEGER NOT NULL DEFAULT 1 CHECK (points >= 0),
    metadata        JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

ALTER TABLE questions
    ADD COLUMN IF NOT EXISTS question_type TEXT NOT NULL DEFAULT 'mcq_single'
        CHECK (question_type IN ('mcq_single', 'mcq_multi', 'short_answer', 'coding', 'exercise_upload'));

ALTER TABLE questions
    ADD COLUMN IF NOT EXISTS points INTEGER NOT NULL DEFAULT 1 CHECK (points >= 0);

ALTER TABLE questions
    ADD COLUMN IF NOT EXISTS metadata JSONB NOT NULL DEFAULT '{}'::jsonb;

ALTER TABLE questions
    ALTER COLUMN options DROP NOT NULL,
    ALTER COLUMN options SET DEFAULT '[]'::jsonb,
    ALTER COLUMN correct_index DROP NOT NULL;

-- Ensure FK constraint exists on pre-existing databases created without it
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1
        FROM pg_constraint
        WHERE conrelid = 'questions'::regclass
          AND contype = 'f'
          AND confrelid = 'exams'::regclass
    ) THEN
        INSERT INTO exams (id, title, description, duration_seconds, is_active)
        SELECT DISTINCT q.exam_id, q.exam_id, '', 1800, TRUE
        FROM questions q
        WHERE NOT EXISTS (SELECT 1 FROM exams e WHERE e.id = q.exam_id)
        ON CONFLICT (id) DO NOTHING;

        ALTER TABLE questions
            ADD CONSTRAINT fk_questions_exam_id
            FOREIGN KEY (exam_id) REFERENCES exams(id) ON DELETE CASCADE;
    END IF;
END $$;

CREATE INDEX IF NOT EXISTS idx_questions_exam_id
    ON questions (exam_id, id);

CREATE TABLE IF NOT EXISTS submissions (
    id              SERIAL PRIMARY KEY,
    attempt_id      INTEGER UNIQUE NOT NULL REFERENCES exam_attempts(id) ON DELETE CASCADE,
    answers         JSONB NOT NULL DEFAULT '{}'::jsonb,
    score           INTEGER,
    total_questions INTEGER,
    question_grades JSONB NOT NULL DEFAULT '{}'::jsonb,
    earned_points   DOUBLE PRECISION,
    max_points      DOUBLE PRECISION,
    grading_status  TEXT NOT NULL DEFAULT 'graded'
                    CHECK (grading_status IN ('graded', 'pending_review')),
    graded_by       TEXT,
    graded_at       TIMESTAMPTZ,
    submitted_at    TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

ALTER TABLE submissions
    ADD COLUMN IF NOT EXISTS question_grades JSONB NOT NULL DEFAULT '{}'::jsonb;

ALTER TABLE submissions
    ADD COLUMN IF NOT EXISTS earned_points DOUBLE PRECISION;

ALTER TABLE submissions
    ADD COLUMN IF NOT EXISTS max_points DOUBLE PRECISION;

ALTER TABLE submissions
    ADD COLUMN IF NOT EXISTS grading_status TEXT NOT NULL DEFAULT 'graded'
        CHECK (grading_status IN ('graded', 'pending_review'));

ALTER TABLE submissions
    ADD COLUMN IF NOT EXISTS graded_by TEXT;

ALTER TABLE submissions
    ADD COLUMN IF NOT EXISTS graded_at TIMESTAMPTZ;

CREATE INDEX IF NOT EXISTS idx_submissions_grading_status
    ON submissions (grading_status)
    WHERE grading_status = 'pending_review';

-- =============================================================================
-- Phase 4: Proctoring-as-a-Service — Partner Integrations & HMAC Webhooks
-- =============================================================================

CREATE TABLE IF NOT EXISTS partner_integrations (
    id              SERIAL PRIMARY KEY,
    name            TEXT NOT NULL,
    api_key_prefix  TEXT NOT NULL,
    api_key_hash    TEXT UNIQUE NOT NULL,
    webhook_url     TEXT,
    webhook_secret  TEXT,
    is_active       BOOLEAN NOT NULL DEFAULT TRUE,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_partner_integrations_active
    ON partner_integrations (is_active, created_at DESC);

CREATE TABLE IF NOT EXISTS webhook_deliveries (
    id              SERIAL PRIMARY KEY,
    partner_id      INTEGER NOT NULL REFERENCES partner_integrations(id) ON DELETE CASCADE,
    attempt_id      INTEGER REFERENCES exam_attempts(id) ON DELETE CASCADE,
    event_name      TEXT NOT NULL,
    payload         JSONB NOT NULL,
    signature       TEXT NOT NULL,
    status          TEXT NOT NULL DEFAULT 'pending',
    http_status     INTEGER,
    attempts        INTEGER NOT NULL DEFAULT 0,
    last_error      TEXT,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    delivered_at    TIMESTAMPTZ
);

CREATE INDEX IF NOT EXISTS idx_webhook_deliveries_partner_created
    ON webhook_deliveries (partner_id, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_webhook_deliveries_attempt_id
    ON webhook_deliveries (attempt_id);

-- Link exam_attempts to partner integrations & external LMS/ATS identifiers
ALTER TABLE exam_attempts
    ADD COLUMN IF NOT EXISTS partner_id INTEGER REFERENCES partner_integrations(id) ON DELETE SET NULL;

ALTER TABLE exam_attempts
    ADD COLUMN IF NOT EXISTS external_session_id TEXT;

ALTER TABLE exam_attempts
    ADD COLUMN IF NOT EXISTS external_candidate_id TEXT;

CREATE INDEX IF NOT EXISTS idx_exam_attempts_partner_id
    ON exam_attempts (partner_id)
    WHERE partner_id IS NOT NULL;

-- =============================================================================
-- Phase 5: LMS Integration — LTI 1.3 Platforms & Launches (OIDC + AGS)
-- =============================================================================

CREATE TABLE IF NOT EXISTS lti_platforms (
    id              SERIAL PRIMARY KEY,
    name            TEXT NOT NULL,
    issuer          TEXT NOT NULL,
    client_id       TEXT NOT NULL,
    deployment_id   TEXT NOT NULL,
    auth_login_url  TEXT NOT NULL,
    auth_token_url  TEXT NOT NULL,
    jwks_url        TEXT NOT NULL,
    default_exam_id TEXT REFERENCES exams(id) ON DELETE SET NULL,
    is_active       BOOLEAN NOT NULL DEFAULT TRUE,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (issuer, client_id, deployment_id)
);

CREATE INDEX IF NOT EXISTS idx_lti_platforms_issuer_active
    ON lti_platforms (issuer, is_active);

CREATE TABLE IF NOT EXISTS lti_launches (
    id                SERIAL PRIMARY KEY,
    platform_id       INTEGER NOT NULL REFERENCES lti_platforms(id) ON DELETE CASCADE,
    attempt_id        INTEGER REFERENCES exam_attempts(id) ON DELETE SET NULL,
    lms_user_sub      TEXT NOT NULL,
    lms_user_email    TEXT,
    lms_roles         JSONB NOT NULL DEFAULT '[]'::jsonb,
    resource_link_id  TEXT,
    ags_lineitem_url  TEXT,
    ags_scope         JSONB NOT NULL DEFAULT '[]'::jsonb,
    grade_sync_status TEXT NOT NULL DEFAULT 'not_applicable',
    grade_sync_error  TEXT,
    grade_synced_at   TIMESTAMPTZ,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_lti_launches_attempt_id
    ON lti_launches (attempt_id)
    WHERE attempt_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_lti_launches_created_at
    ON lti_launches (created_at DESC, id DESC);

-- =============================================================================
-- Phase 6: Multi-Tenancy, Biometric Privacy Consent & Retention Governance
-- =============================================================================

CREATE TABLE IF NOT EXISTS organizations (
    id                        SERIAL PRIMARY KEY,
    slug                      TEXT UNIQUE NOT NULL,
    name                      TEXT NOT NULL,
    brand_color               TEXT NOT NULL DEFAULT '#2563eb',
    logo_url                  TEXT,
    proctoring_profile        TEXT NOT NULL DEFAULT 'balanced',
    retention_days            INTEGER NOT NULL DEFAULT 30 CHECK (retention_days >= 1),
    require_biometric_consent BOOLEAN NOT NULL DEFAULT TRUE,
    is_active                 BOOLEAN NOT NULL DEFAULT TRUE,
    created_at                TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

INSERT INTO organizations (slug, name)
VALUES ('default', 'Default Organization')
ON CONFLICT (slug) DO NOTHING;

ALTER TABLE users
    ADD COLUMN IF NOT EXISTS org_id INTEGER REFERENCES organizations(id) ON DELETE SET NULL;

ALTER TABLE exams
    ADD COLUMN IF NOT EXISTS org_id INTEGER REFERENCES organizations(id) ON DELETE SET NULL;

ALTER TABLE exam_attempts
    ADD COLUMN IF NOT EXISTS org_id INTEGER REFERENCES organizations(id) ON DELETE SET NULL;

ALTER TABLE partner_integrations
    ADD COLUMN IF NOT EXISTS org_id INTEGER REFERENCES organizations(id) ON DELETE SET NULL;

ALTER TABLE lti_platforms
    ADD COLUMN IF NOT EXISTS org_id INTEGER REFERENCES organizations(id) ON DELETE SET NULL;

CREATE INDEX IF NOT EXISTS idx_exams_org_id
    ON exams (org_id)
    WHERE org_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_exam_attempts_org_id
    ON exam_attempts (org_id)
    WHERE org_id IS NOT NULL;

CREATE TABLE IF NOT EXISTS biometric_consents (
    id              SERIAL PRIMARY KEY,
    attempt_id      INTEGER UNIQUE NOT NULL REFERENCES exam_attempts(id) ON DELETE CASCADE,
    user_id         TEXT NOT NULL,
    consent_version TEXT NOT NULL DEFAULT 'v1.0',
    accepted        BOOLEAN NOT NULL DEFAULT TRUE,
    ip_address      TEXT,
    user_agent      TEXT,
    consented_at    TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_biometric_consents_user_id
    ON biometric_consents (user_id);
