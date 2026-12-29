"""
Server-side exam catalog, question bank, and grading.
Reads from PostgreSQL (`exams` + `questions`) with a short TTL cache,
and falls back to the built-in default catalog if the DB is unavailable.
Correct answers stay strictly on the backend and are never exposed to clients.
"""
import copy
import hashlib
import json
import logging
import random
import re
import time
from threading import Lock

from psycopg2 import errors as pg_errors

from db.connection import db_cursor
from services.code_runner import CodeRunnerUnavailableError, run_code_test_cases

logger = logging.getLogger(__name__)

EXAM_ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9_-]{1,63}$")
VALID_QUESTION_TYPES = frozenset(
    {"mcq_single", "mcq_multi", "short_answer", "coding", "exercise_upload"}
)
SECRET_METADATA_KEYS = frozenset({"correct_indices", "expected_keywords"})
DEFAULT_MAX_FILE_MB = 5.0
MAX_ALLOWED_FILE_MB = 10.0


class ExamAlreadyExistsError(Exception):
    """Raised when attempting to create an exam with an ID that already exists."""


def validate_exam_id(exam_id):
    cleaned = str(exam_id or "").strip()
    if not EXAM_ID_PATTERN.match(cleaned):
        raise ValueError(
            "exam_id must be 2-64 characters matching ^[a-z0-9][a-z0-9_-]{1,63}$"
        )
    return cleaned


