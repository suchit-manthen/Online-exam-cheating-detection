import { useCallback, useEffect, useRef, useState } from "react";
import { useParams } from "react-router-dom";
import {
  AlertTriangleIcon,
  CheckCircleIcon,
  ShieldCheckIcon,
} from "../components/Icons";
import StatusBadge from "../components/StatusBadge";
import { apiRequest } from "../config/api";

function formatTimestamp(iso) {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
}

function formatDateTime(iso) {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString(undefined, {
    month: "short",
    day: "numeric",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

function getEventBadgeClass(rawType) {
  const type = String(rawType || "");
  if (
    type === "PHONE_DETECTED" ||
    type === "MULTIPLE_FACES" ||
    type === "FACE_MISMATCH" ||
    type === "IDENTITY_MISMATCH_WARNING" ||
    type === "FULLSCREEN_TERMINATED" ||
    type === "DEVTOOLS_OPEN" ||
    type.includes("COPY") ||
    type.includes("PASTE")
  ) {
    return "badge--terminated";
  }
  if (
    type === "NO_FACE" ||
    type.startsWith("LOOKING_") ||
    type.startsWith("GAZE_") ||
    type === "TIME_LIMIT_EXCEEDED" ||
    type === "LOW_TELEMETRY_COVERAGE" ||
    type === "RIGHT_CLICK_ATTEMPT" ||
    type === "PAGE_EXIT" ||
    type.includes("FULLSCREEN") ||
    type === "TAB_SWITCH" ||
    type === "WINDOW_BLUR" ||
    type === "CAMERA_DISCONNECTED"
  ) {
    return "badge--flagged";
  }
  return "badge--neutral";
}

function getAlertTone(status) {
  if (status === "TERMINATED") return "alert--error";
  if (status === "FLAGGED") return "alert--warning";
  if (status === "ONGOING") return "alert--info";
  return "alert--success";
}

function formatEventDetailsSummary(details) {
  if (!details || typeof details !== "object") return null;
  const parts = [];
  if (typeof details.distance === "number") {
    parts.push(`d=${details.distance.toFixed(3)}`);
  }
  if (typeof details.confidence === "number") {
    parts.push(`conf=${(details.confidence * 100).toFixed(0)}%`);
  }
  if (typeof details.pitch_deg === "number") {
    parts.push(`pitch=${details.pitch_deg.toFixed(1)}°`);
  }
  if (typeof details.dwell_seconds === "number") {
    parts.push(`dwell=${details.dwell_seconds.toFixed(1)}s`);
  }
  if (
    typeof details.frames_analyzed === "number" &&
    typeof details.expected_min === "number"
  ) {
    parts.push(`${details.frames_analyzed}/${details.expected_min} frames`);
  }
  return parts.length > 0 ? parts.join(" • ") : null;
}

function isPointOutsideDialog(event, dialogEl) {
  if (!dialogEl) return false;
  const rect = dialogEl.getBoundingClientRect();
  if (rect.width === 0 && rect.height === 0) return false;
  return (
    event.clientX < rect.left ||
    event.clientX > rect.right ||
    event.clientY < rect.top ||
    event.clientY > rect.bottom
  );
}

export default function SharedReport() {
  const { token } = useParams();

  const [report, setReport] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [selectedEvidence, setSelectedEvidence] = useState(null);

  const lightboxRef = useRef(null);
  const backdropPressRef = useRef(false);

  useEffect(() => {
    document.title = report
      ? `Integrity Report #${report.attempt_id} | SecureExam`
      : "Shared Integrity Report | SecureExam";
  }, [report]);

  useEffect(() => {
    const dialog = lightboxRef.current;
    if (!dialog) return;
    if (selectedEvidence) {
      if (!dialog.open) dialog.showModal?.();
    } else if (dialog.open) {
      dialog.close?.();
    }
  }, [selectedEvidence]);

  const loadReport = useCallback(async () => {
    if (!token) {
      setError("Missing report token.");
      setLoading(false);
      return;
    }
    setLoading(true);
    setError("");
    try {
      const data = await apiRequest(`/public/report/${encodeURIComponent(token)}`, {
        auth: false,
      });
      setReport(data);
    } catch (err) {
      setReport(null);
      setError(
        err.message || "This integrity report link is invalid or has expired."
      );
    } finally {
      setLoading(false);
    }
  }, [token]);

  useEffect(() => {
    loadReport();
  }, [loadReport]);

  const events = Array.isArray(report?.events) ? report.events : [];
  let runningScore = 0;

  return (
    <div className="page-shell">
      <header className="app-header">
        <div className="brand-link">
          <span className="brand-mark">
            <ShieldCheckIcon size={18} />
          </span>
          <span>SecureExam</span>
          <span className="brand-tag">Shared Audit Report</span>
        </div>

        <div className="header-actions no-print">
          {report && (
            <button
              type="button"
              className="btn btn--primary btn--sm"
              onClick={() => window.print()}
            >
              Print / Save PDF
            </button>
          )}
        </div>
      </header>

      <main className="container container--narrow">
        {loading && (
          <div className="card" style={{ padding: "2.5rem", textAlign: "center" }}>
            <p style={{ margin: 0, color: "var(--text-muted)", fontWeight: 500 }}>
              Verifying report signature and loading audit log...
            </p>
          </div>
        )}

        {!loading && error && (
          <section className="card" style={{ padding: "2rem" }}>
            <div className="alert alert--error" role="alert" style={{ marginBottom: "0.75rem" }}>
              <AlertTriangleIcon size={18} />
              <span>{error}</span>
            </div>
            <p style={{ margin: 0, fontSize: "0.875rem", color: "var(--text-muted)" }}>
              Shared integrity reports are cryptographically signed and time-limited. Ask the
              exam administrator or partner integration to generate a fresh link if this one has
              expired.
            </p>
          </section>
        )}

        {!loading && !error && report && (
          <>
            <div className="page-title-row">
              <div>
                <div style={{ display: "flex", alignItems: "center", gap: "0.75rem", flexWrap: "wrap" }}>
                  <h1 className="page-title">
                    Integrity Report #{report.attempt_id}
                  </h1>
                  <StatusBadge status={report.status} />
                </div>
                <p className="page-subtitle">
                  Candidate:{" "}
                  <strong style={{ color: "var(--text-primary)" }}>
                    {report.candidate_label || "Candidate"}
                  </strong>
                  {" • "}Exam: <span className="mono">{report.exam_id}</span>
                  {report.partner_name ? ` • Partner: ${report.partner_name}` : ""}
                  {report.external_session_id ? (
                    <>
                      {" • "}External Session:{" "}
                      <span className="mono">{report.external_session_id}</span>
                    </>
                  ) : null}
                </p>
              </div>
              <div style={{ fontSize: "0.75rem", color: "var(--text-muted)" }}>
                Read-only verified audit snapshot
              </div>
            </div>

            {report.flag_reason && (
              <div
                className={`alert ${getAlertTone(report.status)}`}
                role="status"
                style={{ marginBottom: "1.25rem" }}
              >
                {report.status === "COMPLETED" ? (
                  <CheckCircleIcon size={18} />
                ) : (
                  <AlertTriangleIcon size={18} />
                )}
                <span>{report.flag_reason}</span>
              </div>
            )}

            {/* SUMMARY KPI GRID */}
            <section className="kpi-grid" aria-label="Integrity summary">
              <div className="card kpi-card">
                <p className="kpi-label">Integrity Risk Score</p>
                <p
                  className="kpi-value mono"
                  style={{
                    color:
                      Number(report.cheating_score || 0) >= 30
                        ? "var(--danger)"
                        : Number(report.cheating_score || 0) >= 18
                        ? "var(--warning)"
                        : "var(--success)",
                  }}
                >
                  {report.cheating_score ?? 0} pts
                </p>
                <span className="kpi-meta">
                  {report.event_count ?? events.length} recorded event
                  {(report.event_count ?? events.length) === 1 ? "" : "s"}
                </span>
              </div>

              <div className="card kpi-card">
                <p className="kpi-label">Identity &amp; Liveness</p>
                <p className="kpi-value" style={{ fontSize: "1.25rem" }}>
                  {report.face_registered ? "Face Enrolled" : "Not Enrolled"}
                </p>
                <span className="kpi-meta">
                  {report.liveness_verified ? "Liveness check passed" : "Standard presence"}
                </span>
              </div>

              <div className="card kpi-card">
                <p className="kpi-label">Telemetry Coverage</p>
                <p className="kpi-value mono">{report.frames_analyzed ?? 0}</p>
                <span className="kpi-meta">
                  Webcam frames analyzed
                  {report.max_frame_gap_seconds
                    ? ` • Max gap ${report.max_frame_gap_seconds}s`
                    : ""}
                </span>
              </div>

              <div className="card kpi-card">
                <p className="kpi-label">Session Window</p>
                <p className="kpi-value" style={{ fontSize: "0.95rem", lineHeight: 1.35 }}>
                  {formatDateTime(report.started_at)}
                </p>
                <span className="kpi-meta">
                  Ended: {report.ended_at ? formatDateTime(report.ended_at) : "In progress"}
                </span>
              </div>

              {report.submission && (
                <div className="card kpi-card">
                  <p className="kpi-label">Assessment Score</p>
                  <p className="kpi-value mono">
                    {report.submission.percentage !== undefined
                      ? `${report.submission.percentage}%`
                      : `${report.submission.score}/${report.submission.total_questions}`}
                  </p>
                  <span className="kpi-meta">
                    {report.submission.earned_points ?? report.submission.score} /{" "}
                    {report.submission.max_points ?? report.submission.total_questions} pts
                  </span>
                </div>
              )}
            </section>

            {report.review?.reviewed && (
              <section className="card" style={{ padding: "1rem 1.25rem", marginBottom: "1.25rem" }}>
                <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: "0.5rem", flexWrap: "wrap" }}>
                  <strong style={{ fontSize: "0.875rem" }}>Proctor Review Recorded</strong>
                  <span style={{ fontSize: "0.75rem", color: "var(--text-muted)" }}>
                    {formatDateTime(report.review.reviewed_at)}
                  </span>
                </div>
                {report.review.review_note && (
                  <p style={{ margin: "0.35rem 0 0", fontSize: "0.875rem", color: "var(--text-secondary)" }}>
                    {report.review.review_note}
                  </p>
                )}
              </section>
            )}

            {/* CHRONOLOGICAL EVENT TIMELINE */}
            <section aria-labelledby="shared-timeline-heading">
              <h2
                id="shared-timeline-heading"
                style={{ fontSize: "1.0625rem", margin: "0 0 0.875rem" }}
              >
                Chronological Integrity Log
              </h2>

              <div
                className="table-wrapper"
                tabIndex={0}
                role="region"
                aria-labelledby="shared-timeline-caption"
              >
                <table className="data-table data-table--responsive">
                  <caption id="shared-timeline-caption">
                    Recorded proctoring events for session #{report.attempt_id}
                  </caption>
                  <thead>
                    <tr>
                      <th scope="col">Timestamp</th>
                      <th scope="col">Event Type</th>
                      <th scope="col">Evidence</th>
                      <th scope="col">Weight</th>
                      <th scope="col" className="cell-right">
                        Cumulative Risk
                      </th>
                    </tr>
                  </thead>
                  <tbody>
                    {events.length > 0 ? (
                      events.map((e, i) => {
                        runningScore += Number(e.weight || 0);
                        const scoreColor =
                          runningScore >= 30
                            ? "var(--danger)"
                            : runningScore >= 18
                            ? "var(--warning)"
                            : "var(--success)";
                        const detailsSummary = formatEventDetailsSummary(e.details);

                        return (
                          <tr key={`${e.time || "evt"}-${i}`}>
                            <th scope="row" className="mono">
                              {formatTimestamp(e.time)}
                            </th>
                            <td data-label="Event Type">
                              <div
                                style={{
                                  display: "flex",
                                  alignItems: "center",
                                  gap: "0.5rem",
                                  flexWrap: "wrap",
                                }}
                              >
                                <span className={`badge ${getEventBadgeClass(e.event_type)}`}>
                                  {String(e.event_type || "").replace(/_/g, " ")}
                                </span>
                                {detailsSummary && (
                                  <span
                                    className="mono"
                                    style={{ fontSize: "0.72rem", color: "var(--text-muted)" }}
                                  >
                                    {detailsSummary}
                                  </span>
                                )}
                              </div>
                            </td>
                            <td data-label="Evidence">
                              {e.evidence_url ? (
                                <>
                                  <button
                                    type="button"
                                    className="evidence-thumb-btn no-print"
                                    onClick={() => setSelectedEvidence(e)}
                                  >
                                    <img
                                      src={e.evidence_url}
                                      alt=""
                                      aria-hidden="true"
                                      className="evidence-thumb-preview"
                                      loading="lazy"
                                    />
                                    <span>View Snapshot</span>
                                  </button>
                                  <figure className="evidence-print-figure print-only">
                                    <img
                                      src={e.evidence_url}
                                      alt={`Evidence snapshot for ${e.event_type} at ${formatTimestamp(e.time)}`}
                                      className="evidence-print-img"
                                    />
                                  </figure>
                                </>
                              ) : (
                                <span style={{ color: "var(--text-muted)", fontSize: "0.8rem" }}>
                                  —
                                </span>
                              )}
                            </td>
                            <td data-label="Weight">
                              <span className="badge badge--neutral mono">+{e.weight ?? 0}</span>
                            </td>
                            <td data-label="Cumulative Risk" className="cell-right">
                              <strong className="mono" style={{ color: scoreColor }}>
                                {runningScore} pts
                              </strong>
                            </td>
                          </tr>
                        );
                      })
                    ) : (
                      <tr>
                        <td
                          colSpan={5}
                          className="cell-empty"
                          style={{
                            textAlign: "center",
                            padding: "2.5rem",
                            color: "var(--success)",
                            fontWeight: 600,
                          }}
                        >
                          Clean Session — No integrity events recorded.
                        </td>
                      </tr>
                    )}
                  </tbody>
                </table>
              </div>
            </section>

            {/* Evidence Snapshot Lightbox */}
            <dialog
              ref={lightboxRef}
              className="modal-dialog evidence-lightbox-dialog"
              aria-labelledby="shared-evidence-lightbox-title"
              onClose={() => setSelectedEvidence(null)}
              onCancel={(e) => {
                e.preventDefault();
                setSelectedEvidence(null);
              }}
              onPointerDown={(e) => {
                if (lightboxRef.current) {
                  backdropPressRef.current = isPointOutsideDialog(e, lightboxRef.current);
                }
              }}
              onPointerUp={(e) => {
                if (
                  backdropPressRef.current &&
                  lightboxRef.current &&
                  isPointOutsideDialog(e, lightboxRef.current)
                ) {
                  setSelectedEvidence(null);
                }
                backdropPressRef.current = false;
              }}
            >
              {selectedEvidence && (
                <>
                  <div className="modal-body">
                    <div
                      style={{
                        display: "flex",
                        alignItems: "center",
                        justifyContent: "space-between",
                        gap: "0.75rem",
                        flexWrap: "wrap",
                        marginBottom: "0.375rem",
                      }}
                    >
                      <h2
                        id="shared-evidence-lightbox-title"
                        className="modal-title"
                        style={{ margin: 0 }}
                      >
                        {String(selectedEvidence.event_type || "").replace(/_/g, " ")}
                      </h2>
                      <span className="badge badge--neutral mono">
                        +{selectedEvidence.weight ?? 0} pts
                      </span>
                    </div>
                    <p className="modal-desc" style={{ marginBottom: "1rem" }}>
                      Captured at {formatTimestamp(selectedEvidence.time)}
                      {selectedEvidence.details?.confidence !== undefined
                        ? ` • confidence ${(Number(selectedEvidence.details.confidence) * 100).toFixed(1)}%`
                        : ""}
                    </p>
                    <div className="evidence-lightbox-frame">
                      <img
                        src={selectedEvidence.evidence_url}
                        alt={`Evidence snapshot for ${selectedEvidence.event_type}`}
                        className="evidence-lightbox-img"
                      />
                    </div>
                  </div>
                  <div className="modal-actions">
                    <button
                      type="button"
                      className="btn btn--primary"
                      onClick={() => setSelectedEvidence(null)}
                      autoFocus
                    >
                      Close
                    </button>
                  </div>
                </>
              )}
            </dialog>
          </>
        )}
      </main>
    </div>
  );
}
