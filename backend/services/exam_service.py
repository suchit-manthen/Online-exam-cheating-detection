"""
Server-side exam catalog, question bank, and grading.
Reads from PostgreSQL (`exams` + `questions`) with a short TTL cache,
and falls back to the built-in default catalog if the DB is unavailable.
Correct answers stay strictly on the backend and are never exposed to clients.
"""
import json
import logging
import time
from threading import Lock

from db.connection import db_cursor

logger = logging.getLogger(__name__)

EXAMS = {
    "ai_exam_1": {
        "exam_id": "ai_exam_1",
        "title": "AI & Computer Science Fundamentals",
        "description": "Proctored multiple-choice assessment covering machine learning, computer vision, algorithms, and systems.",
        "duration_seconds": 1800,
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
    }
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
                INSERT INTO exams (id, title, description, duration_seconds, is_active)
                VALUES (%s, %s, %s, %s, TRUE)
                ON CONFLICT (id) DO NOTHING
                """,
                (exam["exam_id"], exam["title"], exam["description"], int(exam["duration_seconds"])),
            )
            cur.execute("SELECT COUNT(*) FROM questions WHERE exam_id = %s", (exam["exam_id"],))
            if cur.fetchone()[0] == 0:
                for q in exam["questions"]:
                    cur.execute(
                        """
                        INSERT INTO questions (exam_id, prompt, options, correct_index)
                        VALUES (%s, %s, %s, %s)
                        """,
                        (exam["exam_id"], q["question"], json.dumps(q["options"]), int(q["correct_index"])),
                    )
    invalidate_exam_cache()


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
                SELECT id, title, description, duration_seconds, is_active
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
                SELECT id, prompt, options, correct_index
                FROM questions
                WHERE exam_id = %s
                ORDER BY id
                """,
                (exam_id,),
            )
            q_rows = cur.fetchall()
            questions = []
            for qr in q_rows:
                opts = qr[2] if isinstance(qr[2], list) else json.loads(qr[2])
                questions.append({
                    "id": qr[0],
                    "question": qr[1],
                    "options": opts,
                    "correct_index": int(qr[3]),
                })

            exam = {
                "exam_id": row[0],
                "title": row[1],
                "description": row[2],
                "duration_seconds": int(row[3]),
                "is_active": bool(row[4]),
                "questions": questions,
            }
            with _cache_lock:
                _exam_cache[exam_id] = (now, exam)
            return exam
    except Exception as exc:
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
                       COUNT(q.id) AS question_count
                FROM exams e
                LEFT JOIN questions q ON q.exam_id = e.id
                {where}
                GROUP BY e.id
                ORDER BY e.created_at DESC, e.id ASC
                """
            )
            rows = cur.fetchall()
            if rows:
                items = [
                    {
                        "exam_id": r[0],
                        "title": r[1],
                        "description": r[2],
                        "duration_seconds": int(r[3]),
                        "is_active": bool(r[4]),
                        "question_count": int(r[5]),
                    }
                    for r in rows
                ]
                if not include_inactive:
                    with _cache_lock:
                        _catalog_cache = (now, items)
                return items
    except Exception as exc:
        logger.debug("Exam catalog DB query failed (%s); using built-in fallback", exc)

    return [
        {
            "exam_id": exam["exam_id"],
            "title": exam["title"],
            "description": exam["description"],
            "duration_seconds": exam["duration_seconds"],
            "is_active": True,
            "question_count": len(exam["questions"]),
        }
        for exam in EXAMS.values()
    ]


def _resolve_exam(exam_id):
    db_exam = _load_exam_from_db(exam_id)
    if db_exam is not None:
        return db_exam
    return EXAMS.get(exam_id, EXAMS["ai_exam_1"])


def get_exam_metadata(exam_id):
    exam = _resolve_exam(exam_id)
    return {
        "exam_id": exam["exam_id"],
        "title": exam["title"],
        "description": exam["description"],
        "duration_seconds": exam["duration_seconds"],
        "question_count": len(exam["questions"]),
    }


def get_exam_questions(exam_id, include_answers=False):
    exam = _resolve_exam(exam_id)
    questions = exam["questions"]
    if include_answers:
        return questions
    return [
        {k: v for k, v in q.items() if k != "correct_index"}
        for q in questions
    ]


def create_exam_with_questions(exam_id, title, description="", duration_seconds=1800, questions=None):
    """Create or replace an exam and its question set in PostgreSQL."""
    cleaned_id = str(exam_id or "").strip().lower().replace(" ", "_")
    if not cleaned_id or len(cleaned_id) > 64:
        raise ValueError("exam_id must be 1-64 characters")
    cleaned_title = str(title or "").strip()
    if not cleaned_title:
        raise ValueError("title is required")
    duration = int(duration_seconds)
    if duration < 60 or duration > 14400:
        raise ValueError("duration_seconds must be between 60 and 14400")

    q_list = questions if isinstance(questions, list) else []
    normalized_questions = []
    for idx, q in enumerate(q_list):
        if not isinstance(q, dict):
            raise ValueError(f"Question {idx + 1} must be an object")
        prompt = str(q.get("question") or q.get("prompt") or "").strip()
        options = q.get("options")
        correct_idx = q.get("correct_index")
        if not prompt:
            raise ValueError(f"Question {idx + 1} prompt is required")
        if not isinstance(options, list) or len(options) < 2:
            raise ValueError(f"Question {idx + 1} must have at least 2 options")
        if isinstance(correct_idx, bool):
            raise ValueError(f"Question {idx + 1} correct_index must be an integer")
        try:
            c_idx = int(correct_idx)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"Question {idx + 1} correct_index must be an integer") from exc
        if c_idx < 0 or c_idx >= len(options):
            raise ValueError(f"Question {idx + 1} correct_index is out of bounds")
        normalized_questions.append((prompt, [str(o).strip() for o in options], c_idx))

    if not normalized_questions:
        raise ValueError("At least one question is required")

    with db_cursor(commit=True) as cur:
        cur.execute(
            """
            INSERT INTO exams (id, title, description, duration_seconds, is_active)
            VALUES (%s, %s, %s, %s, TRUE)
            ON CONFLICT (id) DO UPDATE
                SET title = EXCLUDED.title,
                    description = EXCLUDED.description,
                    duration_seconds = EXCLUDED.duration_seconds,
                    is_active = TRUE
            """,
            (cleaned_id, cleaned_title, str(description or "").strip(), duration),
        )
        cur.execute("DELETE FROM questions WHERE exam_id = %s", (cleaned_id,))
        for prompt, opts, c_idx in normalized_questions:
            cur.execute(
                """
                INSERT INTO questions (exam_id, prompt, options, correct_index)
                VALUES (%s, %s, %s, %s)
                """,
                (cleaned_id, prompt, json.dumps(opts), c_idx),
            )

    invalidate_exam_cache(cleaned_id)
    return {
        "exam_id": cleaned_id,
        "title": cleaned_title,
        "description": str(description or "").strip(),
        "duration_seconds": duration,
        "question_count": len(normalized_questions),
    }


def grade_exam_answers(exam_id, answers):
    """Grade a mapping of {question_index_str: selected_option_index} server-side."""
    questions = get_exam_questions(exam_id, include_answers=True)
    if not isinstance(answers, dict):
        answers = {}

    correct = 0
    answered = 0
    for idx, q in enumerate(questions):
        selected = answers.get(str(idx))
        if selected is None:
            selected = answers.get(idx)
        if selected is None or isinstance(selected, bool):
            continue
        try:
            selected_idx = int(selected)
        except (TypeError, ValueError):
            continue
        if 0 <= selected_idx < len(q["options"]):
            answered += 1
            if selected_idx == q["correct_index"]:
                correct += 1

    total = len(questions)
    return {
        "correct": correct,
        "answered": answered,
        "total": total,
        "percentage": round((correct / total) * 100, 1) if total else 0.0,
    }
