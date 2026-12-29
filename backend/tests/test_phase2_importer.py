"""Phase 2 tests: Bulk question bank import (CSV, JSON, QTI XML, Moodle XML), XXE safety, preview vs commit, append/replace, and 409 guard."""

import io
import json
import os
import sys

import pytest

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

from app import create_app
from config import Config
from routes import admin as admin_routes
from services import auth_service
from services import proctoring_service as ps
from services.import_service import get_import_template, parse_and_validate_import
from services.rate_limiter import limiter
from services.state_store import InMemoryStateStore


@pytest.fixture
def client_env(monkeypatch):
    limiter.reset()
    mem_store = InMemoryStateStore(ttl_seconds=300, max_entries=100)
    rev_store = InMemoryStateStore(ttl_seconds=300, max_entries=100)
    old_rev = auth_service._revocation_store
    auth_service.set_revocation_store(rev_store)
    monkeypatch.setattr(ps, "state_store", mem_store)
    monkeypatch.setattr(Config, "DATABASE_URL", None)

    class _Cfg(Config):
        TESTING = True
        DATABASE_URL = None
        JWT_SECRET_KEY = "phase2-test-jwt-secret-key-at-least-32-chars!"
        JWT_ISSUER = "secureexam-api"
        SEED_DEMO_USERS = False

    app = create_app(_Cfg)
    client = app.test_client()

    def _headers(user_id="1", email="admin@example.com", role="admin"):
        tok = auth_service.create_access_token(
            user_id,
            email,
            role,
            secret_key=_Cfg.JWT_SECRET_KEY,
            expires_minutes=30,
            issuer=_Cfg.JWT_ISSUER,
        )
        return {"Authorization": f"Bearer {tok}"}

    try:
        yield {"app": app, "client": client, "headers": _headers}
    finally:
        auth_service.set_revocation_store(old_rev)
        limiter.reset()


def test_parse_csv_with_bom_and_multitype():
    csv_text = (
        "\ufeffquestion_type,prompt,options,correct_index_or_indices,points,"
        "expected_keywords,rubric,instructions,allowed_extensions,language,starter_code\n"
        "mcq_single,What is 2+2?,2|3|4|5,2,2,,,,,,\n"
        "mcq_multi,Select prime numbers.,2|3|4|5,0;1;3,3,,,,,,\n"
        "short_answer,Define ACID.,,,5,atomicity|consistency,Mention all four properties,,,,\n"
        "exercise_upload,Upload ERD.,,,10,,,Submit diagram,.pdf|.png,,\n"
        "coding,Implement fib.,,,8,,,,,python,def fib(n): pass\n"
    )
    result = parse_and_validate_import(csv_text, fmt="auto")
    assert result["format_detected"] == "csv"
    assert result["valid_count"] == 5
    assert result["error_count"] == 0
    assert result["type_breakdown"] == {
        "mcq_single": 1,
        "mcq_multi": 1,
        "short_answer": 1,
        "exercise_upload": 1,
        "coding": 1,
    }
    assert result["questions"][0]["correct_index"] == 2
    assert result["questions"][1]["metadata"]["correct_indices"] == [0, 1, 3]
    assert result["questions"][2]["metadata"]["expected_keywords"] == ["atomicity", "consistency"]
    assert result["questions"][3]["metadata"]["allowed_extensions"] == [".pdf", ".png"]
    assert result["questions"][4]["metadata"]["language"] == "python"


def test_parse_csv_row_level_errors():
    csv_text = (
        "question_type,prompt,options,correct_index_or_indices,points\n"
        "mcq_single,,A|B,0,1\n"
        "mcq_single,Out of bounds?,A|B,5,1\n"
        "unknown_type,Bad type?,A|B,0,1\n"
        "mcq_single,Valid question,Yes|No,1,2\n"
    )
    result = parse_and_validate_import(csv_text, fmt="csv")
    assert result["valid_count"] == 1
    assert result["error_count"] == 3
    err_indices = {e["index"] for e in result["errors"]}
    assert err_indices == {1, 2, 3}
    fields = {(e["index"], e["field"]) for e in result["errors"]}
    assert (1, "prompt") in fields
    assert (2, "correct_index") in fields
    assert (3, "question_type") in fields


