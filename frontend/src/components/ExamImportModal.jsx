import { useEffect, useId, useRef, useState } from "react";
import { API_BASE, apiRequest } from "../config/api";
import { authHeaders } from "../utils/auth";
import FileDropzone from "./FileDropzone";
import { AlertTriangleIcon, CheckCircleIcon } from "./Icons";

const FORMAT_OPTIONS = [
  { value: "auto", label: "Auto-detect" },
  { value: "csv", label: "CSV" },
  { value: "json", label: "JSON" },
  { value: "qti", label: "QTI XML" },
  { value: "moodle_xml", label: "Moodle XML" },
];

const TYPE_LABELS = {
  mcq_single: "Single Choice",
  mcq_multi: "Multi-Select",
  short_answer: "Short Answer",
  exercise_upload: "Exercise Upload",
  coding: "Coding",
};

export default function ExamImportModal({ open, exams = [], onClose, onImported, onUnauthorized }) {
  const dialogRef = useRef(null);
  const titleId = useId();
  const descId = useId();

  const [format, setFormat] = useState("auto");
  const [content, setContent] = useState("");
  const [fileName, setFileName] = useState("");
  const [mode, setMode] = useState("create");
  const [examId, setExamId] = useState("");
  const [title, setTitle] = useState("");
  const [description, setDescription] = useState("");
  const [durationMinutes, setDurationMinutes] = useState(30);
  const [targetExamId, setTargetExamId] = useState("");
  const [forceOverride, setForceOverride] = useState(false);

  const [preview, setPreview] = useState(null);
  const [validating, setValidating] = useState(false);
  const [importing, setImporting] = useState(false);
  const [downloading, setDownloading] = useState("");
  const [error, setError] = useState("");
  const [showForceOption, setShowForceOption] = useState(false);

  useEffect(() => {
    const el = dialogRef.current;
    if (!el) return;
    if (open && !el.open) {
      el.showModal?.();
    } else if (!open && el.open) {
      el.close?.();
    }
  }, [open]);

  useEffect(() => {
    if (open && exams.length > 0 && !targetExamId) {
      setTargetExamId(exams[0].exam_id);
    }
  }, [open, exams, targetExamId]);

  const resetState = () => {
    setFormat("auto");
    setContent("");
    setFileName("");
    setMode("create");
    setExamId("");
    setTitle("");
    setDescription("");
    setDurationMinutes(30);
    setForceOverride(false);
    setPreview(null);
    setError("");
    setShowForceOption(false);
  };

  const handleClose = () => {
    if (validating || importing) return;
    onClose?.();
  };

  const handleCancelEvent = (e) => {
    e.preventDefault();
    handleClose();
  };

  const handleDownloadTemplate = async (fmt) => {
    setDownloading(fmt);
    setError("");
    try {
      const res = await fetch(`${API_BASE}/admin/exams/import/template?format=${fmt}`, {
        headers: authHeaders(),
      });
      if (res.status === 401) {
        onUnauthorized?.();
        return;
      }
      if (!res.ok) {
        throw new Error(`Failed to download ${fmt.toUpperCase()} template (${res.status})`);
      }
      const text = await res.text();
      const blob = new Blob([text], {
        type: fmt === "json" ? "application/json" : "text/csv;charset=utf-8;",
      });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `exam_import_template.${fmt}`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
    } catch (err) {
      setError(err.message || `Failed to download ${fmt.toUpperCase()} template.`);
    } finally {
      setDownloading("");
    }
  };

  const handleFileChange = (e) => {
    const file = e.target.files?.[0];
    if (!file) return;
    setFileName(file.name);
    setPreview(null);
    setError("");
    setShowForceOption(false);
    const reader = new FileReader();
    reader.onload = () => {
      setContent(typeof reader.result === "string" ? reader.result : "");
    };
    reader.onerror = () => {
      setError("Failed to read the selected file.");
    };
    reader.readAsText(file, "utf-8");
  };

  const handleValidatePreview = async () => {
    if (!content.trim()) {
      setError("Please upload a file or paste question bank content first.");
      return;
    }
    setValidating(true);
    setError("");
    setPreview(null);
    setShowForceOption(false);

    try {
      const payload = {
        format,
        content,
      };
      if (mode === "create") {
        if (examId.trim()) payload.exam_id = examId.trim();
        if (title.trim()) payload.title = title.trim();
        if (description.trim()) payload.description = description.trim();
        if (durationMinutes) payload.duration_seconds = Math.round(Number(durationMinutes) * 60);
      } else if (targetExamId) {
        payload.exam_id = targetExamId;
      }

      const data = await apiRequest("/admin/exams/import/preview", {
        method: "POST",
        body: payload,
        onUnauthorized,
      });

      setPreview(data);

      // Auto-fill empty create fields from imported exam_meta
      const meta = data?.exam_meta || {};
      if (mode === "create") {
        if (!examId && meta.exam_id) setExamId(String(meta.exam_id));
        if (!title && meta.title) setTitle(String(meta.title));
        if (!description && meta.description) setDescription(String(meta.description));
        if (meta.duration_seconds && durationMinutes === 30) {
          setDurationMinutes(Math.max(1, Math.round(Number(meta.duration_seconds) / 60)));
        }
      }
    } catch (err) {
      setError(err.message || "Failed to validate import content.");
    } finally {
      setValidating(false);
    }
  };

  const handleConfirmImport = async () => {
    if (!preview || preview.valid_count === 0 || preview.error_count > 0) return;

    const resolvedExamId = mode === "create" ? examId.trim() : targetExamId;
    if (!resolvedExamId) {
      setError(
        mode === "create"
          ? "Exam ID is required to create a new exam."
          : "Please select a target exam."
      );
      return;
    }

    setImporting(true);
    setError("");
    try {
      const payload = {
        format,
        content,
        mode,
        exam_id: resolvedExamId,
        force: mode === "replace" && forceOverride,
      };
      if (mode === "create") {
        payload.title = title.trim() || resolvedExamId;
        payload.description = description.trim();
        payload.duration_seconds = Math.round(Number(durationMinutes || 30) * 60);
      }

      const data = await apiRequest("/admin/exams/import", {
        method: "POST",
        body: payload,
        onUnauthorized,
      });

      resetState();
      onImported?.(data);
    } catch (err) {
      if (err.status === 409 && err.code === "ONGOING_ATTEMPTS") {
        setShowForceOption(true);
      }
      setError(err.message || "Failed to import questions.");
    } finally {
      setImporting(false);
    }
  };

  const canCommit = Boolean(preview && preview.valid_count > 0 && preview.error_count === 0);

  return (
    <dialog
      ref={dialogRef}
      className="modal-dialog"
      style={{ maxWidth: 780, width: "min(94vw, 780px)", maxHeight: "90vh", overflowY: "auto" }}
      aria-labelledby={titleId}
      aria-describedby={descId}
      onCancel={handleCancelEvent}
    >
      <div className="modal-body" style={{ display: "grid", gap: "1rem" }}>
        <div className="modal-head-row">
          <div>
            <h2 id={titleId} className="modal-title" style={{ margin: 0 }}>
              Bulk Import Questions
            </h2>
            <p id={descId} className="modal-desc" style={{ marginTop: "0.25rem" }}>
              Import question banks from CSV (Excel-compatible), JSON, IMS QTI XML, or Moodle XML.
              Validate and preview every row before committing.
            </p>
          </div>
          <button
            type="button"
            className="modal-close-btn"
            onClick={handleClose}
            disabled={validating || importing}
            aria-label="Close bulk import dialog"
          >
            <svg width="16" height="16" viewBox="0 0 16 16" fill="none" aria-hidden="true">
              <path d="M4 4l8 8M12 4l-8 8" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" />
            </svg>
          </button>
        </div>

        {/* Templates & Format */}
        <div
          style={{
            display: "flex",
            alignItems: "center",
            justifyContent: "space-between",
            gap: "0.75rem",
            flexWrap: "wrap",
            padding: "0.75rem",
            background: "var(--surface-alt, var(--bg-subtle, rgba(148,163,184,0.08)))",
            borderRadius: "var(--radius-md, 8px)",
            border: "1px solid var(--border)",
          }}
        >
          <div style={{ display: "flex", gap: "0.5rem", flexWrap: "wrap", alignItems: "center" }}>
            <span style={{ fontSize: "0.8125rem", color: "var(--text-secondary)", fontWeight: 500 }}>
              Sample Templates:
            </span>
            <button
              type="button"
              className="btn btn--secondary btn--sm"
              onClick={() => handleDownloadTemplate("csv")}
              disabled={downloading === "csv"}
            >
              {downloading === "csv" ? "Downloading..." : "Download CSV Template"}
            </button>
            <button
              type="button"
              className="btn btn--secondary btn--sm"
              onClick={() => handleDownloadTemplate("json")}
              disabled={downloading === "json"}
            >
              {downloading === "json" ? "Downloading..." : "Download JSON Template"}
            </button>
          </div>

          <label style={{ display: "inline-flex", alignItems: "center", gap: "0.4rem", fontSize: "0.8125rem" }}>
            <span>Format:</span>
            <select
              className="form-select"
              aria-label="Import format"
              value={format}
              onChange={(e) => {
                setFormat(e.target.value);
                setPreview(null);
              }}
            >
              {FORMAT_OPTIONS.map((opt) => (
                <option key={opt.value} value={opt.value}>
                  {opt.label}
                </option>
              ))}
            </select>
          </label>
        </div>

        {/* File Upload + Paste Content */}
        <div className="form-field" style={{ marginBlockEnd: 0 }}>
          <label htmlFor="import-file-input" className="form-label">
            Upload File (.csv, .json, .xml)
          </label>
          <FileDropzone
            id="import-file-input"
            accept=".csv,.json,.xml,text/csv,application/json,application/xml,text/xml"
            fileName={fileName}
            hint="Drag & drop or click to upload .csv, .json, or .xml"
            onChange={handleFileChange}
            onClear={() => {
              setFileName("");
              setContent("");
              setPreview(null);
            }}
          />
        </div>

        <div className="form-field" style={{ marginBlockEnd: 0 }}>
          <label htmlFor="import-raw-content" className="form-label">
            Or Paste Raw Content
          </label>
          <textarea
            id="import-raw-content"
            className="form-textarea mono"
            rows={5}
            placeholder="Paste CSV rows, JSON exam object/array, QTI XML, or Moodle XML here..."
            value={content}
            onChange={(e) => {
              setContent(e.target.value);
              setPreview(null);
              setShowForceOption(false);
            }}
          />
        </div>

        {/* Target Exam Mode */}
        <div
          style={{
            display: "grid",
            gap: "0.75rem",
            padding: "0.75rem",
            border: "1px solid var(--border)",
            borderRadius: "var(--radius-md, 8px)",
          }}
        >
          <div style={{ display: "flex", gap: "1rem", flexWrap: "wrap", alignItems: "center" }}>
            <span className="form-label" style={{ margin: 0 }}>Import Target:</span>
            {[
              { value: "create", label: "Create new exam" },
              { value: "append", label: "Append to existing exam" },
              { value: "replace", label: "Replace existing exam questions" },
            ].map((opt) => (
              <label
                key={opt.value}
                style={{ display: "inline-flex", alignItems: "center", gap: "0.35rem", fontSize: "0.875rem", cursor: "pointer" }}
              >
                <input
                  type="radio"
                  name="import-mode"
                  value={opt.value}
                  checked={mode === opt.value}
                  onChange={() => {
                    setMode(opt.value);
                    setShowForceOption(false);
                  }}
                />
                <span>{opt.label}</span>
              </label>
            ))}
          </div>

          {mode === "create" ? (
            <div className="exam-meta-grid">
              <div className="form-field" style={{ marginBlockEnd: 0 }}>
                <label htmlFor="import-exam-id" className="form-label">Exam ID</label>
                <input
                  id="import-exam-id"
                  className="form-input mono"
                  placeholder="e.g. imported_quiz_1"
                  value={examId}
                  onChange={(e) => setExamId(e.target.value)}
                />
              </div>
              <div className="form-field" style={{ marginBlockEnd: 0 }}>
                <label htmlFor="import-exam-title" className="form-label">Exam Title</label>
                <input
                  id="import-exam-title"
                  className="form-input"
                  placeholder="e.g. Midterm Question Bank"
                  value={title}
                  onChange={(e) => setTitle(e.target.value)}
                />
              </div>
              <div className="form-field" style={{ marginBlockEnd: 0 }}>
                <label htmlFor="import-exam-duration" className="form-label">Duration (min)</label>
                <input
                  id="import-exam-duration"
                  type="number"
                  min={1}
                  max={240}
                  className="form-input mono"
                  value={durationMinutes}
                  onChange={(e) => setDurationMinutes(e.target.value)}
                />
              </div>
            </div>
          ) : (
            <div className="form-field" style={{ marginBlockEnd: 0 }}>
              <label htmlFor="import-target-exam" className="form-label">Target Exam</label>
              <select
                id="import-target-exam"
                className="form-select"
                value={targetExamId}
                onChange={(e) => setTargetExamId(e.target.value)}
              >
                {exams.length === 0 ? (
                  <option value="">No existing exams</option>
                ) : (
                  exams.map((ex) => (
                    <option key={ex.exam_id} value={ex.exam_id}>
                      {ex.title} ({ex.exam_id}) — {ex.question_count} Qs
                    </option>
                  ))
                )}
              </select>
            </div>
          )}

          {mode === "replace" && showForceOption && (
            <label style={{ display: "inline-flex", alignItems: "center", gap: "0.4rem", fontSize: "0.8125rem", color: "var(--danger)" }}>
              <input
                type="checkbox"
                checked={forceOverride}
                onChange={(e) => setForceOverride(e.target.checked)}
              />
              <span>Force replace even though ongoing attempts exist</span>
            </label>
          )}
        </div>

        {/* Error banner */}
        {error && (
          <div className="alert alert--error" role="alert" style={{ display: "flex", gap: "0.5rem", alignItems: "flex-start" }}>
            <AlertTriangleIcon size={16} />
            <span>{error}</span>
          </div>
        )}

        {/* Step 1 — Preview Result */}
        {preview && (
          <div
            style={{
              display: "grid",
              gap: "0.75rem",
              padding: "0.875rem",
              borderRadius: "var(--radius-md, 8px)",
              border: `1px solid ${preview.error_count > 0 ? "var(--danger)" : "var(--success)"}`,
            }}
          >
            <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", flexWrap: "wrap", gap: "0.5rem" }}>
              <div style={{ display: "flex", alignItems: "center", gap: "0.5rem", fontWeight: 600 }}>
                {preview.error_count > 0 ? (
                  <AlertTriangleIcon size={16} />
                ) : (
                  <CheckCircleIcon size={16} />
                )}
                <span>
                  Detected: <span className="mono">{preview.format_detected}</span> —{" "}
                  {preview.valid_count} valid question{preview.valid_count === 1 ? "" : "s"}
                  {preview.error_count > 0 ? `, ${preview.error_count} error${preview.error_count === 1 ? "" : "s"}` : ""}
                </span>
              </div>

              <div style={{ display: "flex", gap: "0.35rem", flexWrap: "wrap" }}>
                {Object.entries(preview.type_breakdown || {}).map(([qType, count]) => (
                  <span key={qType} className="badge badge--neutral mono">
                    {TYPE_LABELS[qType] || qType}: {count}
                  </span>
                ))}
              </div>
            </div>

            {preview.errors?.length > 0 && (
              <div className="table-wrapper" style={{ maxHeight: 180, overflowY: "auto" }}>
                <table className="data-table">
                  <thead>
                    <tr>
                      <th scope="col">Row</th>
                      <th scope="col">Field</th>
                      <th scope="col">Error</th>
                    </tr>
                  </thead>
                  <tbody>
                    {preview.errors.map((errItem, idx) => (
                      <tr key={idx}>
                        <td className="mono">#{errItem.index}</td>
                        <td className="mono">{errItem.field}</td>
                        <td style={{ color: "var(--danger)" }}>{errItem.message}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}

            {preview.questions?.length > 0 && (
              <div style={{ maxHeight: 180, overflowY: "auto", display: "grid", gap: "0.35rem" }}>
                {preview.questions.slice(0, 20).map((q, idx) => (
                  <div
                    key={idx}
                    style={{
                      display: "flex",
                      justifyContent: "space-between",
                      alignItems: "center",
                      gap: "0.75rem",
                      padding: "0.4rem 0.6rem",
                      borderRadius: "6px",
                      border: "1px solid var(--border)",
                      fontSize: "0.8125rem",
                    }}
                  >
                    <span style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                      <strong className="mono">Q{idx + 1}.</strong> {q.question || q.prompt}
                    </span>
                    <span style={{ display: "inline-flex", gap: "0.35rem", flexShrink: 0 }}>
                      <span className="badge badge--neutral mono">
                        {TYPE_LABELS[q.question_type] || q.question_type}
                      </span>
                      <span className="badge badge--ongoing mono">{q.points} pt</span>
                    </span>
                  </div>
                ))}
                {preview.questions.length > 20 && (
                  <span className="form-hint">
                    Showing first 20 of {preview.questions.length} parsed questions.
                  </span>
                )}
              </div>
            )}
          </div>
        )}
      </div>

      <div className="modal-actions modal-sticky-footer" style={{ justifyContent: "space-between", flexWrap: "wrap", gap: "0.5rem" }}>
        <button
          type="button"
          className="btn btn--secondary"
          onClick={handleClose}
          disabled={validating || importing}
        >
          Cancel
        </button>

        <div style={{ display: "flex", gap: "0.5rem", flexWrap: "wrap" }}>
          <button
            type="button"
            className="btn btn--secondary"
            onClick={handleValidatePreview}
            disabled={validating || importing || !content.trim()}
          >
            {validating ? "Validating..." : "Validate & Preview"}
          </button>
          <button
            type="button"
            className="btn btn--primary"
            onClick={handleConfirmImport}
            disabled={!canCommit || importing || validating}
          >
            {importing ? "Importing..." : "Confirm Import"}
          </button>
        </div>
      </div>
    </dialog>
  );
}
