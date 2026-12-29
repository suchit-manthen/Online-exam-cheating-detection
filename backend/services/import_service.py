"""
Bulk question bank import service supporting CSV, JSON, IMS QTI 2.1/3.0 XML, and Moodle XML.
Uses Python stdlib parsers only and rejects XML DOCTYPE/ENTITY declarations to prevent XXE/entity expansion.
"""

import csv
import html
import io
import json
import re
import xml.etree.ElementTree as ET
from collections import Counter

from services.exam_service import (
    DEFAULT_MAX_FILE_MB,
    MAX_ALLOWED_FILE_MB,
    VALID_QUESTION_TYPES,
)

SUPPORTED_FORMATS = frozenset({"auto", "csv", "json", "qti", "moodle_xml"})
_DANGEROUS_XML_DECL_RE = re.compile(r"<!\s*(DOCTYPE|ENTITY)\b", re.IGNORECASE)
_HTML_TAG_RE = re.compile(r"<[^>]+>")


def _strip_bom(text):
    if text is None:
        return ""
    return str(text).lstrip("\ufeff")


def _local_name(tag):
    if not isinstance(tag, str):
        return ""
    if "}" in tag:
        return tag.rsplit("}", 1)[1]
    return tag


def _clean_html_text(raw, is_html=False):
    if raw is None:
        return ""
    text = str(raw)
    if is_html:
        text = _HTML_TAG_RE.sub(" ", text)
    text = html.unescape(text)
    return re.sub(r"\s+", " ", text).strip()


def _safe_parse_xml(content):
    """Parse XML safely by rejecting DOCTYPE and ENTITY declarations before parsing."""
    text = _strip_bom(content).strip()
    if not text:
        raise ValueError("XML content is empty")
    if _DANGEROUS_XML_DECL_RE.search(text):
        raise ValueError(
            "Unsafe XML rejected: DOCTYPE and ENTITY declarations are not permitted"
        )
    try:
        return ET.fromstring(text)
    except ET.ParseError as exc:
        raise ValueError(f"Invalid XML syntax: {exc}") from exc


def detect_format(content, requested_format="auto"):
    fmt = str(requested_format or "auto").strip().lower()
    if fmt == "xml":
        fmt = "auto"
    if fmt not in SUPPORTED_FORMATS:
        raise ValueError(
            f"Unsupported import format '{fmt}'. Expected one of: auto, csv, json, qti, moodle_xml"
        )
    if fmt != "auto":
        return fmt

    stripped = _strip_bom(content).strip()
    if not stripped:
        raise ValueError("Import content is empty")

    if stripped[0] in ("{", "["):
        return "json"

    if stripped[0] == "<":
        # Check for unsafe XML declarations before doing anything else
        if _DANGEROUS_XML_DECL_RE.search(stripped):
            raise ValueError(
                "Unsafe XML rejected: DOCTYPE and ENTITY declarations are not permitted"
            )
        lower_head = stripped[:4096].lower()
        if "<quiz" in lower_head or "moodle" in lower_head:
            return "moodle_xml"
        if (
            "assessmentitem" in lower_head
            or "assessmenttest" in lower_head
            or "qti-assessment-item" in lower_head
            or "imsqti" in lower_head
        ):
            return "qti"
        raise ValueError(
            "Unable to auto-detect XML format. Expected IMS QTI (assessmentItem) or Moodle XML (<quiz>)."
        )

    return "csv"


def _add_error(errors, index, field, message):
    errors.append({"index": int(index), "field": str(field), "message": str(message)})


def _parse_int(value, default=None):
    if value is None or isinstance(value, bool):
        return default
    text = str(value).strip()
    if not text:
        return default
    try:
        return int(text)
    except ValueError:
        try:
            f_val = float(text)
            if f_val.is_integer():
                return int(f_val)
        except ValueError:
            pass
    return None


def _parse_float(value, default=None):
    if value is None or isinstance(value, bool):
        return default
    text = str(value).strip()
    if not text:
        return default
    try:
        return float(text)
    except ValueError:
        return None


