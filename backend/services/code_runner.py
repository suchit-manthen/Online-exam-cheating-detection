"""
Sandboxed code execution service for coding questions (Phase 3).

Supports three execution backends:
  1. Judge0 CE (`JUDGE0_URL`)
  2. Piston (`PISTON_URL`)
  3. Hardened local dev sandbox (`local_sandbox`) for Python and JavaScript,
     strictly disabled in production unless `ALLOW_LOCAL_CODE_SANDBOX=True`.
"""

import base64
import json
import logging
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

from config import Config

logger = logging.getLogger(__name__)

MAX_CODE_BYTES = 32768
SUPPORTED_LANGUAGES = frozenset({"python", "javascript", "java", "cpp"})
_LANGUAGE_ALIASES = {
    "py": "python",
    "python": "python",
    "python3": "python",
    "js": "javascript",
    "javascript": "javascript",
    "node": "javascript",
    "nodejs": "javascript",
    "java": "java",
    "cpp": "cpp",
    "c++": "cpp",
}
_JUDGE0_LANGUAGE_IDS = {
    "python": 71,      # Python 3
    "javascript": 63,  # Node.js
    "java": 62,        # OpenJDK
    "cpp": 54,         # GCC C++
}
_PISTON_LANGUAGE_MAP = {
    "python": ("python", "3.10.0", "main.py"),
    "javascript": ("javascript", "18.15.0", "main.js"),
    "java": ("java", "15.0.2", "Main.java"),
    "cpp": ("c++", "10.2.0", "main.cpp"),
}
_SAFE_ENV_KEYS = (
    "PATH",
    "SYSTEMROOT",
    "COMSPEC",
    "WINDIR",
    "PATHEXT",
    "LANG",
    "LC_ALL",
)
_SCRUBBED_ENV_PREFIXES = ("AWS_", "S3_", "FLASK_", "TF_", "JUDGE0_", "PISTON_")
_SCRUBBED_ENV_KEYS = frozenset({
    "DATABASE_URL",
    "JWT_SECRET_KEY",
    "REDIS_URL",
    "PGPASSWORD",
    "SECRET_KEY",
})


class CodeRunnerUnavailableError(RuntimeError):
    """Raised when no usable code execution backend is available for the request."""


def normalize_language(language):
    cleaned = str(language or "python").strip().lower()
    canonical = _LANGUAGE_ALIASES.get(cleaned)
    if not canonical:
        raise ValueError(
            f"Unsupported language '{language}'. Supported: {', '.join(sorted(SUPPORTED_LANGUAGES))}"
        )
    return canonical


def normalize_output(text):
    """Normalize CRLF/CR line endings and strip per-line trailing spaces + trailing newlines."""
    if text is None:
        return ""
    lines = str(text).replace("\r\n", "\n").replace("\r", "\n").split("\n")
    return "\n".join(line.rstrip() for line in lines).rstrip("\n")


def _truncate_output(raw_bytes, max_bytes):
    if not raw_bytes:
        return ""
    if len(raw_bytes) <= max_bytes:
        return raw_bytes.decode("utf-8", errors="replace")
    clipped = raw_bytes[:max_bytes].decode("utf-8", errors="replace")
    return f"{clipped}\n...[output truncated]"


def _truncate_text(text, max_bytes):
    if not text:
        return ""
    raw = str(text).encode("utf-8", errors="replace")
    return _truncate_output(raw, max_bytes)