EXAMS = {
    "ai_exam_1": {
        "exam_id": "ai_exam_1",
        "title": "AI & Computer Science Fundamentals",
        "description": "Proctored multiple-choice assessment covering machine learning, computer vision, algorithms, and systems.",
        "duration_seconds": 1800,
        "is_active": True,
        "questions": [
            {
                "id": 1,
                "question": "What does CNN stand for in deep learning?",
                "options": [
                    "Convolutional Neural Network",
                    "Central Neural Node",
                    "Compact Network Node",
                    "Core Neural Network",
                ],
                "correct_index": 0,
            },
            {
                "id": 2,
                "question": "Which library is widely used for real-time computer vision tasks in Python?",
                "options": ["NumPy", "OpenCV", "Flask", "Pandas"],
                "correct_index": 1,
            },
            {
                "id": 3,
                "question": "Which regularization technique randomly deactivates neurons during training to reduce overfitting?",
                "options": ["Dropout", "Pooling", "Backpropagation", "Batching"],
                "correct_index": 0,
            },
            {
                "id": 4,
                "question": "What is the worst-case time complexity of binary search on a sorted array?",
                "options": ["O(n)", "O(log n)", "O(n log n)", "O(1)"],
                "correct_index": 1,
            },
            {
                "id": 5,
                "question": "Which HTTP status code indicates that a client request lacks valid authentication credentials?",
                "options": ["400 Bad Request", "401 Unauthorized", "403 Forbidden", "404 Not Found"],
                "correct_index": 1,
            },
            {
                "id": 6,
                "question": "In relational databases, what does an index primarily improve?",
                "options": [
                    "Query lookup speed",
                    "Network encryption",
                    "Disk compression ratio",
                    "Schema validation rules",
                ],
                "correct_index": 0,
            },
            {
                "id": 7,
                "question": "What is the primary purpose of cosine similarity in face recognition?",
                "options": [
                    "Resizing image frames",
                    "Measuring angular closeness between feature embeddings",
                    "Converting RGB images to grayscale",
                    "Compressing JPEG payloads",
                ],
                "correct_index": 1,
            },
            {
                "id": 8,
                "question": "Which data structure operates on a Last-In, First-Out (LIFO) principle?",
                "options": ["Queue", "Stack", "Hash Table", "Binary Heap"],
                "correct_index": 1,
            },
            {
                "id": 9,
                "question": "In supervised learning, what is a validation set primarily used for?",
                "options": [
                    "Tuning hyperparameters and evaluating generalization before final testing",
                    "Replacing the training dataset during gradient descent",
                    "Encrypting model weights for deployment",
                    "Removing missing columns from SQL tables",
                ],
                "correct_index": 0,
            },
            {
                "id": 10,
                "question": "Which security practice prevents SQL injection in PostgreSQL queries?",
                "options": [
                    "String concatenation with escape quotes",
                    "Parameterized queries with bind placeholders",
                    "Base64-encoding the entire SQL statement",
                    "Client-side input length checks only",
                ],
                "correct_index": 1,
            },
        ],
    },
    "fullstack_showcase_1": {
        "exam_id": "fullstack_showcase_1",
        "title": "Full-Stack & Algorithms Practical Assessment",
        "description": (
            "Multi-format engineering assessment featuring architecture MCQs, multi-select security controls, "
            "keyword and rubric-graded written responses, sandboxed Python & JavaScript coding with hidden tests, "
            "and a practical architecture upload."
        ),
        "duration_seconds": 2700,
        "is_active": True,
        "questions": [
            {
                "id": 1,
                "question": "Which PostgreSQL mechanism serializes concurrent transactions targeting the same logical key without locking an entire table?",
                "question_type": "mcq_single",
                "points": 2,
                "options": [
                    "pg_advisory_xact_lock(hashtext(key))",
                    "SET LOCAL enable_seqscan = off",
                    "VACUUM FULL on the target table",
                    "CREATE UNLOGGED TABLE per request",
                ],
                "correct_index": 0,
                "metadata": {},
            },
            {
                "id": 2,
                "question": "Why does an AI proctoring pipeline apply consecutive-frame hysteresis and wall-clock dwell thresholds before recording a soft behavioral violation?",
                "question_type": "mcq_single",
                "points": 2,
                "options": [
                    "To increase GPU memory usage during video decoding",
                    "To filter brief natural gestures (blinks, head scratches) and prevent false positives",
                    "To disable server-side JWT signature validation",
                    "To bypass browser fullscreen requirements",
                ],
                "correct_index": 1,
                "metadata": {},
            },
            {
                "id": 3,
                "question": "Which security controls strengthen JWT-based API authentication and webhook delivery? Select all that apply.",
                "question_type": "mcq_multi",
                "points": 3,
                "options": [
                    "Verifying HMAC-SHA256 signatures with constant-time comparison and a timestamp tolerance window",
                    "Storing plaintext API keys in client-side source bundles",
                    "Tracking revoked JWT IDs (jti) across server restarts",
                    "Stripping answer keys and hidden test cases from student API responses",
                ],
                "metadata": {"correct_indices": [0, 2, 3]},
            },
            {
                "id": 4,
                "question": "Explain why HTTP PUT is considered idempotent and how an idempotency key prevents duplicate writes during client retries.",
                "question_type": "short_answer",
                "points": 4,
                "options": [],
                "metadata": {
                    "expected_keywords": ["idempotent", "retry", "duplicate"],
                    "case_sensitive": False,
                    "max_length": 1000,
                    "rubric": "Explain idempotent semantics, safe network retries, and preventing duplicate side effects.",
                },
            },
            {
                "id": 5,
                "question": "Design a fault-tolerant webhook delivery pipeline that guarantees reliable event delivery with cryptographic verification, retry backoff, and auditability.",
                "question_type": "short_answer",
                "points": 5,
                "options": [],
                "metadata": {
                    "expected_keywords": [],
                    "case_sensitive": False,
                    "max_length": 3000,
                    "rubric": (
                        "Evaluate HMAC-SHA256 payload signing, replay-window timestamp checks, "
                        "non-blocking dispatch with exponential backoff, dead-letter tracking, and delivery audit logs."
                    ),
                },
            },
            {
                "id": 6,
                "question": (
                    "Two Sum (Python): Read a line of space-separated integers and a target integer on the second line from stdin. "
                    "Print the 0-based indices `i j` (`i < j`) of the first pair summing to target, or `-1` if no pair exists."
                ),
                "question_type": "coding",
                "points": 6,
                "options": [],
                "metadata": {
                    "language": "python",
                    "starter_code": (
                        "import sys\n\n"
                        "def solve():\n"
                        "    lines = [line.strip() for line in sys.stdin.read().splitlines() if line.strip()]\n"
                        "    if len(lines) < 2:\n"
                        "        print(-1)\n"
                        "        return\n"
                        "    nums = list(map(int, lines[0].split()))\n"
                        "    target = int(lines[1])\n"
                        "    # TODO: Find first pair (i < j) summing to target and print 'i j' or '-1'\n"
                        "    seen = {}\n"
                        "    for idx, value in enumerate(nums):\n"
                        "        complement = target - value\n"
                        "        if complement in seen:\n"
                        "            print(f\"{seen[complement]} {idx}\")\n"
                        "            return\n"
                        "        seen[value] = idx\n"
                        "    print(-1)\n\n"
                        "if __name__ == \"__main__\":\n"
                        "    solve()\n"
                    ),
                    "test_cases": [
                        {
                            "input": "2 7 11 15\n9\n",
                            "expected_output": "0 1",
                            "is_hidden": False,
                            "weight": 1.0,
                        },
                        {
                            "input": "3 2 4\n6\n",
                            "expected_output": "1 2",
                            "is_hidden": False,
                            "weight": 1.0,
                        },
                        {
                            "input": "-3 4 3 90\n0\n",
                            "expected_output": "0 2",
                            "is_hidden": True,
                            "weight": 1.5,
                        },
                        {
                            "input": "1 5 9\n20\n",
                            "expected_output": "-1",
                            "is_hidden": True,
                            "weight": 1.5,
                        },
                    ],
                },
            },
            {
                "id": 7,
                "question": (
                    "Balanced Brackets (JavaScript): Read a string of bracket characters (`()`, `[]`, `{}`) from stdin "
                    "and print `true` if every opening bracket is closed in the correct order, or `false` otherwise."
                ),
                "question_type": "coding",
                "points": 6,
                "options": [],
                "metadata": {
                    "language": "javascript",
                    "starter_code": (
                        "const fs = require('fs');\n"
                        "const input = fs.readFileSync(0, 'utf8').trim();\n\n"
                        "function isBalanced(str) {\n"
                        "  const pairs = { ')': '(', ']': '[', '}': '{' };\n"
                        "  const stack = [];\n"
                        "  for (const ch of str) {\n"
                        "    if (ch === '(' || ch === '[' || ch === '{') {\n"
                        "      stack.push(ch);\n"
                        "    } else if (pairs[ch]) {\n"
                        "      if (stack.pop() !== pairs[ch]) return false;\n"
                        "    }\n"
                        "  }\n"
                        "  return stack.length === 0;\n"
                        "}\n\n"
                        "console.log(isBalanced(input) ? 'true' : 'false');\n"
                    ),
                    "test_cases": [
                        {
                            "input": "({[]})\n",
                            "expected_output": "true",
                            "is_hidden": False,
                            "weight": 1.0,
                        },
                        {
                            "input": "([)]\n",
                            "expected_output": "false",
                            "is_hidden": False,
                            "weight": 1.0,
                        },
                        {
                            "input": "{[()()]}\n",
                            "expected_output": "true",
                            "is_hidden": True,
                            "weight": 1.5,
                        },
                        {
                            "input": "(((\n",
                            "expected_output": "false",
                            "is_hidden": True,
                            "weight": 1.5,
                        },
                    ],
                },
            },
            {
                "id": 8,
                "question": (
                    "Architecture Artifact Upload: Upload a concise architecture brief or system diagram explaining how you "
                    "would scale a proctored exam platform with PostgreSQL, Redis, and S3-compatible snapshot storage."
                ),
                "question_type": "exercise_upload",
                "points": 5,
                "options": [],
                "metadata": {
                    "instructions": (
                        "Attach a PDF, Markdown, TXT, or PNG artifact (up to 5 MB) or summarize your deployment "
                        "topology in the notes field."
                    ),
                    "allowed_extensions": [".pdf", ".md", ".txt", ".png"],
                    "max_file_mb": 5.0,
                },
            },
        ],
    },
}