def _normalize_extensions(raw_exts):
    if raw_exts is None:
        return []
    if isinstance(raw_exts, list):
        items = [str(e).strip() for e in raw_exts if str(e).strip()]
    else:
        text = str(raw_exts).strip()
        if not text:
            return []
        sep = "|" if "|" in text else ","
        items = [e.strip() for e in text.split(sep) if e.strip()]
    normalized = []
    for ext in items:
        norm = ext.lower() if ext.startswith(".") else f".{ext.lower()}"
        if len(norm) <= 16:
            normalized.append(norm)
    return normalized


def _validate_and_normalize_question(raw_q, index, errors):
    """Validate a single question dict and return normalized question dict or None."""
    if not isinstance(raw_q, dict):
        _add_error(errors, index, "question", "Question entry must be an object")
        return None

    row_error_start = len(errors)

    prompt = str(raw_q.get("question") or raw_q.get("prompt") or "").strip()
    if not prompt:
        _add_error(errors, index, "prompt", "Question prompt is required")

    q_type = str(raw_q.get("question_type") or "mcq_single").strip().lower()
    if q_type not in VALID_QUESTION_TYPES:
        _add_error(
            errors,
            index,
            "question_type",
            f"Invalid question_type '{q_type}'. Allowed: {', '.join(sorted(VALID_QUESTION_TYPES))}",
        )
        return None

    raw_points = raw_q.get("points")
    points = 1
    if raw_points is not None and str(raw_points).strip() != "":
        parsed_pts = _parse_int(raw_points, default=None)
        if parsed_pts is None or parsed_pts < 1 or parsed_pts > 1000:
            _add_error(
                errors, index, "points", "points must be an integer between 1 and 1000"
            )
        else:
            points = parsed_pts

    raw_meta = raw_q.get("metadata")
    meta = dict(raw_meta) if isinstance(raw_meta, dict) else {}

    normalized = {
        "question": prompt,
        "question_type": q_type,
        "points": points,
        "options": [],
        "metadata": meta,
    }

    if q_type == "mcq_single":
        opts = raw_q.get("options")
        if not isinstance(opts, list) or len(opts) < 2:
            _add_error(errors, index, "options", "mcq_single requires at least 2 options")
        else:
            cleaned_opts = [str(o).strip() for o in opts if str(o).strip()]
            if len(cleaned_opts) < 2:
                _add_error(
                    errors, index, "options", "mcq_single requires at least 2 non-empty options"
                )
            else:
                normalized["options"] = cleaned_opts
                c_idx = _parse_int(raw_q.get("correct_index"), default=None)
                if c_idx is None:
                    _add_error(
                        errors,
                        index,
                        "correct_index",
                        "correct_index must be a valid integer option index",
                    )
                elif c_idx < 0 or c_idx >= len(cleaned_opts):
                    _add_error(
                        errors,
                        index,
                        "correct_index",
                        f"correct_index {c_idx} is out of bounds for {len(cleaned_opts)} options",
                    )
                else:
                    normalized["correct_index"] = c_idx

    elif q_type == "mcq_multi":
        opts = raw_q.get("options")
        if not isinstance(opts, list) or len(opts) < 2:
            _add_error(errors, index, "options", "mcq_multi requires at least 2 options")
        else:
            cleaned_opts = [str(o).strip() for o in opts if str(o).strip()]
            if len(cleaned_opts) < 2:
                _add_error(
                    errors, index, "options", "mcq_multi requires at least 2 non-empty options"
                )
            else:
                normalized["options"] = cleaned_opts
                raw_ci = raw_q.get("correct_indices")
                if raw_ci is None:
                    raw_ci = meta.get("correct_indices")
                if not isinstance(raw_ci, list) or len(raw_ci) == 0:
                    _add_error(
                        errors,
                        index,
                        "correct_indices",
                        "mcq_multi requires at least one correct index",
                    )
                else:
                    valid_ci = []
                    for item in raw_ci:
                        val = _parse_int(item, default=None)
                        if val is None or val < 0 or val >= len(cleaned_opts):
                            _add_error(
                                errors,
                                index,
                                "correct_indices",
                                f"correct_indices entry '{item}' is out of bounds for {len(cleaned_opts)} options",
                            )
                        else:
                            valid_ci.append(val)
                    if valid_ci:
                        normalized["metadata"]["correct_indices"] = sorted(set(valid_ci))

    elif q_type == "short_answer":
        kw_raw = raw_q.get("expected_keywords")
        if kw_raw is None:
            kw_raw = meta.get("expected_keywords", [])
        if isinstance(kw_raw, str):
            sep = "|" if "|" in kw_raw else ","
            keywords = [k.strip() for k in kw_raw.split(sep) if k.strip()]
        elif isinstance(kw_raw, list):
            keywords = [str(k).strip() for k in kw_raw if str(k).strip()]
        else:
            _add_error(
                errors,
                index,
                "expected_keywords",
                "expected_keywords must be a list or delimited string",
            )
            keywords = []
        meta["expected_keywords"] = keywords

        cs_raw = raw_q.get("case_sensitive")
        if cs_raw is None:
            cs_raw = meta.get("case_sensitive", False)
        meta["case_sensitive"] = bool(cs_raw)

        rubric = raw_q.get("rubric") if raw_q.get("rubric") is not None else meta.get("rubric", "")
        meta["rubric"] = str(rubric or "").strip()[:2000]

        max_len_raw = (
            raw_q.get("max_length")
            if raw_q.get("max_length") is not None
            else meta.get("max_length", 2000)
        )
        max_len = _parse_int(max_len_raw, default=2000)
        if max_len is None or max_len < 50 or max_len > 20000:
            _add_error(
                errors, index, "max_length", "max_length must be an integer between 50 and 20000"
            )
        else:
            meta["max_length"] = max_len
        normalized["metadata"] = meta

    elif q_type == "exercise_upload":
        instructions = (
            raw_q.get("instructions")
            if raw_q.get("instructions") is not None
            else meta.get("instructions", "")
        )
        meta["instructions"] = str(instructions or "").strip()[:4000]

        exts_raw = (
            raw_q.get("allowed_extensions")
            if raw_q.get("allowed_extensions") is not None
            else meta.get("allowed_extensions", [])
        )
        meta["allowed_extensions"] = _normalize_extensions(exts_raw)

        max_mb_raw = (
            raw_q.get("max_file_mb")
            if raw_q.get("max_file_mb") is not None
            else meta.get("max_file_mb", DEFAULT_MAX_FILE_MB)
        )
        max_mb = _parse_float(max_mb_raw, default=DEFAULT_MAX_FILE_MB)
        if max_mb is None or max_mb < 0.5 or max_mb > MAX_ALLOWED_FILE_MB:
            _add_error(
                errors,
                index,
                "max_file_mb",
                f"max_file_mb must be between 0.5 and {MAX_ALLOWED_FILE_MB}",
            )
        else:
            meta["max_file_mb"] = max_mb
        normalized["metadata"] = meta

    elif q_type == "coding":
        lang = (
            raw_q.get("language")
            if raw_q.get("language") is not None
            else meta.get("language", "python")
        )
        meta["language"] = (str(lang or "python").strip() or "python")[:32]
        starter = (
            raw_q.get("starter_code")
            if raw_q.get("starter_code") is not None
            else meta.get("starter_code", "")
        )
        meta["starter_code"] = str(starter or "")
        tcs = raw_q.get("test_cases") if raw_q.get("test_cases") is not None else meta.get("test_cases", [])
        meta["test_cases"] = [tc for tc in tcs if isinstance(tc, dict)] if isinstance(tcs, list) else []
        normalized["metadata"] = meta

    if len(errors) > row_error_start:
        return None
    return normalized