def resolve_runner_backend():
    """Select active runner backend from Config while enforcing production sandbox guard."""
    configured = (getattr(Config, "CODE_RUNNER_BACKEND", "auto") or "auto").strip().lower()
    judge0_url = (getattr(Config, "JUDGE0_URL", None) or "").strip().rstrip("/")
    piston_url = (getattr(Config, "PISTON_URL", None) or "").strip().rstrip("/")
    is_prod = bool(getattr(Config, "IS_PRODUCTION", False))
    allow_local = bool(getattr(Config, "ALLOW_LOCAL_CODE_SANDBOX", False))

    if configured == "auto":
        if judge0_url:
            return "judge0"
        if piston_url:
            return "piston"
        if is_prod and not allow_local:
            raise CodeRunnerUnavailableError(
                "Local code sandbox is disabled in production. Configure JUDGE0_URL or PISTON_URL."
            )
        return "local_sandbox"

    if configured == "judge0":
        if not judge0_url:
            raise CodeRunnerUnavailableError("CODE_RUNNER_BACKEND='judge0' requires JUDGE0_URL.")
        return "judge0"

    if configured == "piston":
        if not piston_url:
            raise CodeRunnerUnavailableError("CODE_RUNNER_BACKEND='piston' requires PISTON_URL.")
        return "piston"

    if configured == "local_sandbox":
        if is_prod and not allow_local:
            raise CodeRunnerUnavailableError(
                "Local code sandbox is disabled in production unless ALLOW_LOCAL_CODE_SANDBOX=True."
            )
        return "local_sandbox"

    raise CodeRunnerUnavailableError(f"Unsupported CODE_RUNNER_BACKEND '{configured}'.")


def _build_scrubbed_env(tmpdir):
    env = {}
    for key in _SAFE_ENV_KEYS:
        if key in os.environ:
            env[key] = os.environ[key]
    for key in list(env.keys()):
        if key in _SCRUBBED_ENV_KEYS or key.startswith(_SCRUBBED_ENV_PREFIXES):
            env.pop(key, None)
    env["TEMP"] = tmpdir
    env["TMP"] = tmpdir
    env["TMPDIR"] = tmpdir
    env["PYTHONNOUSERSITE"] = "1"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return env


def _find_node_executable():
    found = shutil.which("node")
    if found:
        return found
    if os.name == "nt":
        win_node = r"C:\Program Files\nodejs\node.exe"
        if os.path.isfile(win_node):
            return win_node
    return None


def _run_local_case(language, source_code, stdin_text, expected_output, timeout_seconds, max_output_bytes):
    if language not in ("python", "javascript"):
        raise CodeRunnerUnavailableError(
            f"Local dev sandbox supports python and javascript only (got '{language}'). Configure JUDGE0_URL or PISTON_URL."
        )

    with tempfile.TemporaryDirectory(prefix="secureexam_sandbox_") as tmpdir:
        if language == "python":
            script_path = os.path.join(tmpdir, "solution.py")
            cmd = [sys.executable, "-I", script_path]
        else:
            node_exe = _find_node_executable()
            if not node_exe:
                raise CodeRunnerUnavailableError(
                    "Node.js runtime not found for JavaScript execution."
                )
            script_path = os.path.join(tmpdir, "solution.js")
            cmd = [node_exe, script_path]

        with open(script_path, "w", encoding="utf-8") as fh:
            fh.write(source_code)

        clean_env = _build_scrubbed_env(tmpdir)
        start = time.monotonic()
        timed_out = False
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            cwd=tmpdir,
            env=clean_env,
        )
        try:
            stdout_bytes, stderr_bytes = proc.communicate(
                input=str(stdin_text or "").encode("utf-8"),
                timeout=timeout_seconds,
            )
            returncode = proc.returncode
        except subprocess.TimeoutExpired:
            timed_out = True
            proc.kill()
            try:
                stdout_bytes, stderr_bytes = proc.communicate(timeout=2)
            except Exception:  # noqa: BLE001
                stdout_bytes, stderr_bytes = b"", b""
            returncode = -1
        runtime_ms = round((time.monotonic() - start) * 1000, 2)

    stdout_str = _truncate_output(stdout_bytes, max_output_bytes)
    stderr_str = _truncate_output(stderr_bytes, max_output_bytes)

    if timed_out:
        status = "TIMEOUT"
        if not stderr_str:
            stderr_str = f"Execution timed out after {timeout_seconds:g}s"
        passed = False
    elif returncode != 0:
        status = "ERROR"
        passed = False
    else:
        passed = normalize_output(stdout_str) == normalize_output(expected_output)
        status = "PASSED" if passed else "FAILED"

    return {
        "passed": passed,
        "status": status,
        "runtime_ms": runtime_ms,
        "stdout": stdout_str,
        "stderr": stderr_str,
    }


def _decode_b64_text(value, max_output_bytes):
    if not value:
        return ""
    try:
        raw = base64.b64decode(str(value).encode("ascii"), validate=False)
        return _truncate_output(raw, max_output_bytes)
    except Exception:  # noqa: BLE001
        return _truncate_text(str(value), max_output_bytes)