def test_parse_json_object_and_bare_list():
    exam_obj = {
        "exam_id": "json_exam_1",
        "title": "JSON Exam",
        "duration_seconds": 1200,
        "questions": [
            {
                "question_type": "mcq_single",
                "prompt": "Capital of France?",
                "options": ["Paris", "Berlin", "Rome"],
                "correct_index": 0,
                "points": 2,
            }
        ],
    }
    res_obj = parse_and_validate_import(json.dumps(exam_obj), fmt="auto")
    assert res_obj["format_detected"] == "json"
    assert res_obj["valid_count"] == 1
    assert res_obj["exam_meta"]["exam_id"] == "json_exam_1"
    assert res_obj["exam_meta"]["title"] == "JSON Exam"

    bare_list = [
        {
            "question_type": "mcq_multi",
            "prompt": "Pick even numbers",
            "options": ["1", "2", "3", "4"],
            "correct_indices": [1, 3],
            "points": 4,
        }
    ]
    res_list = parse_and_validate_import(json.dumps(bare_list), fmt="auto")
    assert res_list["format_detected"] == "json"
    assert res_list["valid_count"] == 1
    assert res_list["questions"][0]["metadata"]["correct_indices"] == [1, 3]


def test_parse_qti_xml():
    qti_xml = """<?xml version="1.0" encoding="UTF-8"?>
    <assessmentTest xmlns="http://www.imsglobal.org/xsd/imsqti_v2p1" title="QTI Sample">
      <assessmentItem identifier="item1" title="Single MCQ">
        <responseDeclaration identifier="RESPONSE" cardinality="single" baseType="identifier">
          <correctResponse><value>B</value></correctResponse>
        </responseDeclaration>
        <outcomeDeclaration identifier="SCORE" cardinality="single" baseType="float">
          <defaultValue><value>2</value></defaultValue>
        </outcomeDeclaration>
        <itemBody>
          <choiceInteraction responseIdentifier="RESPONSE" maxChoices="1">
            <prompt>Which protocol is encrypted?</prompt>
            <simpleChoice identifier="A">HTTP</simpleChoice>
            <simpleChoice identifier="B">HTTPS</simpleChoice>
          </choiceInteraction>
        </itemBody>
      </assessmentItem>
      <assessmentItem identifier="item2" title="Multi MCQ">
        <responseDeclaration identifier="RESPONSE" cardinality="multiple" baseType="identifier">
          <correctResponse><value>A</value><value>C</value></correctResponse>
        </responseDeclaration>
        <itemBody>
          <choiceInteraction responseIdentifier="RESPONSE" maxChoices="0">
            <prompt>Select TLS components.</prompt>
            <simpleChoice identifier="A">Handshake</simpleChoice>
            <simpleChoice identifier="B">DNS Zone</simpleChoice>
            <simpleChoice identifier="C">Certificate</simpleChoice>
          </choiceInteraction>
        </itemBody>
      </assessmentItem>
      <assessmentItem identifier="item3" title="Short entry">
        <responseDeclaration identifier="RESPONSE" cardinality="single" baseType="string">
          <correctResponse><value>443</value></correctResponse>
        </responseDeclaration>
        <itemBody>
          <p>Default HTTPS port? <textEntryInteraction responseIdentifier="RESPONSE"/></p>
        </itemBody>
      </assessmentItem>
      <assessmentItem identifier="item4" title="Extended text">
        <rubricBlock view="scorer"><p>Check clarity.</p></rubricBlock>
        <itemBody>
          <extendedTextInteraction responseIdentifier="RESPONSE">
            <prompt>Explain mutual TLS.</prompt>
          </extendedTextInteraction>
        </itemBody>
      </assessmentItem>
    </assessmentTest>
    """
    result = parse_and_validate_import(qti_xml, fmt="auto")
    assert result["format_detected"] == "qti"
    assert result["valid_count"] == 4
    assert result["error_count"] == 0
    assert result["exam_meta"]["title"] == "QTI Sample"
    assert result["questions"][0]["question_type"] == "mcq_single"
    assert result["questions"][0]["correct_index"] == 1
    assert result["questions"][0]["points"] == 2
    assert result["questions"][1]["question_type"] == "mcq_multi"
    assert result["questions"][1]["metadata"]["correct_indices"] == [0, 2]
    assert result["questions"][2]["question_type"] == "short_answer"
    assert result["questions"][2]["metadata"]["expected_keywords"] == ["443"]
    assert result["questions"][3]["question_type"] == "short_answer"
    assert result["questions"][3]["metadata"]["rubric"] == "Check clarity."