def _parse_csv(content):
    text = _strip_bom(content)
    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        raise ValueError("CSV file is missing a header row")

    normalized_headers = [h.strip().lower() for h in reader.fieldnames if h]
    reader.fieldnames = [h.strip().lower() if h else "" for h in reader.fieldnames]

    if "prompt" not in normalized_headers and "question" not in normalized_headers:
        raise ValueError("CSV header must include a 'prompt' (or 'question') column")

    errors = []
    questions = []

    for row_idx, row in enumerate(reader, start=1):
        # Skip completely empty lines
        if not any(str(v or "").strip() for v in row.values()):
            continue

        q_type = str(row.get("question_type") or "mcq_single").strip().lower() or "mcq_single"
        prompt = str(row.get("prompt") or row.get("question") or "").strip()
        raw_options = str(row.get("options") or "").strip()
        options = [o.strip() for o in raw_options.split("|") if o.strip()] if raw_options else []

        raw_correct = str(
            row.get("correct_index_or_indices")
            or row.get("correct_index")
            or row.get("correct_indices")
            or ""
        ).strip()

        raw_q = {
            "question_type": q_type,
            "prompt": prompt,
            "options": options,
            "points": str(row.get("points") or "").strip() or 1,
        }

        if q_type == "mcq_single":
            raw_q["correct_index"] = raw_correct
        elif q_type == "mcq_multi":
            if raw_correct:
                sep = ";" if ";" in raw_correct else ("," if "," in raw_correct else "|")
                raw_q["correct_indices"] = [p.strip() for p in raw_correct.split(sep) if p.strip()]
            else:
                raw_q["correct_indices"] = []
        elif q_type == "short_answer":
            raw_kw = str(row.get("expected_keywords") or "").strip()
            raw_q["expected_keywords"] = [k.strip() for k in raw_kw.split("|") if k.strip()] if raw_kw else []
            raw_q["rubric"] = str(row.get("rubric") or "").strip()
        elif q_type == "exercise_upload":
            raw_q["instructions"] = str(row.get("instructions") or "").strip()
            raw_q["allowed_extensions"] = _normalize_extensions(row.get("allowed_extensions"))
        elif q_type == "coding":
            raw_q["language"] = str(row.get("language") or "python").strip() or "python"
            raw_q["starter_code"] = str(row.get("starter_code") or "")

        norm_q = _validate_and_normalize_question(raw_q, row_idx, errors)
        if norm_q is not None:
            questions.append(norm_q)

    return {}, questions, errors


