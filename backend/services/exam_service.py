"""
Server-side exam question bank & grading.
Answers stay strictly on the backend and are never exposed to the client.
"""

DEFAULT_QUESTIONS = {
    "ai_exam_1": [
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
            "question": "Which library is used for computer vision tasks in Python?",
            "options": ["NumPy", "OpenCV", "Flask", "Pandas"],
            "correct_index": 1,
        },
        {
            "id": 3,
            "question": "Which technique reduces overfitting?",
            "options": ["Dropout", "Pooling", "Backpropagation", "Batching"],
            "correct_index": 0,
        },
        {
            "id": 4,
            "question": "What is the time complexity of binary search?",
            "options": ["O(n)", "O(log n)", "O(n log n)", "O(1)"],
            "correct_index": 1,
        },
    ]
}


def get_exam_questions(exam_id, include_answers=False):
    questions = DEFAULT_QUESTIONS.get(exam_id, DEFAULT_QUESTIONS["ai_exam_1"])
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
    for idx, q in enumerate(questions):
        selected = answers.get(str(idx))
        if selected is None:
            selected = answers.get(idx)
        if selected is not None and int(selected) == q["correct_index"]:
            correct += 1

    return {
        "correct": correct,
        "total": len(questions),
        "percentage": round((correct / len(questions)) * 100, 1) if questions else 0.0,
    }
