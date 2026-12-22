"""
Server-side exam catalog, question bank, and grading.
Correct answers stay strictly on the backend and are never exposed to clients.
"""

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


def list_available_exams():
    return [
        {
            "exam_id": exam["exam_id"],
            "title": exam["title"],
            "description": exam["description"],
            "duration_seconds": exam["duration_seconds"],
            "question_count": len(exam["questions"]),
        }
        for exam in EXAMS.values()
    ]


def get_exam_metadata(exam_id):
    exam = EXAMS.get(exam_id, EXAMS["ai_exam_1"])
    return {
        "exam_id": exam["exam_id"],
        "title": exam["title"],
        "description": exam["description"],
        "duration_seconds": exam["duration_seconds"],
        "question_count": len(exam["questions"]),
    }


def get_exam_questions(exam_id, include_answers=False):
    exam = EXAMS.get(exam_id, EXAMS["ai_exam_1"])
    questions = exam["questions"]
    if include_answers:
        return questions
    return [
        {k: v for k, v in q.items() if k != "correct_index"}
        for q in questions
    ]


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