def _parse_json(content):
    text = _strip_bom(content).strip()
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"Invalid JSON syntax: {exc}") from exc

    exam_meta = {}
    if isinstance(parsed, dict):
        for key in ("exam_id", "title", "description", "duration_seconds", "pool_size", "shuffle_options"):
            if key in parsed and parsed[key] is not None:
                exam_meta[key] = parsed[key]
        raw_questions = parsed.get("questions")
        if not isinstance(raw_questions, list):
            raise ValueError("JSON exam object must contain a 'questions' list")
    elif isinstance(parsed, list):
        raw_questions = parsed
    else:
        raise ValueError("JSON import must be an exam object or a list of question objects")

    errors = []
    questions = []
    for idx, raw_q in enumerate(raw_questions, start=1):
        norm_q = _validate_and_normalize_question(raw_q, idx, errors)
        if norm_q is not None:
            questions.append(norm_q)

    return exam_meta, questions, errors


def _extract_qti_prompt(item_body):
    if item_body is None:
        return ""
    for child in item_body.iter():
        if _local_name(child.tag) in ("prompt", "qti-prompt"):
            text = _clean_html_text("".join(child.itertext()))
            if text:
                return text
    # Fallback: gather direct <p> / <div> text outside interaction elements
    parts = []
    for child in list(item_body):
        lname = _local_name(child.tag)
        if lname in (
            "choiceInteraction",
            "qti-choice-interaction",
            "extendedTextInteraction",
            "qti-extended-text-interaction",
            "textEntryInteraction",
            "qti-text-entry-interaction",
            "rubricBlock",
            "qti-rubric-block",
        ):
            continue
        t = _clean_html_text("".join(child.itertext()))
        if t:
            parts.append(t)
    return " ".join(parts).strip()