def test_parse_moodle_xml():
    moodle_xml = """<?xml version="1.0" encoding="UTF-8"?>
    <quiz>
      <question type="category"><category><text>$course$/Default</text></category></question>
      <question type="multichoice">
        <questiontext format="html"><text><![CDATA[<p>Which is a <strong>SQL</strong> DB?</p>]]></text></questiontext>
        <defaultgrade>2.0</defaultgrade>
        <single>true</single>
        <answer fraction="100"><text>PostgreSQL</text></answer>
        <answer fraction="0"><text>Memcached</text></answer>
      </question>
      <question type="multichoice">
        <questiontext format="plain_text"><text>Select NoSQL engines.</text></questiontext>
        <single>false</single>
        <answer fraction="50"><text>MongoDB</text></answer>
        <answer fraction="50"><text>Redis</text></answer>
        <answer fraction="0"><text>SQLite</text></answer>
      </question>
      <question type="truefalse">
        <questiontext><text>TLS replaces SSL.</text></questiontext>
        <answer fraction="100"><text>true</text></answer>
        <answer fraction="0"><text>false</text></answer>
      </question>
      <question type="shortanswer">
        <questiontext><text>Name the Python web framework used here.</text></questiontext>
        <answer fraction="100"><text>Flask</text></answer>
      </question>
      <question type="essay">
        <questiontext><text>Describe zero trust.</text></questiontext>
        <graderinfo><text>Expect least privilege mention.</text></graderinfo>
      </question>
    </quiz>
    """
    result = parse_and_validate_import(moodle_xml, fmt="auto")
    assert result["format_detected"] == "moodle_xml"
    assert result["valid_count"] == 5
    assert result["error_count"] == 0
    assert result["questions"][0]["question"] == "Which is a SQL DB?"
    assert result["questions"][0]["question_type"] == "mcq_single"
    assert result["questions"][0]["correct_index"] == 0
    assert result["questions"][1]["question_type"] == "mcq_multi"
    assert result["questions"][1]["metadata"]["correct_indices"] == [0, 1]
    assert result["questions"][2]["question_type"] == "mcq_single"
    assert result["questions"][3]["metadata"]["expected_keywords"] == ["Flask"]
    assert result["questions"][4]["metadata"]["rubric"] == "Expect least privilege mention."


def test_xxe_and_doctype_rejected():
    xxe_payload = """<?xml version="1.0"?>
    <!DOCTYPE foo [ <!ENTITY xxe SYSTEM "file:///etc/passwd"> ]>
    <quiz><question type="essay"><questiontext><text>&xxe;</text></questiontext></question></quiz>
    """
    with pytest.raises(ValueError, match="DOCTYPE"):
        parse_and_validate_import(xxe_payload, fmt="auto")

    with pytest.raises(ValueError, match="DOCTYPE"):
        parse_and_validate_import(xxe_payload, fmt="moodle_xml")


def test_templates_contain_all_four_types():
    csv_text, csv_mime, csv_name = get_import_template("csv")
    assert csv_mime == "text/csv"
    assert csv_name.endswith(".csv")
    for qtype in ("mcq_single", "mcq_multi", "short_answer", "exercise_upload"):
        assert qtype in csv_text

    json_text, json_mime, json_name = get_import_template("json")
    assert json_mime == "application/json"
    assert json_name.endswith(".json")
    parsed = json.loads(json_text)
    found_types = {q["question_type"] for q in parsed["questions"]}
    assert found_types == {"mcq_single", "mcq_multi", "short_answer", "exercise_upload"}


def test_admin_endpoints_rbac_template_preview_and_xxe(client_env):
    client = client_env["client"]
    student_headers = client_env["headers"](role="student")
    admin_headers = client_env["headers"](role="admin")

    # Non-admin blocked
    assert client.get("/admin/exams/import/template?format=csv", headers=student_headers).status_code == 403
    assert client.post("/admin/exams/import/preview", json={"content": "a"}, headers=student_headers).status_code == 403
    assert client.post("/admin/exams/import", json={"content": "a"}, headers=student_headers).status_code == 403

    # Template download
    r_tpl = client.get("/admin/exams/import/template?format=csv", headers=admin_headers)
    assert r_tpl.status_code == 200
    assert "text/csv" in r_tpl.content_type
    assert b"exercise_upload" in r_tpl.data

    # Multipart preview upload
    csv_bytes = r_tpl.data
    r_prev = client.post(
        "/admin/exams/import/preview",
        data={"format": "auto", "file": (io.BytesIO(csv_bytes), "bank.csv")},
        content_type="multipart/form-data",
        headers=admin_headers,
    )
    assert r_prev.status_code == 200
    body = r_prev.get_json()
    assert body["format_detected"] == "csv"
    assert body["valid_count"] == 4
    assert body["error_count"] == 0

    # XXE rejected via endpoint
    r_xxe = client.post(
        "/admin/exams/import/preview",
        json={
            "format": "moodle_xml",
            "content": '<!DOCTYPE x [<!ENTITY e "boom">]><quiz></quiz>',
        },
        headers=admin_headers,
    )
    assert r_xxe.status_code == 400
    assert "DOCTYPE" in r_xxe.get_json()["error"]["message"]