def _run_judge0_case(language, source_code, stdin_text, expected_output, timeout_seconds, max_output_bytes):
    judge0_url = (getattr(Config, "JUDGE0_URL", None) or "").strip().rstrip("/")
    api_key = (getattr(Config, "JUDGE0_API_KEY", None) or "").strip()
    lang_id = _JUDGE0_LANGUAGE_IDS.get(language)
    if lang_id is None:
        raise CodeRunnerUnavailableError(f"Judge0 language mapping unavailable for '{language}'.")

    endpoint = f"{judge0_url}/submissions?base64_encoded=true&wait=true"
    payload = {
        "language_id": lang_id,
        "source_code": base64.b64encode(source_code.encode("utf-8")).decode("ascii"),
        "stdin": base64.b64encode(str(stdin_text or "").encode("utf-8")).decode("ascii"),
        "cpu_time_limit": float(timeout_seconds),
        "wall_time_limit": float(timeout_seconds) + 2.0,
        "memory_limit": 128000,
    }
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["X-Auth-Token"] = api_key

    req = urllib.request.Request(
        endpoint,
        data=json.dumps(payload).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=float(timeout_seconds) + 10.0) as resp:
            body = json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, json.JSONDecodeError) as exc:
        raise CodeRunnerUnavailableError(f"Judge0 request failed: {exc}") from exc

    stdout_str = _decode_b64_text(body.get("stdout"), max_output_bytes)
    stderr_str = _decode_b64_text(body.get("stderr"), max_output_bytes)
    compile_out = _decode_b64_text(body.get("compile_output"), max_output_bytes)
    message = _decode_b64_text(body.get("message"), max_output_bytes)

    status_obj = body.get("status") or {}
    status_id = int(status_obj.get("id") or 0)
    time_raw = body.get("time")
    try:
        runtime_ms = round(float(time_raw) * 1000, 2) if time_raw is not None else 0.0
    except (TypeError, ValueError):
        runtime_ms = 0.0

    if status_id == 5:
        status = "TIMEOUT"
        passed = False
        stderr_str = stderr_str or message or f"Execution timed out after {timeout_seconds:g}s"
    elif status_id == 6:
        status = "ERROR"
        passed = False
        stderr_str = compile_out or stderr_str or "Compilation error"
    elif status_id >= 7:
        status = "ERROR"
        passed = False
        stderr_str = stderr_str or message or status_obj.get("description") or "Runtime error"
    elif status_id == 4:
        status = "FAILED"
        passed = False
    elif status_id == 3:
        passed = normalize_output(stdout_str) == normalize_output(expected_output)
        status = "PASSED" if passed else "FAILED"
    else:
        # In case a mock or self-hosted instance omits standard status_id=3
        if stderr_str or compile_out:
            status = "ERROR"
            passed = False
            stderr_str = stderr_str or compile_out
        else:
            passed = normalize_output(stdout_str) == normalize_output(expected_output)
            status = "PASSED" if passed else "FAILED"

    return {
        "passed": passed,
        "status": status,
        "runtime_ms": runtime_ms,
        "stdout": stdout_str,
        "stderr": stderr_str,
    }