def _parse_qti(content):
    root = _safe_parse_xml(content)
    root_name = _local_name(root.tag)

    items = []
    if root_name in ("assessmentItem", "qti-assessment-item"):
        items = [root]
    else:
        items = [
            el for el in root.iter() if _local_name(el.tag) in ("assessmentItem", "qti-assessment-item")
        ]

    if not items:
        raise ValueError("No QTI assessmentItem elements found in XML")

    exam_meta = {}
    if root_name in ("assessmentTest", "qti-assessment-test"):
        title = root.attrib.get("title")
        if title:
            exam_meta["title"] = title.strip()

    errors = []
    questions = []

    for idx, item in enumerate(items, start=1):
        title_attr = str(item.attrib.get("title") or "").strip()

        # Collect responseDeclarations
        resp_correct = {}
        resp_cardinality = {}
        points = 1

        for el in item.iter():
            lname = _local_name(el.tag)
            if lname in ("responseDeclaration", "qti-response-declaration"):
                rid = el.attrib.get("identifier") or "RESPONSE"
                resp_cardinality[rid] = (el.attrib.get("cardinality") or "single").lower()
                vals = []
                for cr in el.iter():
                    if _local_name(cr.tag) in ("correctResponse", "qti-correct-response"):
                        for v in cr.iter():
                            if _local_name(v.tag) in ("value", "qti-value"):
                                vt = _clean_html_text("".join(v.itertext()))
                                if vt:
                                    vals.append(vt)
                resp_correct[rid] = vals
            elif lname in ("outcomeDeclaration", "qti-outcome-declaration"):
                oid = (el.attrib.get("identifier") or "").upper()
                if oid in ("SCORE", "MAXSCORE"):
                    for v in el.iter():
                        if _local_name(v.tag) in ("value", "qti-value"):
                            parsed_pts = _parse_int("".join(v.itertext()), default=None)
                            if parsed_pts and parsed_pts >= 1:
                                points = parsed_pts

        item_body = next(
            (el for el in item.iter() if _local_name(el.tag) in ("itemBody", "qti-item-body")),
            None,
        )
        prompt = _extract_qti_prompt(item_body) or title_attr

        rubric_parts = []
        for el in item.iter():
            if _local_name(el.tag) in ("rubricBlock", "qti-rubric-block"):
                rt = _clean_html_text("".join(el.itertext()))
                if rt:
                    rubric_parts.append(rt)
        rubric = " ".join(rubric_parts).strip()

        choice_int = next(
            (
                el
                for el in item.iter()
                if _local_name(el.tag) in ("choiceInteraction", "qti-choice-interaction")
            ),
            None,
        )
        ext_text_int = next(
            (
                el
                for el in item.iter()
                if _local_name(el.tag) in ("extendedTextInteraction", "qti-extended-text-interaction")
            ),
            None,
        )
        text_entry_int = next(
            (
                el
                for el in item.iter()
                if _local_name(el.tag) in ("textEntryInteraction", "qti-text-entry-interaction")
            ),
            None,
        )

        raw_q = None
        if choice_int is not None:
            rid = choice_int.attrib.get("responseIdentifier") or "RESPONSE"
            max_choices = _parse_int(choice_int.attrib.get("maxChoices"), default=1)
            cardinality = resp_cardinality.get(rid, "single")
            is_multi = cardinality == "multiple" or (max_choices is not None and (max_choices == 0 or max_choices > 1))

            options = []
            id_to_idx = {}
            for sc in choice_int.iter():
                if _local_name(sc.tag) in ("simpleChoice", "qti-simple-choice"):
                    cid = sc.attrib.get("identifier") or str(len(options))
                    opt_text = _clean_html_text("".join(sc.itertext()))
                    id_to_idx[cid] = len(options)
                    options.append(opt_text)

            correct_vals = resp_correct.get(rid) or next(iter(resp_correct.values()), [])
            mapped_indices = [id_to_idx[c] for c in correct_vals if c in id_to_idx]

            if is_multi:
                raw_q = {
                    "question_type": "mcq_multi",
                    "prompt": prompt,
                    "options": options,
                    "correct_indices": mapped_indices,
                    "points": points,
                }
            else:
                raw_q = {
                    "question_type": "mcq_single",
                    "prompt": prompt,
                    "options": options,
                    "correct_index": mapped_indices[0] if mapped_indices else None,
                    "points": points,
                }

        elif text_entry_int is not None:
            rid = text_entry_int.attrib.get("responseIdentifier") or "RESPONSE"
            correct_vals = resp_correct.get(rid) or next(iter(resp_correct.values()), [])
            raw_q = {
                "question_type": "short_answer",
                "prompt": prompt,
                "expected_keywords": correct_vals,
                "rubric": rubric,
                "points": points,
            }

        elif ext_text_int is not None:
            raw_q = {
                "question_type": "short_answer",
                "prompt": prompt,
                "expected_keywords": [],
                "rubric": rubric,
                "points": points,
            }

        else:
            _add_error(
                errors,
                idx,
                "question_type",
                "Unsupported QTI interaction (expected choiceInteraction, textEntryInteraction, or extendedTextInteraction)",
            )
            continue

        norm_q = _validate_and_normalize_question(raw_q, idx, errors)
        if norm_q is not None:
            questions.append(norm_q)

    return exam_meta, questions, errors