# Backwards-compatible alias
DEFAULT_QUESTIONS = {k: v["questions"] for k, v in EXAMS.items()}

_CACHE_TTL_SECONDS = 60.0
_cache_lock = Lock()
_exam_cache = {}  # exam_id -> (ts, exam_dict)
_catalog_cache = None  # (ts, list_of_exams)


def invalidate_exam_cache(exam_id=None):
    global _catalog_cache
    with _cache_lock:
        _catalog_cache = None
        if exam_id is None:
            _exam_cache.clear()
        else:
            _exam_cache.pop(exam_id, None)


def seed_default_exams():
    """Idempotently seed built-in exams + questions into PostgreSQL."""
    with db_cursor(commit=True) as cur:
        for exam in EXAMS.values():
            cur.execute(
                """
                INSERT INTO exams (id, title, description, duration_seconds, is_active, pool_size, shuffle_options)
                VALUES (%s, %s, %s, %s, TRUE, %s, %s)
                ON CONFLICT (id) DO NOTHING
                """,
                (
                    exam["exam_id"],
                    exam["title"],
                    exam["description"],
                    int(exam["duration_seconds"]),
                    exam.get("pool_size"),
                    bool(exam.get("shuffle_options", False)),
                ),
            )
            cur.execute("SELECT id FROM exams WHERE id = %s FOR UPDATE", (exam["exam_id"],))
            cur.execute("SELECT COUNT(*) FROM questions WHERE exam_id = %s", (exam["exam_id"],))
            if cur.fetchone()[0] == 0:
                for q in exam["questions"]:
                    cur.execute(
                        """
                        INSERT INTO questions (exam_id, prompt, options, correct_index, question_type, points, metadata)
                        VALUES (%s, %s, %s, %s, %s, %s, %s)
                        """,
                        (
                            exam["exam_id"],
                            q["question"],
                            json.dumps(q.get("options", [])),
                            q.get("correct_index"),
                            q.get("question_type", "mcq_single"),
                            int(q.get("points", 1)),
                            json.dumps(q.get("metadata", {})),
                        ),
                    )
    invalidate_exam_cache()


def _normalize_question_record(raw_q):
    q_type = str(raw_q.get("question_type") or "mcq_single")
    points = int(raw_q.get("points") if raw_q.get("points") is not None else 1)
    options = raw_q.get("options")
    if isinstance(options, str):
        options = json.loads(options)
    if not isinstance(options, list):
        options = []
    metadata = raw_q.get("metadata")
    if isinstance(metadata, str):
        metadata = json.loads(metadata)
    if not isinstance(metadata, dict):
        metadata = {}

    normalized = {
        "id": raw_q.get("id"),
        "question": raw_q.get("question") or raw_q.get("prompt") or "",
        "question_type": q_type,
        "points": points,
        "options": list(options),
        "metadata": copy.deepcopy(metadata),
    }
    if raw_q.get("correct_index") is not None:
        normalized["correct_index"] = int(raw_q["correct_index"])
    return normalized


def _load_exam_from_db(exam_id):
    now = time.monotonic()
    with _cache_lock:
        cached = _exam_cache.get(exam_id)
        if cached and now - cached[0] < _CACHE_TTL_SECONDS:
            return cached[1]

    try:
        with db_cursor() as cur:
            cur.execute(
                """
                SELECT id, title, description, duration_seconds, is_active, pool_size, shuffle_options
                FROM exams
                WHERE id = %s
                """,
                (exam_id,),
            )
            row = cur.fetchone()
            if not row:
                return None

            cur.execute(
                """
                SELECT id, prompt, options, correct_index, question_type, points, metadata
                FROM questions
                WHERE exam_id = %s
                ORDER BY id
                """,
                (exam_id,),
            )
            q_rows = cur.fetchall()
            questions = []
            for qr in q_rows:
                opts = qr[2] if isinstance(qr[2], list) else (json.loads(qr[2]) if qr[2] else [])
                meta = qr[6] if isinstance(qr[6], dict) else (json.loads(qr[6]) if qr[6] else {})
                questions.append(
                    _normalize_question_record({
                        "id": qr[0],
                        "question": qr[1],
                        "options": opts,
                        "correct_index": qr[3],
                        "question_type": qr[4] or "mcq_single",
                        "points": qr[5] if qr[5] is not None else 1,
                        "metadata": meta,
                    })
                )

            exam = {
                "exam_id": row[0],
                "title": row[1],
                "description": row[2],
                "duration_seconds": int(row[3]),
                "is_active": bool(row[4]),
                "pool_size": int(row[5]) if row[5] is not None else None,
                "shuffle_options": bool(row[6]),
                "questions": questions,
            }
            with _cache_lock:
                _exam_cache[exam_id] = (now, exam)
            return exam
    except Exception as exc:  # noqa: BLE001
        logger.debug("Exam DB lookup failed for %s (%s); using built-in fallback", exam_id, exc)
        return None


def list_available_exams(include_inactive=False):
    global _catalog_cache
    now = time.monotonic()
    if not include_inactive:
        with _cache_lock:
            if _catalog_cache and now - _catalog_cache[0] < _CACHE_TTL_SECONDS:
                return _catalog_cache[1]

    try:
        with db_cursor() as cur:
            where = "" if include_inactive else "WHERE e.is_active = TRUE"
            cur.execute(
                f"""
                SELECT e.id, e.title, e.description, e.duration_seconds, e.is_active,
                       e.pool_size, e.shuffle_options, COUNT(q.id) AS question_count
                FROM exams e
                LEFT JOIN questions q ON q.exam_id = e.id
                {where}
                GROUP BY e.id
                ORDER BY e.created_at DESC, e.id ASC
                """
            )
            rows = cur.fetchall()
            has_any_rows = bool(rows)
            if not has_any_rows:
                cur.execute("SELECT 1 FROM exams LIMIT 1")
                has_any_rows = cur.fetchone() is not None

            if has_any_rows:
                items = [
                    {
                        "exam_id": r[0],
                        "title": r[1],
                        "description": r[2],
                        "duration_seconds": int(r[3]),
                        "is_active": bool(r[4]),
                        "pool_size": int(r[5]) if r[5] is not None else None,
                        "shuffle_options": bool(r[6]),
                        "question_count": int(r[7]),
                    }
                    for r in rows
                ]
                if not include_inactive:
                    with _cache_lock:
                        _catalog_cache = (now, items)
                return items
    except Exception as exc:  # noqa: BLE001
        logger.debug("Exam catalog DB query failed (%s); using built-in fallback", exc)

    return [
        {
            "exam_id": exam["exam_id"],
            "title": exam["title"],
            "description": exam["description"],
            "duration_seconds": exam["duration_seconds"],
            "is_active": bool(exam.get("is_active", True)),
            "pool_size": exam.get("pool_size"),
            "shuffle_options": bool(exam.get("shuffle_options", False)),
            "question_count": len(exam["questions"]),
        }
        for exam in EXAMS.values()
        if include_inactive or exam.get("is_active", True)
    ]