def _run_piston_case(language, source_code, stdin_text, expected_output, timeout_seconds, max_output_bytes):
    piston_url = (getattr(Config, "PISTON_URL", None) or "").strip().rstrip("/")
    mapping = _PISTON_LANGUAGE_MAP.get(language)
    if mapping is None:
        raise CodeRunnerUnavailableError(f"Piston language mapping unavailable for '{language}'.")

    piston_lang, piston_ver, filename = mapping
    endpoint = f"{piston_url}/api/v2/execute"
    payload = {
        "language": piston_lang,
        "version": piston_ver,
        "files": [{"name": filename, "content": source_code}],
        "stdin": str(stdin_text or ""),
        "run_timeout": int(float(timeout_seconds) * 1000),
        "compile_timeout": 10000,
        "run_memory_limit": 134217728,
    }
    req = urllib.request.Request(
        endpoint,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    start = time.monotonic()
    try:
        with urllib.request.urlopen(req, timeout=float(timeout_seconds) + 10.0) as resp:
            body = json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, json.JSONDecodeError) as exc:
        raise CodeRunnerUnavailableError(f"Piston request failed: {exc}") from exc
    runtime_ms = round((time.monotonic() - start) * 1000, 2)

    compile_res = body.get("compile") or {}
    run_res = body.get("run") or {}
    if compile_res and int(compile_res.get("code") or 0) != 0:
        err_text = compile_res.get("stderr") or compile_res.get("output") or "Compilation error"
        return {
            "passed": False,
            "status": "ERROR",
            "runtime_ms": runtime_ms,
            "stdout": _truncate_text(compile_res.get("stdout"), max_output_bytes),
            "stderr": _truncate_text(err_text, max_output_bytes),
        }

    stdout_str = _truncate_text(run_res.get("stdout"), max_output_bytes)
    stderr_str = _truncate_text(run_res.get("stderr"), max_output_bytes)
    signal_name = str(run_res.get("signal") or "").upper()
    run_msg = str(run_res.get("message") or "").lower()
    exit_code = int(run_res.get("code") or 0)

    if signal_name == "SIGKILL" or "timeout" in run_msg or "time limit" in run_msg:
        status = "TIMEOUT"
        passed = False
        stderr_str = stderr_str or f"Execution timed out after {timeout_seconds:g}s"
    elif exit_code != 0:
        status = "ERROR"
        passed = False
    else:
        passed = normalize_output(stdout_str) == normalize_output(expected_output)
        status = "PASSED" if passed else "FAILED"

    return {
        "passed": passed,
        "status": status,
        "runtime_ms": runtime_ms,
        "stdout": stdout_str,
        "stderr": stderr_str,
    }


def run_code_test_cases(
    language,
    source_code,
    test_cases,
    include_hidden=False,
    timeout_seconds=None,
):
    """Execute source_code against test_cases using the configured sandbox backend."""
    if not isinstance(source_code, str):
        raise ValueError("source_code must be a string")

    canonical_lang = normalize_language(language)
    backend = resolve_runner_backend()

    effective_timeout = float(
        timeout_seconds
        if timeout_seconds is not None
        else getattr(Config, "CODE_EXECUTION_TIMEOUT_SECONDS", 3.0) or 3.0
    )
    max_output_bytes = int(getattr(Config, "CODE_MAX_OUTPUT_BYTES", 16384) or 16384)

    raw_cases = test_cases if isinstance(test_cases, list) else []
    selected_cases = []
    for tc in raw_cases:
        if not isinstance(tc, dict):
            continue
        is_hidden = bool(tc.get("is_hidden") or tc.get("hidden"))
        if not include_hidden and is_hidden:
            continue
        selected_cases.append((tc, is_hidden))

    runner_fn = {
        "local_sandbox": _run_local_case,
        "judge0": _run_judge0_case,
        "piston": _run_piston_case,
    }[backend]

    results = []
    passed_count = 0
    earned_weight = 0.0
    total_weight = 0.0

    for idx, (tc, is_hidden) in enumerate(selected_cases):
        stdin_text = str(tc.get("input") or "")
        expected_output = str(tc.get("expected_output") or "")
        try:
            weight = float(tc.get("weight", 1.0) if tc.get("weight") is not None else 1.0)
        except (TypeError, ValueError):
            weight = 1.0
        if weight <= 0:
            weight = 1.0
        total_weight += weight

        case_res = runner_fn(
            canonical_lang,
            source_code,
            stdin_text,
            expected_output,
            effective_timeout,
            max_output_bytes,
        )
        if case_res["passed"]:
            passed_count += 1
            earned_weight += weight

        results.append({
            "index": idx,
            "passed": case_res["passed"],
            "is_hidden": is_hidden,
            "status": case_res["status"],
            "runtime_ms": case_res["runtime_ms"],
            "stdout": case_res["stdout"],
            "stderr": case_res["stderr"],
            "expected_output": expected_output,
            "input": stdin_text,
        })

    return {
        "backend": backend,
        "passed": passed_count,
        "total": len(results),
        "earned_weight": round(earned_weight, 4),
        "total_weight": round(total_weight, 4),
        "results": results,
    }
