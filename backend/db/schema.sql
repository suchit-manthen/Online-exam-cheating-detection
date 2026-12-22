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

-- Exam attempts
CREATE TABLE IF NOT EXISTS exam_attempts (
    id                  SERIAL PRIMARY KEY,
    user_id             TEXT NOT NULL,
    exam_id             TEXT NOT NULL,
    status              TEXT NOT NULL DEFAULT 'ONGOING'
                        CHECK (status IN ('ONGOING', 'COMPLETED', 'FLAGGED', 'TERMINATED')),
    cheating_score      INTEGER NOT NULL DEFAULT 0,
    face_embedding      TEXT,
    started_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    last_heartbeat_at   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    ended_at            TIMESTAMPTZ
);

-- Safe migration for existing databases created before last_heartbeat_at existed
ALTER TABLE exam_attempts
    ADD COLUMN IF NOT EXISTS last_heartbeat_at TIMESTAMPTZ NOT NULL DEFAULT NOW();

CREATE INDEX IF NOT EXISTS idx_exam_attempts_status_heartbeat
    ON exam_attempts (status, last_heartbeat_at)
    WHERE status = 'ONGOING';

CREATE INDEX IF NOT EXISTS idx_exam_attempts_started_at
    ON exam_attempts (started_at DESC);

CREATE INDEX IF NOT EXISTS idx_exam_attempts_user_id
    ON exam_attempts (user_id);

-- Cheating events audit log
CREATE TABLE IF NOT EXISTS cheating_events (
    id              SERIAL PRIMARY KEY,
    attempt_id      INTEGER NOT NULL REFERENCES exam_attempts(id) ON DELETE CASCADE,
    event_type      TEXT NOT NULL,
    weight          INTEGER NOT NULL DEFAULT 1,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_cheating_events_attempt_created
    ON cheating_events (attempt_id, created_at);

-- Configurable event weights
CREATE TABLE IF NOT EXISTS event_weights (
    event_type      TEXT PRIMARY KEY,
    weight          INTEGER NOT NULL CHECK (weight >= 0)
);

INSERT INTO event_weights (event_type, weight) VALUES
    ('NO_FACE', 3),
    ('MULTIPLE_FACES', 5),
    ('LOOKING_LEFT', 2),
    ('LOOKING_RIGHT', 2),
    ('GAZE_LEFT', 2),
    ('GAZE_RIGHT', 2),
    ('PHONE_DETECTED', 5),
    ('TAB_SWITCH', 3),
    ('WINDOW_BLUR', 2),
    ('COPY_ATTEMPT', 4),
    ('PASTE_ATTEMPT', 4),
    ('COPY_PASTE', 4),
    ('DEVTOOLS_OPEN', 4),
    ('PAGE_EXIT', 3),
    ('FULLSCREEN_EXIT_WARNING', 2),
    ('FULLSCREEN_EXIT_REPEAT', 4),
    ('FULLSCREEN_TERMINATED', 15),
    ('IDENTITY_MISMATCH_WARNING', 3),
    ('FACE_MISMATCH', 5)
ON CONFLICT (event_type) DO NOTHING;

-- Questions & submissions (prepared for Phase 3 server-side grading)
CREATE TABLE IF NOT EXISTS questions (
    id              SERIAL PRIMARY KEY,
    exam_id         TEXT NOT NULL,
    prompt          TEXT NOT NULL,
    options         JSONB NOT NULL,
    correct_index   INTEGER NOT NULL,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS submissions (
    id              SERIAL PRIMARY KEY,
    attempt_id      INTEGER UNIQUE NOT NULL REFERENCES exam_attempts(id) ON DELETE CASCADE,
    answers         JSONB NOT NULL DEFAULT '{}'::jsonb,
    score           INTEGER,
    total_questions INTEGER,
    submitted_at    TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