def _resolve_exam(exam_id):
    if not isinstance(exam_id, str) or not exam_id.strip():
        return None
    cleaned = exam_id.strip()
    db_exam = _load_exam_from_db(cleaned)
    if db_exam is not None:
        return db_exam
    return EXAMS.get(cleaned)


def exam_exists(exam_id, require_active=True):
    exam = _resolve_exam(exam_id)
    if exam is None:
        return False
    return bool(exam.get("is_active", True)) if require_active else True


def get_exam_metadata(exam_id):
    exam = _resolve_exam(exam_id)
    if exam is None:
        return None
    total_q = len(exam["questions"])
    pool_size = exam.get("pool_size")
    effective_count = (
        int(pool_size) if pool_size is not None and 0 < int(pool_size) < total_q else total_q
    )
    return {
        "exam_id": exam["exam_id"],
        "title": exam["title"],
        "description": exam["description"],
        "duration_seconds": exam["duration_seconds"],
        "is_active": bool(exam.get("is_active", True)),
        "pool_size": pool_size,
        "shuffle_options": bool(exam.get("shuffle_options", False)),
        "total_question_count": total_q,
        "question_count": effective_count,
    }


def _strip_answer_keys(question):
    cleaned = {k: v for k, v in question.items() if k != "correct_index"}
    meta = copy.deepcopy(cleaned.get("metadata") or {})
    for secret_key in SECRET_METADATA_KEYS:
        meta.pop(secret_key, None)
    raw_tcs = meta.get("test_cases")
    if isinstance(raw_tcs, list):
        sample_tcs = [
            tc
            for tc in raw_tcs
            if isinstance(tc, dict) and not tc.get("is_hidden") and not tc.get("hidden")
        ]
        hidden_count = sum(
            1
            for tc in raw_tcs
            if isinstance(tc, dict) and (tc.get("is_hidden") or tc.get("hidden"))
        )
        meta["test_cases"] = sample_tcs
        if cleaned.get("question_type") == "coding":
            meta["sample_test_cases"] = copy.deepcopy(sample_tcs)
            meta["hidden_test_count"] = hidden_count
            cleaned["sample_test_cases"] = copy.deepcopy(sample_tcs)
            cleaned["hidden_test_count"] = hidden_count
    elif cleaned.get("question_type") == "coding":
        cleaned["sample_test_cases"] = []
        cleaned["hidden_test_count"] = 0
    cleaned["metadata"] = meta
    return cleaned


def _apply_attempt_selection(exam, raw_questions, attempt_id=None):
    questions = [_normalize_question_record(q) for q in raw_questions]

    pool_size = exam.get("pool_size")
    if attempt_id is not None and pool_size is not None:
        pool_n = int(pool_size)
        if 0 < pool_n < len(questions):
            seed_bytes = hashlib.sha256(
                f"pool:{exam['exam_id']}:{attempt_id}".encode("utf-8")
            ).digest()
            rng = random.Random(seed_bytes)
            picked_indices = rng.sample(range(len(questions)), pool_n)
            questions = [questions[i] for i in picked_indices]

    if attempt_id is not None and exam.get("shuffle_options"):
        for q in questions:
            q_type = q.get("question_type", "mcq_single")
            opts = q.get("options") or []
            if q_type in ("mcq_single", "mcq_multi") and len(opts) >= 2:
                opt_seed = hashlib.sha256(
                    f"opts:{exam['exam_id']}:{attempt_id}:{q.get('id')}".encode("utf-8")
                ).digest()
                opt_rng = random.Random(opt_seed)
                perm = list(range(len(opts)))
                opt_rng.shuffle(perm)
                inv = {old_i: new_i for new_i, old_i in enumerate(perm)}
                q["options"] = [opts[i] for i in perm]
                if q_type == "mcq_single" and q.get("correct_index") is not None:
                    old_idx = int(q["correct_index"])
                    if old_idx in inv:
                        q["correct_index"] = inv[old_idx]
                elif q_type == "mcq_multi":
                    old_indices = (q.get("metadata") or {}).get("correct_indices") or []
                    q["metadata"]["correct_indices"] = sorted(
                        inv[int(i)] for i in old_indices if int(i) in inv
                    )

    return questions


def get_exam_questions(exam_id, include_answers=False, attempt_id=None):
    exam = _resolve_exam(exam_id)
    if exam is None:
        return None
    selected = _apply_attempt_selection(exam, exam["questions"], attempt_id=attempt_id)
    if include_answers:
        return selected
    return [_strip_answer_keys(q) for q in selected]


def get_exam_detail(exam_id, include_answers=True):
    exam = _resolve_exam(exam_id)
    if exam is None:
        return None
    questions = get_exam_questions(exam_id, include_answers=include_answers) or []
    return {
        "exam_id": exam["exam_id"],
        "title": exam["title"],
        "description": exam["description"],
        "duration_seconds": exam["duration_seconds"],
        "is_active": bool(exam.get("is_active", True)),
        "pool_size": exam.get("pool_size"),
        "shuffle_options": bool(exam.get("shuffle_options", False)),
        "question_count": len(questions),
        "questions": questions,
    }