def _moodle_text(parent, child_name):
    el = parent.find(child_name)
    if el is None:
        return ""
    fmt = (el.attrib.get("format") or "").lower()
    text_el = el.find("text")
    raw = text_el.text if text_el is not None and text_el.text is not None else "".join(el.itertext())
    return _clean_html_text(raw, is_html=(fmt == "html" or "<" in (raw or "")))


def _parse_moodle_xml(content):
    root = _safe_parse_xml(content)
    q_elements = [el for el in root.iter() if _local_name(el.tag) == "question"]
    if not q_elements:
        raise ValueError("No <question> elements found in Moodle XML")

    errors = []
    questions = []
    q_index = 0

    for q_el in q_elements:
        m_type = (q_el.attrib.get("type") or "").strip().lower()
        if m_type == "category":
            continue

        q_index += 1
        prompt = _moodle_text(q_el, "questiontext")
        default_grade = _parse_float(q_el.findtext("defaultgrade"), default=1.0)
        points = max(1, round(default_grade)) if default_grade and default_grade > 0 else 1

        answers = []
        for ans_el in q_el.findall("answer"):
            fraction = _parse_float(ans_el.attrib.get("fraction"), default=0.0) or 0.0
            ans_fmt = (ans_el.attrib.get("format") or "").lower()
            text_el = ans_el.find("text")
            raw_ans = text_el.text if text_el is not None and text_el.text is not None else ""
            ans_text = _clean_html_text(raw_ans, is_html=(ans_fmt == "html" or "<" in raw_ans))
            answers.append((ans_text, fraction))

        if m_type == "multichoice":
            single_text = (q_el.findtext("single") or "true").strip().lower()
            correct_indices = [i for i, (_, frac) in enumerate(answers) if frac > 0]
            options = [txt for txt, _ in answers]
            is_multi = single_text in ("false", "0", "no") or len(correct_indices) > 1
            if is_multi:
                raw_q = {
                    "question_type": "mcq_multi",
                    "prompt": prompt,
                    "options": options,
                    "correct_indices": correct_indices,
                    "points": points,
                }
            else:
                raw_q = {
                    "question_type": "mcq_single",
                    "prompt": prompt,
                    "options": options,
                    "correct_index": correct_indices[0] if correct_indices else None,
                    "points": points,
                }

        elif m_type == "truefalse":
            options = [txt for txt, _ in answers]
            correct_indices = [i for i, (_, frac) in enumerate(answers) if frac > 0]
            raw_q = {
                "question_type": "mcq_single",
                "prompt": prompt,
                "options": options,
                "correct_index": correct_indices[0] if correct_indices else None,
                "points": points,
            }

        elif m_type == "shortanswer":
            keywords = [txt for txt, frac in answers if frac > 0 and txt]
            rubric = _moodle_text(q_el, "generalfeedback")
            raw_q = {
                "question_type": "short_answer",
                "prompt": prompt,
                "expected_keywords": keywords,
                "rubric": rubric,
                "points": points,
            }

        elif m_type == "essay":
            rubric = _moodle_text(q_el, "graderinfo") or _moodle_text(q_el, "generalfeedback")
            raw_q = {
                "question_type": "short_answer",
                "prompt": prompt,
                "expected_keywords": [],
                "rubric": rubric,
                "points": points,
            }

        else:
            _add_error(
                errors,
                q_index,
                "question_type",
                f"Unsupported Moodle question type '{m_type}' (supported: multichoice, truefalse, shortanswer, essay)",
            )
            continue

        norm_q = _validate_and_normalize_question(raw_q, q_index, errors)
        if norm_q is not None:
            questions.append(norm_q)

    return {}, questions, errors


