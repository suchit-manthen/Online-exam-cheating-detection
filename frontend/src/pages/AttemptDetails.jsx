import { useCallback, useEffect, useRef, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import AppHeader from "../components/AppHeader";
import {
  AlertTriangleIcon,
  ArrowLeftIcon,
  CheckCircleIcon,
  RefreshIcon,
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
    hour: "2-digit",
    minute: "2-digit",
  });
}

function getEventBadgeClass(type) {
  if (
    type === "PHONE_DETECTED" ||
    type === "MULTIPLE_FACES" ||
    type === "FACE_MISMATCH" ||
    type === "IDENTITY_MISMATCH_WARNING" ||
    type === "FULLSCREEN_TERMINATED" ||
    type.includes("COPY") ||
    type.includes("PASTE")
  ) {
    return "badge--terminated";
  }
  if (type === "NO_FACE" || type.includes("FULLSCREEN") || type === "TAB_SWITCH" || type === "WINDOW_BLUR") {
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

export default function AttemptDetails() {
  const { id } = useParams();
  const navigate = useNavigate();

  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState("");
  const [selectedEvidence, setSelectedEvidence] = useState(null);
  const lightboxRef = useRef(null);

  useEffect(() => {
    const dialog = lightboxRef.current;
    if (!dialog) return;
    if (selectedEvidence) {
      if (!dialog.open) dialog.showModal();
    } else if (dialog.open) {
      dialog.close();
    }
  }, [selectedEvidence]);

  useEffect(() => {
    document.title = `Session #${id} Audit | SecureExam`;
  }, [id]);

  const fetchDetails = useCallback(
    async ({ silent = false } = {}) => {
      if (!silent) setRefreshing(true);
      try {
        setError("");
        const json = await apiRequest(`/admin/attempt/${encodeURIComponent(id)}/details`, {
          onUnauthorized: () => navigate("/", { replace: true }),
        });
        setData(json);
      } catch (err) {
        if (err.status === 403) {
          navigate("/", { replace: true });
          return;
        }
        setData(null);
        setError(err.message || "Unable to load attempt details.");
      } finally {
        setLoading(false);
        setRefreshing(false);
      }
    },
    [id, navigate]
  );

  useEffect(() => {
    fetchDetails({ silent: true });
  }, [fetchDetails]);

  if (loading) {
    return (
      <div className="page-shell">
        <AppHeader sectionLabel="Admin Console" brandTo="/admin" />
        <main className="container container--narrow" style={{ textAlign: "center", paddingBlock: "4rem" }}>
          <span className="spinner" style={{ width: 26, height: 26, color: "var(--primary)", display: "inline-block" }} aria-hidden="true" />
          <p style={{ color: "var(--text-muted)", marginTop: "0.75rem" }}>Loading session audit...</p>
        </main>
      </div>
    );
  }

  if (!data || !data.attempt) {
    return (
      <div className="page-shell">
        <AppHeader sectionLabel="Admin Console" brandTo="/admin" />
        <main className="container container--narrow">
          <div className="card status-panel" style={{ marginInline: "auto", marginTop: "2rem" }}>
            <div className="status-icon-circle status-icon-circle--danger">
              <AlertTriangleIcon size={26} />
            </div>
            <h1 style={{ fontSize: "1.25rem", margin: "0 0 0.5rem" }}>Attempt Not Found</h1>
            <p style={{ color: "var(--text-secondary)", fontSize: "0.9rem", margin: "0 0 1.25rem" }}>
              {error || `Exam session #${id} could not be found.`}
            </p>
            <Link to="/admin" className="btn btn--primary">
              <ArrowLeftIcon size={16} />
              <span>Back to Dashboard</span>
            </Link>
          </div>
        </main>
      </div>
    );
  }

  const { attempt, events } = data;
  const eventCounts = attempt.event_counts ? Object.entries(attempt.event_counts) : [];
  let runningScore = 0;

  return (
    <div className="page-shell">
      <a href="#attempt-main" className="skip-link visually-hidden">
        Skip to session details
      </a>
      <AppHeader sectionLabel="Admin Console" brandTo="/admin" />

      <main id="attempt-main" className="container container--narrow" tabIndex={-1}>
        <div className="no-print" style={{ marginBottom: "1rem" }}>
          <Link to="/admin" className="btn btn--ghost btn--sm" style={{ paddingInlineStart: 0 }}>
            <ArrowLeftIcon size={15} />
            <span>Back to Proctoring Overview</span>
          </Link>
        </div>

        <div className="page-title-row">
          <div>
            <h1 className="page-title">Session #{attempt.attempt_id} Audit</h1>
            <p className="page-subtitle">
              Candidate <strong>{attempt.user_id}</strong> • Exam <span className="mono">{attempt.exam_id}</span>
            </p>
          </div>

          <div className="header-actions">
            <StatusBadge status={attempt.status} />
            <button
              type="button"
              className="btn btn--secondary btn--sm no-print"
              onClick={() => window.print()}
            >
              Export PDF / Print
            </button>
            <button
              type="button"
              className="btn btn--secondary btn--sm no-print"
              onClick={() => fetchDetails()}
              disabled={refreshing}
            >
              <RefreshIcon size={15} />
              <span>{refreshing ? "Refreshing..." : "Refresh"}</span>
            </button>
          </div>
        </div>

        {/* SUMMARY BANNER */}
        <div className={`alert ${getAlertTone(attempt.status)}`} style={{ marginBottom: "1.5rem", flexDirection: "column" }}>
          <div style={{ display: "flex", alignItems: "center", gap: "0.5rem", fontWeight: 600 }}>
            {attempt.status === "COMPLETED" ? <CheckCircleIcon size={18} /> : <AlertTriangleIcon size={18} />}
            <span>{attempt.flag_reason || "No summary available."}</span>
          </div>

          {eventCounts.length > 0 && (
            <div style={{ display: "flex", flexWrap: "wrap", gap: "0.5rem", marginTop: "0.5rem" }}>
              {eventCounts.map(([evt, count]) => (
                <span key={evt} className="badge badge--neutral mono" style={{ background: "rgba(255,255,255,0.85)" }}>
                  {evt.replace(/_/g, " ")} ×{count}
                </span>
              ))}
            </div>
          )}
        </div>

        {/* METADATA CARDS */}
        <section className="kpi-grid" aria-label="Session summary metrics">
          <div className="card kpi-card">
            <p className="kpi-label">Academic Score</p>
            <p className="kpi-value mono">
              {attempt.submission ? `${attempt.submission.score}/${attempt.submission.total_questions}` : "—"}
            </p>
            <span className="kpi-meta">
              {attempt.submission ? `${attempt.submission.percentage}% correct` : "Not submitted"}
            </span>
          </div>

          <div className="card kpi-card">
            <p className="kpi-label">Integrity Risk</p>
            <p
              className="kpi-value mono"
              style={{
                color:
                  attempt.cheating_score >= 15
                    ? "var(--danger)"
                    : attempt.cheating_score >= 8
                    ? "var(--warning)"
                    : "var(--success)",
              }}
            >
              {attempt.cheating_score} pts
            </p>
            <span className="kpi-meta">{attempt.event_count} total event{attempt.event_count === 1 ? "" : "s"}</span>
          </div>

          <div className="card kpi-card">
            <p className="kpi-label">Identity Check</p>
            <p className="kpi-value" style={{ fontSize: "1.25rem" }}>
              {attempt.face_registered ? "Verified" : "Not Registered"}
            </p>
            <span className="kpi-meta">Reference face embedding</span>
          </div>

          <div className="card kpi-card">
            <p className="kpi-label">Session Window</p>
            <p className="kpi-value" style={{ fontSize: "1rem", lineHeight: 1.4 }}>
              {formatDateTime(attempt.started_at)}
            </p>
            <span className="kpi-meta">
              {attempt.ended_at ? `Ended ${formatDateTime(attempt.ended_at)}` : "Session still open"}
            </span>
          </div>
        </section>

        {/* CHRONOLOGICAL EVENT TIMELINE */}
        <section aria-labelledby="timeline-heading">
          <h2 id="timeline-heading" style={{ fontSize: "1.0625rem", margin: "0 0 0.875rem" }}>
            Chronological Integrity Log
          </h2>

          <div className="table-wrapper" tabIndex={0} role="region" aria-labelledby="timeline-table-caption">
            <table className="data-table data-table--responsive">
              <caption id="timeline-table-caption">
                Recorded proctoring events for session #{attempt.attempt_id}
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
                    runningScore += e.weight;
                    const scoreColor =
                      runningScore >= 15
                        ? "var(--danger)"
                        : runningScore >= 8
                        ? "var(--warning)"
                        : "var(--success)";
                    const detailDistance =
                      e.details && typeof e.details.distance === "number"
                        ? `d=${e.details.distance.toFixed(3)}`
                        : null;
                    return (
                      <tr key={`${e.time}-${i}`}>
                        <th scope="row" className="mono">
                          {formatTimestamp(e.time)}
                        </th>
                        <td data-label="Event Type">
                          <div style={{ display: "flex", alignItems: "center", gap: "0.5rem", flexWrap: "wrap" }}>
                            <span className={`badge ${getEventBadgeClass(e.event_type)}`}>
                              {e.event_type.replace(/_/g, " ")}
                            </span>
                            {detailDistance && (
                              <span className="mono" style={{ fontSize: "0.72rem", color: "var(--text-muted)" }}>
                                {detailDistance}
                              </span>
                            )}
                          </div>
                        </td>
                        <td data-label="Evidence">
                          {e.evidence_url ? (
                            <button
                              type="button"
                              className="btn btn--secondary btn--sm no-print"
                              onClick={() => setSelectedEvidence(e)}
                            >
                              View Snapshot
                            </button>
                          ) : (
                            <span style={{ color: "var(--text-muted)", fontSize: "0.8rem" }}>—</span>
                          )}
                        </td>
                        <td data-label="Weight">
                          <span className="badge badge--neutral mono">+{e.weight}</span>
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
                    <td colSpan={5} className="cell-empty" style={{ textAlign: "center", padding: "2.5rem", color: "var(--success)", fontWeight: 600 }}>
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
          className="modal-dialog"
          aria-labelledby="evidence-lightbox-title"
          onClose={() => setSelectedEvidence(null)}
          onCancel={() => setSelectedEvidence(null)}
        >
          {selectedEvidence && (
            <>
              <div className="modal-body">
                <h2 id="evidence-lightbox-title" className="modal-title">
                  {selectedEvidence.event_type.replace(/_/g, " ")}
                </h2>
                <p className="modal-desc" style={{ marginBottom: "1rem" }}>
                  Captured at {formatTimestamp(selectedEvidence.time)}
                  {selectedEvidence.details?.distance !== undefined
                    ? ` • distance ${Number(selectedEvidence.details.distance).toFixed(4)} (${selectedEvidence.details.band || ""})`
                    : ""}
                </p>
                <img
                  src={selectedEvidence.evidence_url}
                  alt={`Evidence snapshot for ${selectedEvidence.event_type}`}
                  style={{ width: "100%", borderRadius: "var(--radius-sm)", display: "block" }}
                />
              </div>
              <div className="modal-actions">
                <button type="button" className="btn btn--primary" onClick={() => setSelectedEvidence(null)}>
                  Close
                </button>
              </div>
            </>
          )}
        </dialog>
      </main>
    </div>
  );
}