def _is_int_like(value):
    if isinstance(value, bool) or value is None:
        return False
    try:
        int(value)
        return True
    except (TypeError, ValueError):
        return False


def _validate_exam_payload(
    exam_id,
    title,
    description,
    duration_seconds,
    questions,
    pool_size=None,
    shuffle_options=False,
):
    cleaned_id = validate_exam_id(exam_id)
    cleaned_title = str(title or "").strip()
    if not cleaned_title:
        raise ValueError("title is required")
    if len(cleaned_title) > 200:
        raise ValueError("title must not exceed 200 characters")

    if isinstance(duration_seconds, bool) or duration_seconds is None:
        raise ValueError("duration_seconds must be an integer between 60 and 14400")
    try:
        duration = int(duration_seconds)
    except (TypeError, ValueError) as exc:
        raise ValueError("duration_seconds must be an integer between 60 and 14400") from exc
    if duration < 60 or duration > 14400:
        raise ValueError("duration_seconds must be between 60 and 14400")

    cleaned_pool_size = None
    if pool_size is not None and str(pool_size).strip() != "":
        if isinstance(pool_size, bool):
            raise ValueError("pool_size must be a positive integer")
        try:
            cleaned_pool_size = int(pool_size)
        except (TypeError, ValueError) as exc:
            raise ValueError("pool_size must be a positive integer") from exc
        if cleaned_pool_size < 1:
            raise ValueError("pool_size must be at least 1")

    cleaned_shuffle = bool(shuffle_options)

    q_list = questions if isinstance(questions, list) else []
    normalized_questions = []
    for idx, q in enumerate(q_list):
        if not isinstance(q, dict):
            raise ValueError(f"Question {idx + 1} must be an object")  # noqa: TRY004

        prompt = str(q.get("question") or q.get("prompt") or "").strip()
        if not prompt:
            raise ValueError(f"Question {idx + 1} prompt is required")

        q_type = str(q.get("question_type") or "mcq_single").strip()
        if q_type not in VALID_QUESTION_TYPES:
            raise ValueError(
                f"Question {idx + 1} has invalid question_type '{q_type}'"
            )

        raw_points = q.get("points", 1)
        if raw_points is None:
            raw_points = 1
        if isinstance(raw_points, bool):
            raise ValueError(f"Question {idx + 1} points must be an integer")  # noqa: TRY004
        try:
            points = int(raw_points)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"Question {idx + 1} points must be an integer") from exc
        if points < 1 or points > 1000:
            raise ValueError(f"Question {idx + 1} points must be between 1 and 1000")

        raw_meta = q.get("metadata")
        if raw_meta is not None and not isinstance(raw_meta, dict):
            raise ValueError(f"Question {idx + 1} metadata must be an object")
        meta = copy.deepcopy(raw_meta) if isinstance(raw_meta, dict) else {}

        if q_type == "mcq_single":
            options = q.get("options")
            correct_idx = q.get("correct_index")
            if not isinstance(options, list) or len(options) < 2:
                raise ValueError(f"Question {idx + 1} must have at least 2 options")
            cleaned_opts = [str(o).strip() for o in options]
            if any(not opt for opt in cleaned_opts):
                raise ValueError(f"Question {idx + 1} options must be non-empty")
            if isinstance(correct_idx, bool):
                raise ValueError(f"Question {idx + 1} correct_index must be an integer")  # noqa: TRY004
            try:
                c_idx = int(correct_idx)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"Question {idx + 1} correct_index must be an integer") from exc
            if c_idx < 0 or c_idx >= len(cleaned_opts):
                raise ValueError(f"Question {idx + 1} correct_index is out of bounds")
            normalized_questions.append((prompt, cleaned_opts, c_idx, q_type, points, meta))

        elif q_type == "mcq_multi":
            options = q.get("options")
            if not isinstance(options, list) or len(options) < 2:
                raise ValueError(f"Question {idx + 1} must have at least 2 options")
            cleaned_opts = [str(o).strip() for o in options]
            if any(not opt for opt in cleaned_opts):
                raise ValueError(f"Question {idx + 1} options must be non-empty")

            raw_ci = q.get("correct_indices")
            if raw_ci is None:
                raw_ci = meta.get("correct_indices")
            if not isinstance(raw_ci, list) or len(raw_ci) == 0:
                raise ValueError(
                    f"Question {idx + 1} (mcq_multi) requires at least one correct_indices entry"
                )
            parsed_ci = []
            for item in raw_ci:
                if not _is_int_like(item):
                    raise ValueError(
                        f"Question {idx + 1} correct_indices entries must be integers"
                    )
                val = int(item)
                if val < 0 or val >= len(cleaned_opts):
                    raise ValueError(
                        f"Question {idx + 1} correct_indices entry {val} is out of bounds"
                    )
                parsed_ci.append(val)
            meta["correct_indices"] = sorted(set(parsed_ci))
            normalized_questions.append((prompt, cleaned_opts, None, q_type, points, meta))

        elif q_type == "short_answer":
            kw_raw = q.get("expected_keywords")
            if kw_raw is None:
                kw_raw = meta.get("expected_keywords", [])
            if isinstance(kw_raw, str):
                keywords = [k.strip() for k in kw_raw.split(",") if k.strip()]
            elif isinstance(kw_raw, list):
                keywords = [str(k).strip() for k in kw_raw if str(k).strip()]
            else:
                raise ValueError(f"Question {idx + 1} expected_keywords must be a list or string")
            meta["expected_keywords"] = keywords

            cs_raw = q.get("case_sensitive")
            if cs_raw is None:
                cs_raw = meta.get("case_sensitive", False)
            meta["case_sensitive"] = bool(cs_raw)

            rubric = q.get("rubric") if q.get("rubric") is not None else meta.get("rubric", "")
            meta["rubric"] = str(rubric or "").strip()[:2000]

            max_len_raw = q.get("max_length") if q.get("max_length") is not None else meta.get("max_length", 2000)
            if not _is_int_like(max_len_raw):
                raise ValueError(f"Question {idx + 1} max_length must be an integer")
            max_len = int(max_len_raw)
            if max_len < 50 or max_len > 20000:
                raise ValueError(f"Question {idx + 1} max_length must be between 50 and 20000")
            meta["max_length"] = max_len
            normalized_questions.append((prompt, [], None, q_type, points, meta))

        elif q_type == "exercise_upload":
            instructions = (
                q.get("instructions")
                if q.get("instructions") is not None
                else meta.get("instructions", "")
            )
            meta["instructions"] = str(instructions or "").strip()[:4000]

            exts_raw = (
                q.get("allowed_extensions")
                if q.get("allowed_extensions") is not None
                else meta.get("allowed_extensions", [])
            )
            if isinstance(exts_raw, str):
                exts_list = [e.strip() for e in exts_raw.split(",") if e.strip()]
            elif isinstance(exts_raw, list):
                exts_list = [str(e).strip() for e in exts_raw if str(e).strip()]
            else:
                raise ValueError(
                    f"Question {idx + 1} allowed_extensions must be a list or comma-separated string"
                )
            cleaned_exts = []
            for ext in exts_list:
                norm_ext = ext.lower() if ext.startswith(".") else f".{ext.lower()}"
                if len(norm_ext) <= 16:
                    cleaned_exts.append(norm_ext)
            meta["allowed_extensions"] = cleaned_exts

            max_mb_raw = (
                q.get("max_file_mb")
                if q.get("max_file_mb") is not None
                else meta.get("max_file_mb", DEFAULT_MAX_FILE_MB)
            )
            if isinstance(max_mb_raw, bool):
                raise ValueError(f"Question {idx + 1} max_file_mb must be a number")
            try:
                max_mb = float(max_mb_raw)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"Question {idx + 1} max_file_mb must be a number") from exc
            if max_mb < 0.5 or max_mb > MAX_ALLOWED_FILE_MB:
                raise ValueError(
                    f"Question {idx + 1} max_file_mb must be between 0.5 and {MAX_ALLOWED_FILE_MB}"
                )
            meta["max_file_mb"] = max_mb
            normalized_questions.append((prompt, [], None, q_type, points, meta))

        elif q_type == "coding":
            lang = q.get("language") if q.get("language") is not None else meta.get("language", "python")
            meta["language"] = (str(lang or "python").strip() or "python")[:32]
            starter = (
                q.get("starter_code")
                if q.get("starter_code") is not None
                else meta.get("starter_code", "")
            )
            meta["starter_code"] = str(starter or "")
            tcs = q.get("test_cases") if q.get("test_cases") is not None else meta.get("test_cases", [])
            if not isinstance(tcs, list):
                raise ValueError(f"Question {idx + 1} test_cases must be a list")
            cleaned_tcs = []
            for tc in tcs:
                if not isinstance(tc, dict):
                    continue
                try:
                    w_val = float(tc.get("weight", 1.0) if tc.get("weight") is not None else 1.0)
                except (TypeError, ValueError):
                    w_val = 1.0
                if w_val <= 0:
                    w_val = 1.0
                cleaned_tcs.append({
                    "input": str(tc.get("input") or ""),
                    "expected_output": str(tc.get("expected_output") or ""),
                    "is_hidden": bool(tc.get("is_hidden") or tc.get("hidden")),
                    "weight": w_val,
                })
            meta["test_cases"] = cleaned_tcs
            normalized_questions.append((prompt, [], None, q_type, points, meta))

    if not normalized_questions:
        raise ValueError("At least one question is required")

    cleaned_desc = str(description or "").strip()
    return (
        cleaned_id,
        cleaned_title,
        cleaned_desc,
        duration,
        normalized_questions,
        cleaned_pool_size,
        cleaned_shuffle,
    )