def parse_and_validate_import(content, fmt="auto"):
    """
    Parse and validate question bank content from CSV, JSON, QTI XML, or Moodle XML.
    Returns structured validation preview dictionary.
    """
    detected = detect_format(content, requested_format=fmt)

    if detected == "csv":
        exam_meta, questions, errors = _parse_csv(content)
    elif detected == "json":
        exam_meta, questions, errors = _parse_json(content)
    elif detected == "qti":
        exam_meta, questions, errors = _parse_qti(content)
    elif detected == "moodle_xml":
        exam_meta, questions, errors = _parse_moodle_xml(content)
    else:
        raise ValueError(f"Unsupported format: {detected}")

    type_breakdown = dict(Counter(q["question_type"] for q in questions))

    return {
        "format_detected": detected,
        "valid_count": len(questions),
        "error_count": len(errors),
        "errors": errors,
        "exam_meta": exam_meta,
        "questions": questions,
        "type_breakdown": type_breakdown,
    }


def get_import_template(fmt="csv"):
    """Return (content, mimetype, filename) for a ready-to-fill sample import template."""
    cleaned = str(fmt or "csv").strip().lower()
    if cleaned == "csv":
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow([
            "question_type",
            "prompt",
            "options",
            "correct_index_or_indices",
            "points",
            "expected_keywords",
            "rubric",
            "instructions",
            "allowed_extensions",
            "language",
            "starter_code",
        ])
        writer.writerow([
            "mcq_single",
            "Which HTTP status code indicates Unauthorized?",
            "200 OK|401 Unauthorized|403 Forbidden|404 Not Found",
            "1",
            "2",
            "",
            "",
            "",
            "",
            "",
            "",
        ])
        writer.writerow([
            "mcq_multi",
            "Select all idempotent HTTP methods.",
            "GET|POST|PUT|DELETE",
            "0;2;3",
            "3",
            "",
            "",
            "",
            "",
            "",
            "",
        ])
        writer.writerow([
            "short_answer",
            "Briefly explain what SQL injection prevention relies on.",
            "",
            "",
            "4",
            "parameterized|prepared",
            "Award full credit if parameterized queries or prepared statements are clearly mentioned.",
            "",
            "",
            "",
            "",
        ])
        writer.writerow([
            "exercise_upload",
            "Upload your system architecture diagram and brief explanation.",
            "",
            "",
            "10",
            "",
            "",
            "Submit a PDF or PNG diagram along with a short summary note.",
            ".pdf|.png|.txt",
            "",
            "",
        ])
        return buf.getvalue(), "text/csv", "exam_import_template.csv"

    if cleaned == "json":
        sample = {
            "exam_id": "sample_imported_exam",
            "title": "Sample Imported Assessment",
            "description": "Demonstrates mcq_single, mcq_multi, short_answer, and exercise_upload.",
            "duration_seconds": 1800,
            "pool_size": None,
            "shuffle_options": False,
            "questions": [
                {
                    "question_type": "mcq_single",
                    "prompt": "Which HTTP status code indicates Unauthorized?",
                    "options": ["200 OK", "401 Unauthorized", "403 Forbidden", "404 Not Found"],
                    "correct_index": 1,
                    "points": 2,
                },
                {
                    "question_type": "mcq_multi",
                    "prompt": "Select all idempotent HTTP methods.",
                    "options": ["GET", "POST", "PUT", "DELETE"],
                    "metadata": {"correct_indices": [0, 2, 3]},
                    "points": 3,
                },
                {
                    "question_type": "short_answer",
                    "prompt": "Briefly explain what SQL injection prevention relies on.",
                    "points": 4,
                    "metadata": {
                        "expected_keywords": ["parameterized", "prepared"],
                        "rubric": "Award full credit if parameterized queries or prepared statements are mentioned.",
                        "case_sensitive": False,
                        "max_length": 2000,
                    },
                },
                {
                    "question_type": "exercise_upload",
                    "prompt": "Upload your system architecture diagram and brief explanation.",
                    "points": 10,
                    "metadata": {
                        "instructions": "Submit a PDF or PNG diagram along with a short summary note.",
                        "allowed_extensions": [".pdf", ".png", ".txt"],
                        "max_file_mb": 5,
                    },
                },
            ],
        }
        return json.dumps(sample, indent=2), "application/json", "exam_import_template.json"

    raise ValueError("Template format must be 'csv' or 'json'")