def test_admin_import_create_append_replace_and_409_guard(client_env, monkeypatch):
    client = client_env["client"]
    admin_headers = client_env["headers"](role="admin")

    store = {}
    ongoing_map = {}

    def fake_exam_exists(eid, require_active=True):
        return eid in store

    def fake_get_exam_detail(eid, include_answers=True):
        return store.get(eid)

    def fake_create(exam_id, title, description="", duration_seconds=1800, questions=None, pool_size=None, shuffle_options=False):
        exam = {
            "exam_id": exam_id,
            "title": title,
            "description": description,
            "duration_seconds": duration_seconds,
            "is_active": True,
            "pool_size": pool_size,
            "shuffle_options": shuffle_options,
            "questions": list(questions or []),
            "question_count": len(questions or []),
        }
        store[exam_id] = exam
        return exam

    def fake_update(exam_id, title, description="", duration_seconds=1800, questions=None, is_active=None, pool_size=None, shuffle_options=False):
        exam = {
            "exam_id": exam_id,
            "title": title,
            "description": description,
            "duration_seconds": duration_seconds,
            "is_active": True if is_active is None else is_active,
            "pool_size": pool_size,
            "shuffle_options": shuffle_options,
            "questions": list(questions or []),
            "question_count": len(questions or []),
        }
        store[exam_id] = exam
        return exam

    monkeypatch.setattr(admin_routes, "exam_exists", fake_exam_exists)
    monkeypatch.setattr(admin_routes, "get_exam_detail", fake_get_exam_detail)
    monkeypatch.setattr(admin_routes, "create_exam_with_questions", fake_create)
    monkeypatch.setattr(admin_routes, "update_exam_with_questions", fake_update)
    monkeypatch.setattr(
        admin_routes,
        "count_ongoing_attempts_for_exam",
        lambda eid: ongoing_map.get(eid, 0),
    )

    csv_one = (
        "question_type,prompt,options,correct_index_or_indices,points\n"
        "mcq_single,Q1?,A|B,0,1\n"
    )
    csv_two = (
        "question_type,prompt,options,correct_index_or_indices,points\n"
        "mcq_single,Q2?,C|D,1,2\n"
    )

    # Create
    r_create = client.post(
        "/admin/exams/import",
        json={"format": "csv", "content": csv_one, "exam_id": "imp_exam_1", "title": "Imported 1"},
        headers=admin_headers,
    )
    assert r_create.status_code == 201
    assert r_create.get_json()["imported_count"] == 1
    assert store["imp_exam_1"]["question_count"] == 1

    # Duplicate create returns 409
    r_dup = client.post(
        "/admin/exams/import",
        json={"format": "csv", "content": csv_one, "exam_id": "imp_exam_1", "title": "Imported 1"},
        headers=admin_headers,
    )
    assert r_dup.status_code == 409

    # Append adds questions
    r_append = client.post(
        "/admin/exams/import",
        json={"format": "csv", "content": csv_two, "exam_id": "imp_exam_1", "mode": "append"},
        headers=admin_headers,
    )
    assert r_append.status_code == 200
    assert store["imp_exam_1"]["question_count"] == 2

    # Replace blocked when ongoing attempts exist
    ongoing_map["imp_exam_1"] = 2
    r_block = client.post(
        "/admin/exams/import",
        json={"format": "csv", "content": csv_two, "exam_id": "imp_exam_1", "mode": "replace"},
        headers=admin_headers,
    )
    assert r_block.status_code == 409
    assert r_block.get_json()["error"]["code"] == "ONGOING_ATTEMPTS"

    # Replace allowed with force=true
    r_force = client.post(
        "/admin/exams/import",
        json={
            "format": "csv",
            "content": csv_two,
            "exam_id": "imp_exam_1",
            "mode": "replace",
            "force": True,
        },
        headers=admin_headers,
    )
    assert r_force.status_code == 200
    assert store["imp_exam_1"]["question_count"] == 1