def create_exam_with_questions(
    exam_id,
    title,
    description="",
    duration_seconds=1800,
    questions=None,
    pool_size=None,
    shuffle_options=False,
):
    """Create a new exam and its question set in PostgreSQL without overwriting existing exams."""
    (
        cleaned_id,
        cleaned_title,
        cleaned_desc,
        duration,
        normalized_questions,
        cleaned_pool_size,
        cleaned_shuffle,
    ) = _validate_exam_payload(
        exam_id,
        title,
        description,
        duration_seconds,
        questions,
        pool_size=pool_size,
        shuffle_options=shuffle_options,
    )

    try:
        with db_cursor(commit=True) as cur:
            cur.execute(
                """
                INSERT INTO exams (id, title, description, duration_seconds, is_active, pool_size, shuffle_options)
                VALUES (%s, %s, %s, %s, TRUE, %s, %s)
                """,
                (cleaned_id, cleaned_title, cleaned_desc, duration, cleaned_pool_size, cleaned_shuffle),
            )
            for prompt, opts, c_idx, q_type, points, meta in normalized_questions:
                cur.execute(
                    """
                    INSERT INTO questions (exam_id, prompt, options, correct_index, question_type, points, metadata)
                    VALUES (%s, %s, %s, %s, %s, %s, %s)
                    """,
                    (
                        cleaned_id,
                        prompt,
                        json.dumps(opts),
                        c_idx,
                        q_type,
                        points,
                        json.dumps(meta),
                    ),
                )
    except pg_errors.UniqueViolation as exc:
        raise ExamAlreadyExistsError(f"Exam '{cleaned_id}' already exists") from exc

    invalidate_exam_cache(cleaned_id)
    return {
        "exam_id": cleaned_id,
        "title": cleaned_title,
        "description": cleaned_desc,
        "duration_seconds": duration,
        "is_active": True,
        "pool_size": cleaned_pool_size,
        "shuffle_options": cleaned_shuffle,
        "question_count": len(normalized_questions),
    }


