import { useCallback, useLayoutEffect, useRef, useState } from "react";
import { AlertTriangleIcon, CheckCircleIcon, RefreshIcon } from "./Icons";

const TAB_SPACES = "    ";

function getStatusBadgeClass(status) {
  const normalized = String(status || "").toUpperCase();
  if (normalized === "PASSED") return "badge--completed";
  if (normalized === "TIMEOUT") return "badge--flagged";
  return "badge--terminated";
}

export default function CodeEditor({
  id = "code-editor-input",
  label = "Code Editor",
  value = "",
  onChange,
  language = "python",
  starterCode = "",
  sampleTestCases = [],
  hiddenTestCount = 0,
  onRunTests,
  placeholder = "// Write your solution here...",
  disabled = false,
}) {
  const codeText = typeof value === "string" ? value : "";
  const [running, setRunning] = useState(false);
  const [runResult, setRunResult] = useState(null);
  const [runError, setRunError] = useState("");
  const [activeSampleIdx, setActiveSampleIdx] = useState(0);

  const textareaRef = useRef(null);
  const gutterRef = useRef(null);
  const pendingSelectionRef = useRef(null);

  useLayoutEffect(() => {
    const el = textareaRef.current;
    if (el && pendingSelectionRef.current !== null) {
      const pos = pendingSelectionRef.current;
      pendingSelectionRef.current = null;
      el.selectionStart = pos;
      el.selectionEnd = pos;
    }
  }, [codeText]);

  const lines = codeText.split("\n");
  const lineCount = Math.max(8, lines.length);

  const handleScroll = useCallback(() => {
    if (gutterRef.current && textareaRef.current) {
      gutterRef.current.scrollTop = textareaRef.current.scrollTop;
    }
  }, []);

  const handleKeyDown = useCallback(
    (e) => {
      if (e.key === "Tab" && !e.ctrlKey && !e.metaKey && !e.altKey) {
        e.preventDefault();
        const el = e.currentTarget;
        const start = typeof el.selectionStart === "number" ? el.selectionStart : codeText.length;
        const end = typeof el.selectionEnd === "number" ? el.selectionEnd : codeText.length;
        const nextValue = codeText.slice(0, start) + TAB_SPACES + codeText.slice(end);
        pendingSelectionRef.current = start + TAB_SPACES.length;
        onChange?.(nextValue);
      }
    },
    [codeText, onChange]
  );

  const handleReset = () => {
    setRunError("");
    onChange?.(starterCode || "");
  };

  const handleRunSampleTests = async () => {
    if (!onRunTests || running) return;
    setRunning(true);
    setRunError("");
    try {
      const result = await onRunTests(codeText, language);
      setRunResult(result || null);
    } catch (err) {
      setRunError(err?.message || "Failed to execute sample tests.");
    } finally {
      setRunning(false);
    }
  };

  const sampleList = Array.isArray(sampleTestCases) ? sampleTestCases : [];
  const safeSampleIdx = Math.min(activeSampleIdx, Math.max(0, sampleList.length - 1));
  const activeSample = sampleList[safeSampleIdx] || null;

  return (
    <div className="code-editor-shell">
      <div className="code-editor-toolbar">
        <div style={{ display: "flex", alignItems: "center", gap: "0.5rem", flexWrap: "wrap" }}>
          <label htmlFor={id} className="form-label" style={{ margin: 0 }}>
            {label}
          </label>
          <span className="meta-tag mono" data-testid="code-language-badge">
            {language || "python"}
          </span>
          {(sampleList.length > 0 || hiddenTestCount > 0) && (
            <span className="form-hint mono">
              {sampleList.length} sample
              {hiddenTestCount > 0 ? ` • ${hiddenTestCount} hidden` : ""}
            </span>
          )}
        </div>

        <div style={{ display: "flex", alignItems: "center", gap: "0.5rem", flexWrap: "wrap" }}>
          <button
            type="button"
            className="btn btn--ghost btn--sm"
            onClick={handleReset}
            disabled={disabled || running}
          >
            <RefreshIcon size={14} />
            <span>Reset Starter Code</span>
          </button>

          {onRunTests && (
            <button
              type="button"
              className="btn btn--primary btn--sm"
              onClick={handleRunSampleTests}
              disabled={disabled || running}
            >
              <span>{running ? "Running..." : "Run Sample Tests"}</span>
            </button>
          )}
        </div>
      </div>

      <div className="code-editor-surface">
        <div ref={gutterRef} className="code-editor-gutter mono" aria-hidden="true">
          {Array.from({ length: lineCount }, (_, i) => (
            <div key={i + 1} className="code-editor-line-num">
              {i + 1}
            </div>
          ))}
        </div>
        <textarea
          ref={textareaRef}
          id={id}
          className="code-editor-textarea mono"
          rows={Math.max(10, Math.min(24, lineCount + 1))}
          value={codeText}
          placeholder={placeholder}
          disabled={disabled}
          spellCheck={false}
          autoCapitalize="off"
          autoComplete="off"
          autoCorrect="off"
          onScroll={handleScroll}
          onKeyDown={handleKeyDown}
          onChange={(e) => onChange?.(e.target.value)}
        />
      </div>

      {sampleList.length > 0 && !runResult && activeSample && (
        <div className="code-console-panel">
          <div className="code-console-header">
            <span className="code-console-title">Sample Test Cases</span>
            <div className="code-case-tabs" role="tablist" aria-label="Sample test cases">
              {sampleList.map((_, idx) => (
                <button
                  key={idx}
                  type="button"
                  role="tab"
                  aria-selected={safeSampleIdx === idx}
                  className={`code-case-tab mono ${safeSampleIdx === idx ? "code-case-tab--active" : ""}`}
                  onClick={() => setActiveSampleIdx(idx)}
                >
                  Sample #{idx + 1}
                </button>
              ))}
            </div>
          </div>
          <div className="code-io-grid">
            <div>
              <span className="code-io-label">Input</span>
              <pre className="code-io-pre mono">{activeSample.input || "(empty)"}</pre>
            </div>
            <div>
              <span className="code-io-label">Expected Output</span>
              <pre className="code-io-pre mono">{activeSample.expected_output || "(empty)"}</pre>
            </div>
          </div>
        </div>
      )}

      {runError && (
        <div className="alert alert--error" role="alert" style={{ marginTop: "0.5rem", marginBottom: 0 }}>
          <AlertTriangleIcon size={16} />
          <span>{runError}</span>
        </div>
      )}

      {runResult && (
        <div className="code-console-panel" role="region" aria-label="Sample test results">
          <div className="code-test-summary">
            <div style={{ display: "flex", alignItems: "center", gap: "0.5rem" }}>
              {runResult.passed === runResult.total && runResult.total > 0 ? (
                <span style={{ color: "var(--success)", display: "inline-flex" }}>
                  <CheckCircleIcon size={16} />
                </span>
              ) : (
                <span style={{ color: "var(--warning)", display: "inline-flex" }}>
                  <AlertTriangleIcon size={16} />
                </span>
              )}
              <strong className="mono" style={{ fontSize: "0.875rem" }}>
                Passed {runResult.passed ?? 0} / {runResult.total ?? 0} sample test
                {runResult.total === 1 ? "" : "s"}
              </strong>
            </div>
            {runResult.backend && (
              <span className="meta-tag mono">{runResult.backend}</span>
            )}
          </div>

          {Array.isArray(runResult.results) && runResult.results.length > 0 ? (
            <div className="code-result-list">
              {runResult.results.map((r, i) => (
                <div key={r.index ?? i} className="code-result-row">
                  <div className="code-test-card-header">
                    <div style={{ display: "flex", alignItems: "center", gap: "0.5rem" }}>
                      <span className="mono" style={{ fontWeight: 600, fontSize: "0.8125rem" }}>
                        Test #{(r.index ?? i) + 1}
                      </span>
                      <span className={`badge ${getStatusBadgeClass(r.status)} mono`}>
                        {r.status || (r.passed ? "PASSED" : "FAILED")}
                      </span>
                    </div>
                    <span className="mono" style={{ fontSize: "0.75rem", color: "var(--text-muted)" }}>
                      {typeof r.runtime_ms === "number" ? `${r.runtime_ms} ms` : "—"}
                    </span>
                  </div>

                  <div className="code-io-grid">
                    <div>
                      <span className="code-io-label">Expected Output</span>
                      <pre className="code-io-pre mono">{r.expected_output || "(empty)"}</pre>
                    </div>
                    <div>
                      <span className="code-io-label">Actual Output</span>
                      <pre className="code-io-pre mono">{r.stdout || "(empty)"}</pre>
                    </div>
                  </div>

                  {r.stderr && (
                    <div style={{ marginTop: "0.5rem" }}>
                      <span className="code-io-label" style={{ color: "var(--danger)" }}>
                        Stderr
                      </span>
                      <pre className="code-io-pre code-io-pre--error mono">{r.stderr}</pre>
                    </div>
                  )}
                </div>
              ))}
            </div>
          ) : (
            <p style={{ margin: "0.5rem 0 0", fontSize: "0.8125rem", color: "var(--text-muted)" }}>
              No sample test cases are configured for this question.
            </p>
          )}
        </div>
      )}
    </div>
  );
}