def update_exam_with_questions(
    exam_id,
    title,
    description="",
    duration_seconds=1800,
    questions=None,
    is_active=None,
    pool_size=None,
    shuffle_options=False,
):
    """Update an existing exam and replace its question set in PostgreSQL."""
    (
        cleaned_id,
        cleaned_title,
        cleaned_desc,
        duration,
        normalized_questions,
        cleaned_pool_size,
        cleaned_shuffle,
    ) = _validate_exam_payload(
        exam_id,
        title,
        description,
        duration_seconds,
        questions,
        pool_size=pool_size,
        shuffle_options=shuffle_options,
    )

    with db_cursor(commit=True) as cur:
        cur.execute("SELECT is_active FROM exams WHERE id = %s FOR UPDATE", (cleaned_id,))
        existing = cur.fetchone()
        if existing is None:
            raise LookupError(f"Exam '{cleaned_id}' not found")

        active_flag = bool(existing[0]) if is_active is None else bool(is_active)
        cur.execute(
            """
            UPDATE exams
            SET title = %s,
                description = %s,
                duration_seconds = %s,
                is_active = %s,
                pool_size = %s,
                shuffle_options = %s
            WHERE id = %s
            """,
            (
                cleaned_title,
                cleaned_desc,
                duration,
                active_flag,
                cleaned_pool_size,
                cleaned_shuffle,
                cleaned_id,
            ),
        )
        cur.execute("DELETE FROM questions WHERE exam_id = %s", (cleaned_id,))
        for prompt, opts, c_idx, q_type, points, meta in normalized_questions:
            cur.execute(
                """
                INSERT INTO questions (exam_id, prompt, options, correct_index, question_type, points, metadata)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    cleaned_id,
                    prompt,
                    json.dumps(opts),
                    c_idx,
                    q_type,
                    points,
                    json.dumps(meta),
                ),
            )

    invalidate_exam_cache(cleaned_id)
    return {
        "exam_id": cleaned_id,
        "title": cleaned_title,
        "description": cleaned_desc,
        "duration_seconds": duration,
        "is_active": active_flag,
        "pool_size": cleaned_pool_size,
        "shuffle_options": cleaned_shuffle,
        "question_count": len(normalized_questions),
    }


def deactivate_exam(exam_id):
    """Soft-deactivate an exam (is_active = FALSE) and invalidate caches."""
    cleaned_id = str(exam_id or "").strip()
    if not cleaned_id:
        return False

    with db_cursor(commit=True) as cur:
        cur.execute(
            """
            UPDATE exams
            SET is_active = FALSE
            WHERE id = %s
            RETURNING id
            """,
            (cleaned_id,),
        )
        updated = cur.fetchone() is not None

    if updated:
        invalidate_exam_cache(cleaned_id)
    return updated


def validate_submission_attachments(exam_id, answers, attempt_id=None):
    """Validate bounded size and allowed extensions for exercise_upload answers."""
    if not isinstance(answers, dict) or not answers:
        return
    questions = get_exam_questions(exam_id, include_answers=True, attempt_id=attempt_id)
    if not questions:
        return

    for idx, q in enumerate(questions):
        ans = answers.get(str(idx))
        if ans is None:
            ans = answers.get(idx)
        if not isinstance(ans, dict):
            continue
        meta = q.get("metadata") or {}
        max_mb = float(meta.get("max_file_mb") or DEFAULT_MAX_FILE_MB)
        max_bytes = int(min(max_mb, MAX_ALLOWED_FILE_MB) * 1024 * 1024)
        allowed_exts = [str(e).lower() for e in (meta.get("allowed_extensions") or [])]

        data_uri = ans.get("data_uri") or ans.get("file_data")
        file_name = str(ans.get("file_name") or "").strip()

        if allowed_exts and (file_name or (isinstance(data_uri, str) and data_uri)):
            if not file_name:
                raise ValueError(
                    f"Question {idx + 1}: file_name is required when attaching a file (permitted: {', '.join(allowed_exts)})"
                )
            lower_name = file_name.lower()
            if not any(lower_name.endswith(ext) for ext in allowed_exts):
                raise ValueError(
                    f"Question {idx + 1}: file extension not allowed (permitted: {', '.join(allowed_exts)})"
                )

        if isinstance(data_uri, str) and data_uri:
            b64_part = data_uri.split(",", 1)[1] if "," in data_uri else data_uri
            approx_bytes = (len(b64_part) * 3) // 4
            if approx_bytes > max_bytes:
                raise ValueError(
                    f"Question {idx + 1}: attached file exceeds {max_mb:g} MB limit"
                )


def grade_exam_answers(exam_id, answers, attempt_id=None):
    """Grade mixed-type answers server-side while preserving legacy MCQ output fields."""
    questions = get_exam_questions(exam_id, include_answers=True, attempt_id=attempt_id)
    if questions is None:
        raise LookupError(f"Exam not found: {exam_id}")
    if not isinstance(answers, dict):
        answers = {}

    correct = 0
    answered = 0
    earned_points = 0.0
    max_points = 0.0
    has_pending_manual = False
    question_grades = {}

    for idx, q in enumerate(questions):
        q_type = q.get("question_type") or "mcq_single"
        q_points = float(q.get("points") if q.get("points") is not None else 1)
        max_points += q_points

        raw_ans = answers.get(str(idx))
        if raw_ans is None:
            raw_ans = answers.get(idx)

        q_earned = 0.0
        q_status = "auto_graded"
        feedback = ""
        test_results_summary = None

        if q_type == "mcq_single":
            if _is_int_like(raw_ans):
                selected_idx = int(raw_ans)
                opts = q.get("options") or []
                if 0 <= selected_idx < len(opts):
                    answered += 1
                    if selected_idx == q.get("correct_index"):
                        correct += 1
                        q_earned = q_points

        elif q_type == "mcq_multi":
            opts = q.get("options") or []
            num_opts = len(opts)
            correct_set = {
                int(x)
                for x in ((q.get("metadata") or {}).get("correct_indices") or [])
                if _is_int_like(x)
            }
            selected_set = set()
            if isinstance(raw_ans, list):
                for item in raw_ans:
                    if _is_int_like(item):
                        val = int(item)
                        if 0 <= val < num_opts:
                            selected_set.add(val)
            if selected_set:
                answered += 1
            if correct_set:
                if selected_set == correct_set:
                    correct += 1
                    q_earned = q_points
                elif selected_set:
                    hits = len(selected_set & correct_set)
                    misses = len(selected_set - correct_set)
                    raw_ratio = (hits - misses) / len(correct_set)
                    q_earned = round(max(0.0, raw_ratio) * q_points, 2)

        elif q_type == "short_answer":
            if isinstance(raw_ans, dict):
                text = str(raw_ans.get("text") or raw_ans.get("answer") or "").strip()
            elif isinstance(raw_ans, str):
                text = raw_ans.strip()
            else:
                text = ""
            if text:
                answered += 1

            meta = q.get("metadata") or {}
            keywords = [str(k).strip() for k in (meta.get("expected_keywords") or []) if str(k).strip()]
            if keywords:
                case_sensitive = bool(meta.get("case_sensitive", False))
                haystack = text if case_sensitive else text.lower()
                matched = sum(
                    1
                    for kw in keywords
                    if (kw if case_sensitive else kw.lower()) in haystack
                )
                q_earned = round((matched / len(keywords)) * q_points, 2)
                if matched == len(keywords):
                    correct += 1
                feedback = f"Matched {matched}/{len(keywords)} expected keyword(s)"
            else:
                q_status = "pending_manual"
                has_pending_manual = True

        elif q_type == "exercise_upload":
            if isinstance(raw_ans, dict):
                has_notes = bool(str(raw_ans.get("notes") or raw_ans.get("text") or "").strip())
                has_file = bool(raw_ans.get("file_name") or raw_ans.get("data_uri"))
                if has_notes or has_file:
                    answered += 1
            elif isinstance(raw_ans, str) and raw_ans.strip():
                answered += 1
            q_status = "pending_manual"
            has_pending_manual = True

        elif q_type == "coding":
            if isinstance(raw_ans, dict):
                code = str(raw_ans.get("code") or "")
                ans_lang = str(raw_ans.get("language") or "").strip()
            elif isinstance(raw_ans, str):
                code = raw_ans
                ans_lang = ""
            else:
                code = ""
                ans_lang = ""
            if code.strip():
                answered += 1

            meta = q.get("metadata") or {}
            raw_tcs = meta.get("test_cases") if isinstance(meta.get("test_cases"), list) else []
            test_cases = [tc for tc in raw_tcs if isinstance(tc, dict)]

            if not test_cases:
                q_status = "pending_manual"
                has_pending_manual = True
            elif not code.strip():
                q_status = "auto_graded"
                q_earned = 0.0
                feedback = "No code submitted"
                test_results_summary = {
                    "backend": "none",
                    "passed": 0,
                    "total": len(test_cases),
                    "earned_weight": 0.0,
                    "total_weight": float(
                        sum(float(tc.get("weight", 1.0) or 1.0) for tc in test_cases)
                    ),
                    "results": [],
                }
            else:
                language = ans_lang or str(meta.get("language") or "python").strip() or "python"
                try:
                    run_res = run_code_test_cases(
                        language=language,
                        source_code=code,
                        test_cases=test_cases,
                        include_hidden=True,
                    )
                    total_w = float(run_res.get("total_weight") or 0.0)
                    earned_w = float(run_res.get("earned_weight") or 0.0)
                    passed_cnt = int(run_res.get("passed") or 0)
                    total_cnt = int(run_res.get("total") or len(test_cases))
                    if total_w > 0:
                        q_earned = round((earned_w / total_w) * q_points, 2)
                    elif total_cnt > 0:
                        q_earned = round((passed_cnt / total_cnt) * q_points, 2)
                    if total_cnt > 0 and passed_cnt == total_cnt:
                        correct += 1
                    q_status = "auto_graded"
                    feedback = f"Passed {passed_cnt}/{total_cnt} test case(s)"
                    test_results_summary = run_res
                except (CodeRunnerUnavailableError, ValueError) as exc:
                    logger.warning(
                        "Coding auto-grader unavailable for exam %s question %s (%s); falling back to manual review",
                        exam_id,
                        idx,
                        exc,
                    )
                    q_status = "pending_manual"
                    has_pending_manual = True
                    feedback = "Auto-grader unavailable; queued for manual review"

        earned_points += q_earned
        grade_entry = {
            "question_id": q.get("id"),
            "question_type": q_type,
            "earned_points": round(q_earned, 2),
            "max_points": round(q_points, 2),
            "status": q_status,
            "feedback": feedback,
        }
        if test_results_summary is not None:
            grade_entry["test_results"] = test_results_summary
        question_grades[str(idx)] = grade_entry

    total = len(questions)
    earned_points = round(earned_points, 2)
    max_points = round(max_points, 2)
    percentage = round((earned_points / max_points) * 100, 1) if max_points else 0.0
    grading_status = "pending_review" if has_pending_manual else "graded"

    return {
        "correct": correct,
        "answered": answered,
        "total": total,
        "percentage": percentage,
        "earned_points": earned_points,
        "max_points": max_points,
        "grading_status": grading_status,
        "question_grades": question_grades,
    }


def redact_hidden_test_results(exam_result):
    """Return a student-safe copy of exam_result with hidden test inputs/outputs removed."""
    if not isinstance(exam_result, dict):
        return exam_result
    safe = copy.deepcopy(exam_result)
    q_grades = safe.get("question_grades")
    if not isinstance(q_grades, dict):
        return safe
    for grade in q_grades.values():
        if not isinstance(grade, dict):
            continue
        tr = grade.get("test_results")
        if isinstance(tr, dict) and isinstance(tr.get("results"), list):
            cleaned_results = []
            for item in tr["results"]:
                if not isinstance(item, dict):
                    continue
                if item.get("is_hidden"):
                    cleaned_results.append({
                        "index": item.get("index"),
                        "passed": bool(item.get("passed")),
                        "is_hidden": True,
                        "status": item.get("status"),
                        "runtime_ms": item.get("runtime_ms"),
                    })
                else:
                    cleaned_results.append(item)
            tr["results"] = cleaned_results
    return safe
