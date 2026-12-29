import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import AppHeader from "../components/AppHeader";
import {
  AlertTriangleIcon,
  ArrowLeftIcon,
  CheckCircleIcon,
  ChevronLeftIcon,
  ChevronRightIcon,
  ClipboardCheckIcon,
  RefreshIcon,
  ShieldCheckIcon,
} from "../components/Icons";
import InlineCodeText from "../components/InlineCodeText";
import StatusBadge from "../components/StatusBadge";
import { apiRequest } from "../config/api";

const QUESTION_TYPE_LABELS = {
  mcq_single: "Single Choice",
  mcq_multi: "Multi-Select",
  short_answer: "Short Answer",
  essay: "Essay",
  coding: "Coding",
  exercise_upload: "File Exercise",
};

function getRiskColor(score) {
  const n = Number(score || 0);
  if (n >= 30) return "var(--danger)";
  if (n >= 10) return "var(--warning)";
  return "var(--text-secondary)";
}

const REVIEW_DECISIONS = [
  {
    value: "COMPLETED",
    title: "Clear False Positive",
    subtitle: "Mark session as Completed and clear integrity hold.",
    modifier: "review-option-card--completed",
  },
  {
    value: "FLAGGED",
    title: "Keep Flagged",
    subtitle: "Retain Flagged status for secondary audit or follow-up.",
    modifier: "review-option-card--flagged",
  },
  {
    value: "TERMINATED",
    title: "Confirm Violation",
    subtitle: "Confirm academic integrity breach and mark Terminated.",
    modifier: "review-option-card--terminated",
  },
];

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
    type === "WINDOW_BLUR"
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
  if (typeof details.soft_window_count === "number") {
    const mins = Math.max(1, Math.round((details.window_seconds || 300) / 60));
    parts.push(`${details.soft_window_count} in ${mins}m`);
  }
  if (
    typeof details.frames_analyzed === "number" &&
    typeof details.expected_min === "number"
  ) {
    parts.push(`${details.frames_analyzed}/${details.expected_min} frames`);
  }
  return parts.length > 0 ? parts.join(" • ") : null;
}

export default function AttemptDetails() {
  const { id } = useParams();
  const navigate = useNavigate();

  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState("");

  // Proctor Review & Override state
  const [reviewStatus, setReviewStatus] = useState("FLAGGED");
  const [reviewNote, setReviewNote] = useState("");
  const reviewInitializedForIdRef = useRef(null);
  const fetchSeqRef = useRef(0);
  const [submittingReview, setSubmittingReview] = useState(false);
  const [reviewNotice, setReviewNotice] = useState("");
  const [reviewError, setReviewError] = useState("");

  // Manual Assessment Grading state
  const [gradeDrafts, setGradeDrafts] = useState({});
  const gradeInitializedForIdRef = useRef(null);
  const [savingGrades, setSavingGrades] = useState(false);
  const [gradeNotice, setGradeNotice] = useState("");
  const [gradeError, setGradeError] = useState("");

  // Evidence Lightbox state
  const [selectedEvidenceIndex, setSelectedEvidenceIndex] = useState(-1);
  const lightboxRef = useRef(null);
  const backdropPressRef = useRef(false);

  // Audit sub-tab ("timeline" | "grading")
  const [auditTab, setAuditTab] = useState(null);

  // Tamper-Evident Integrity Certificate state
  const [certificateData, setCertificateData] = useState(null);
  const [certLoading, setCertLoading] = useState(false);
  const [certError, setCertError] = useState("");
  const [certVerified, setCertVerified] = useState(null);

  const rawEvents = useMemo(
    () => (Array.isArray(data?.events) ? data.events : []),
    [data]
  );
  const snapshotEvents = useMemo(
    () => rawEvents.filter((e) => Boolean(e?.evidence_url)),
    [rawEvents]
  );
  const selectedEvidence =
    selectedEvidenceIndex >= 0 ? snapshotEvents[selectedEvidenceIndex] || null : null;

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
    if (!selectedEvidence) return undefined;
    const onKeyDown = (e) => {
      if (e.key === "ArrowLeft" && selectedEvidenceIndex > 0) {
        e.preventDefault();
        setSelectedEvidenceIndex((i) => Math.max(0, i - 1));
      } else if (e.key === "ArrowRight" && selectedEvidenceIndex < snapshotEvents.length - 1) {
        e.preventDefault();
        setSelectedEvidenceIndex((i) => Math.min(snapshotEvents.length - 1, i + 1));
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [selectedEvidence, selectedEvidenceIndex, snapshotEvents.length]);

  useEffect(() => {
    document.title = `Session #${id} Audit | SecureExam`;
  }, [id]);

  useEffect(() => {
    setLoading(true);
    setReviewNotice("");
    setReviewError("");
    setGradeNotice("");
    setGradeError("");
    setSelectedEvidenceIndex(-1);
    setAuditTab(null);
    setCertificateData(null);
    setCertError("");
    setCertVerified(null);
    reviewInitializedForIdRef.current = null;
    gradeInitializedForIdRef.current = null;
  }, [id]);

  const syncGradeDraftsFromAttempt = useCallback(
    (attemptObj, forceSync = false) => {
      const qGrades = attemptObj?.submission?.question_grades;
      if (!qGrades || typeof qGrades !== "object") return;
      if (!forceSync && gradeInitializedForIdRef.current === String(id)) return;
      const nextDrafts = {};
      for (const [k, v] of Object.entries(qGrades)) {
        if (!v || typeof v !== "object") continue;
        nextDrafts[k] = {
          earned_points: v.earned_points ?? 0,
          feedback: v.feedback || "",
        };
      }
      setGradeDrafts(nextDrafts);
      gradeInitializedForIdRef.current = String(id);
    },
    [id]
  );

  const syncReviewFormFromAttempt = useCallback(
    (attemptObj, forceSync = false) => {
      if (!attemptObj) return;
      if (!forceSync && reviewInitializedForIdRef.current === String(id)) return;
      const validDecision = ["COMPLETED", "FLAGGED", "TERMINATED"].includes(attemptObj.status)
        ? attemptObj.status
        : "FLAGGED";
      setReviewStatus(validDecision);
      setReviewNote(attemptObj.review_note || "");
      reviewInitializedForIdRef.current = String(id);
    },
    [id]
  );

  const fetchDetails = useCallback(
    async ({ silent = false, syncReview = false } = {}) => {
      const reqSeq = fetchSeqRef.current + 1;
      fetchSeqRef.current = reqSeq;
      if (!silent) setRefreshing(true);
      try {
        setError("");
        const json = await apiRequest(`/admin/attempt/${encodeURIComponent(id)}/details`, {
          onUnauthorized: () => navigate("/", { replace: true }),
        });
        if (reqSeq !== fetchSeqRef.current) return;
        setData(json);
        if (json?.attempt) {
          syncReviewFormFromAttempt(json.attempt, syncReview);
          syncGradeDraftsFromAttempt(json.attempt, syncReview);
        }
      } catch (err) {
        if (reqSeq !== fetchSeqRef.current) return;
        if (err.status === 403) {
          navigate("/", { replace: true });
          return;
        }
        setData(null);
        setError(err.message || "Unable to load attempt details.");
      } finally {
        if (reqSeq === fetchSeqRef.current) {
          setLoading(false);
          setRefreshing(false);
        }
      }
    },
    [id, navigate, syncReviewFormFromAttempt, syncGradeDraftsFromAttempt]
  );

  useEffect(() => {
    fetchDetails({ silent: true });
  }, [fetchDetails]);

  const handleSubmitReview = async (e) => {
    e.preventDefault();
    setSubmittingReview(true);
    setReviewError("");
    setReviewNotice("");

    try {
      const res = await apiRequest(`/admin/attempts/${encodeURIComponent(id)}/review`, {
        method: "POST",
        body: {
          status: reviewStatus,
          review_note: reviewNote.trim(),
        },
        onUnauthorized: () => navigate("/", { replace: true }),
      });

      if (res?.attempt && Array.isArray(res?.events)) {
        setData(res);
        syncReviewFormFromAttempt(res.attempt, true);
      } else {
        if (res?.attempt) {
          setData((prev) =>
            prev ? { ...prev, attempt: { ...prev.attempt, ...res.attempt } } : prev
          );
        }
        await fetchDetails({ silent: true, syncReview: true });
      }

      const decisionMeta = REVIEW_DECISIONS.find((d) => d.value === reviewStatus);
      setReviewNotice(
        `Proctor review saved: ${decisionMeta ? decisionMeta.title : reviewStatus}.`
      );
    } catch (err) {
      if (err.status === 403) {
        navigate("/", { replace: true });
        return;
      }
      setReviewError(err.message || "Failed to save proctor review decision.");
    } finally {
      setSubmittingReview(false);
    }
  };

  const handleSaveManualGrades = async (e) => {
    e.preventDefault();
    const qGrades = data?.attempt?.submission?.question_grades || {};
    const payloadGrades = {};
    for (const [qKey, gMeta] of Object.entries(qGrades)) {
      const qType = gMeta?.question_type || "mcq_single";
      const needsManualControls =
        gMeta?.status === "pending_manual" ||
        gMeta?.status === "manually_graded" ||
        ["short_answer", "exercise_upload", "coding"].includes(qType);
      if (!needsManualControls) continue;
      const draft = gradeDrafts[qKey] || {};
      payloadGrades[qKey] = {
        earned_points: Number(draft.earned_points ?? gMeta.earned_points ?? 0),
        feedback: String(draft.feedback ?? gMeta.feedback ?? "").trim(),
      };
    }

    if (Object.keys(payloadGrades).length === 0) return;

    setSavingGrades(true);
    setGradeError("");
    setGradeNotice("");
    try {
      const res = await apiRequest(`/admin/attempts/${encodeURIComponent(id)}/grade`, {
        method: "POST",
        body: { grades: payloadGrades },
        onUnauthorized: () => navigate("/", { replace: true }),
      });
      if (res?.attempt) {
        setData(res);
        syncGradeDraftsFromAttempt(res.attempt, true);
      }
      setGradeNotice("Manual grades saved and totals recalculated.");
    } catch (err) {
      if (err.status === 403) {
        navigate("/", { replace: true });
        return;
      }
      setGradeError(err.message || "Failed to save manual grades.");
    } finally {
      setSavingGrades(false);
    }
  };

  const handleFetchIntegrityCertificate = async () => {
    setCertLoading(true);
    setCertError("");
    setCertVerified(null);
    try {
      const signed = await apiRequest(`/admin/attempt/${encodeURIComponent(id)}/certificate`, {
        onUnauthorized: () => navigate("/", { replace: true }),
      });
      setCertificateData(signed);
      try {
        const verifyRes = await apiRequest("/public/verify-certificate", {
          method: "POST",
          body: { certificate: signed.certificate, signature: signed.signature },
        });
        setCertVerified(Boolean(verifyRes?.valid));
      } catch (verifyErr) {
        if (verifyErr?.status === 401 || verifyErr?.status === 403 || verifyErr?.status === 0) {
          setCertVerified("unavailable");
        } else {
          setCertVerified(false);
        }
      }
    } catch (err) {
      setCertError(err.message || "Failed to verify signed integrity certificate.");
    } finally {
      setCertLoading(false);
    }
  };

  const handleDownloadCertificate = () => {
    if (!certificateData) return;
    const blob = new Blob([JSON.stringify(certificateData, null, 2)], {
      type: "application/json",
    });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `integrity-certificate-session-${id}.json`;
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  };

  const isPointOutsideDialog = (e, dialog) => {
    const r = dialog.getBoundingClientRect();
    return (
      e.clientX < r.left ||
      e.clientX > r.right ||
      e.clientY < r.top ||
      e.clientY > r.bottom
    );
  };

  if (loading) {
    return (
      <div className="page-shell">
        <AppHeader sectionLabel="Admin Console" brandTo="/admin" />
        <main
          className="container container--narrow"
          style={{ textAlign: "center", paddingBlock: "4rem" }}
        >
          <span
            className="spinner"
            style={{ width: 26, height: 26, color: "var(--primary)", display: "inline-block" }}
            aria-hidden="true"
          />
          <p style={{ color: "var(--text-muted)", marginTop: "0.75rem" }}>
            Loading session audit...
          </p>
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
            <p
              style={{
                color: "var(--text-secondary)",
                fontSize: "0.9rem",
                margin: "0 0 1.25rem",
              }}
            >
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

  const { attempt, events = [], questions = [] } = data;
  const submission = attempt.submission;
  const questionGrades = submission?.question_grades || {};
  const studentAnswers = submission?.answers || {};
  const gradeEntries = Object.entries(questionGrades);
  const hasManualItems = gradeEntries.some(
    ([, g]) =>
      g?.status === "pending_manual" ||
      g?.status === "manually_graded" ||
      ["short_answer", "exercise_upload", "coding"].includes(g?.question_type)
  );
  const eventCounts = attempt.event_counts ? Object.entries(attempt.event_counts) : [];
  const framesAnalyzed = Number(attempt.frames_analyzed ?? 0);
  const livenessVerified = Boolean(attempt.liveness_verified);
  const hasPriorReview = Boolean(
    attempt.reviewed_by || attempt.reviewed_at || attempt.review_note
  );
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
              Candidate <strong>{attempt.user_id}</strong> • Exam{" "}
              <span className="mono">{attempt.exam_id}</span>
            </p>
          </div>

          <div className="header-actions">
            <StatusBadge status={attempt.status} />
            {hasPriorReview && <span className="badge badge--reviewed">Reviewed</span>}
            <button
              type="button"
              className="btn btn--secondary btn--sm no-print"
              onClick={handleFetchIntegrityCertificate}
              disabled={certLoading}
            >
              <ShieldCheckIcon size={15} />
              <span>{certLoading ? "Verifying..." : "Verify Integrity Seal"}</span>
            </button>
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
        <div
          className={`alert ${getAlertTone(attempt.status)}`}
          style={{ marginBottom: "1.5rem", flexDirection: "column" }}
        >
          <div style={{ display: "flex", alignItems: "center", gap: "0.5rem", fontWeight: 600 }}>
            {attempt.status === "COMPLETED" ? (
              <CheckCircleIcon size={18} />
            ) : (
              <AlertTriangleIcon size={18} />
            )}
            <span>{attempt.flag_reason || "No summary available."}</span>
          </div>

          {eventCounts.length > 0 && (
            <div
              style={{ display: "flex", flexWrap: "wrap", gap: "0.5rem", marginTop: "0.5rem" }}
            >
              {eventCounts.map(([evt, count]) => (
                <span
                  key={evt}
                  className="badge badge--neutral mono"
                  style={{ background: "rgba(255,255,255,0.85)" }}
                >
                  {evt.replace(/_/g, " ")} ×{count}
                </span>
              ))}
            </div>
          )}
        </div>

        {/* TAMPER-EVIDENT INTEGRITY CERTIFICATE SEAL */}
        {certError && (
          <div className="alert alert--error no-print" role="alert" style={{ marginBottom: "1rem" }}>
            <AlertTriangleIcon size={16} />
            <span>{certError}</span>
          </div>
        )}
        {certificateData && (
          <section
            className="card"
            aria-label="Tamper-evident integrity seal"
            style={{
              padding: "1rem 1.25rem",
              marginBottom: "1.5rem",
              display: "flex",
              alignItems: "center",
              justifyContent: "space-between",
              gap: "1rem",
              flexWrap: "wrap",
            }}
          >
            <div style={{ display: "flex", alignItems: "center", gap: "0.65rem", flexWrap: "wrap" }}>
              <span style={{ color: certVerified === false ? "var(--danger)" : "var(--success)", display: "inline-flex" }}>
                <ShieldCheckIcon size={20} />
              </span>
              <div>
                <div style={{ display: "flex", alignItems: "center", gap: "0.5rem", flexWrap: "wrap" }}>
                  <strong style={{ fontSize: "0.9rem" }}>Tamper-Evident Integrity Certificate</strong>
                  <span
                    className={`badge ${
                      certVerified === false
                        ? "badge--terminated"
                        : certVerified === "unavailable"
                        ? "badge--neutral"
                        : "badge--completed"
                    }`}
                  >
                    {certVerified === false
                      ? "Seal Invalid"
                      : certVerified === "unavailable"
                      ? "Verification Unavailable"
                      : "Seal Verified"}
                  </span>
                  <span className="meta-tag mono">
                    {certificateData.algorithm || "HMAC-SHA256"}
                  </span>
                </div>
                <div className="mono" style={{ fontSize: "0.78rem", color: "var(--text-muted)", marginTop: "0.2rem" }}>
                  SHA-256 Seal:{" "}
                  {certificateData.signature
                    ? `${certificateData.signature.slice(0, 16)}…${certificateData.signature.slice(-8)}`
                    : "—"}
                </div>
              </div>
            </div>
            <button
              type="button"
              className="btn btn--secondary btn--sm no-print"
              onClick={handleDownloadCertificate}
            >
              Download Signed JSON
            </button>
          </section>
        )}

        {/* METADATA & TELEMETRY CARDS */}
        <section className="kpi-grid" aria-label="Session summary metrics">
          <div className="card kpi-card">
            <p className="kpi-label">Academic Score</p>
            <p className="kpi-value mono" style={{ fontSize: "1.35rem" }}>
              {submission
                ? submission.max_points !== undefined &&
                  submission.max_points !== submission.total_questions
                  ? `${submission.earned_points}/${submission.max_points} pts`
                  : `${submission.score}/${submission.total_questions}`
                : "—"}
            </p>
            <div style={{ display: "flex", alignItems: "center", gap: "0.4rem", flexWrap: "wrap" }}>
              <span className="kpi-meta">
                {submission ? `${submission.percentage}%` : "Not submitted"}
              </span>
              {submission?.grading_status === "pending_review" && (
                <span className="badge badge--flagged">Pending Review</span>
              )}
            </div>
          </div>

          <div className="card kpi-card">
            <p className="kpi-label">Integrity Risk</p>
            <p
              className="kpi-value mono"
              style={{ color: getRiskColor(attempt.cheating_score) }}
            >
              {attempt.cheating_score} pts
            </p>
            <span className="kpi-meta">
              {attempt.event_count} total event{attempt.event_count === 1 ? "" : "s"}
            </span>
          </div>

          <div className="card kpi-card">
            <p className="kpi-label">Identity &amp; Liveness</p>
            <p className="kpi-value" style={{ fontSize: "1.15rem" }}>
              {attempt.face_registered ? "Face Registered" : "Not Registered"}
            </p>
            <div className="session-meta-chips">
              <span
                className={`badge ${
                  livenessVerified ? "badge--completed" : "badge--neutral"
                }`}
              >
                {livenessVerified ? "Liveness Verified" : "Liveness Unverified"}
              </span>
            </div>
          </div>

          <div className="card kpi-card">
            <p className="kpi-label">Telemetry Coverage</p>
            <p
              className="kpi-value mono"
              style={{
                fontSize: "1.375rem",
                color:
                  attempt.status !== "ONGOING" && framesAnalyzed === 0
                    ? "var(--warning)"
                    : "var(--text-primary)",
              }}
            >
              {framesAnalyzed} frame{framesAnalyzed === 1 ? "" : "s"}
            </p>
            <span className="kpi-meta">
              {framesAnalyzed > 0 ? "Webcam frames analyzed" : "No webcam frames recorded"}
            </span>
          </div>

          <div className="card kpi-card">
            <p className="kpi-label">Session Window</p>
            <p className="kpi-value" style={{ fontSize: "0.95rem", lineHeight: 1.4 }}>
              {formatDateTime(attempt.started_at)}
            </p>
            <span className="kpi-meta">
              {attempt.ended_at
                ? `Ended ${formatDateTime(attempt.ended_at)}`
                : "Session still open"}
            </span>
          </div>
        </section>

        {/* PROCTOR REVIEW AUDIT TRAIL (VISIBLE IN PRINT & SCREEN) + INTERACTIVE OVERRIDE PANEL */}
        <section
          className={`card review-panel ${hasPriorReview ? "" : "no-print"}`}
          aria-labelledby="proctor-review-heading"
        >
          <div className="review-panel-header">
            <div style={{ display: "flex", alignItems: "center", gap: "0.5rem" }}>
              <span style={{ color: "var(--primary)", display: "inline-flex" }}>
                <ClipboardCheckIcon size={20} />
              </span>
              <div>
                <h2 id="proctor-review-heading" style={{ fontSize: "1.0625rem", margin: 0 }}>
                  Proctor Review &amp; Override
                </h2>
                  <p
                  className="no-print"
                  style={{ fontSize: "0.8125rem", color: "var(--text-muted)", margin: "0.15rem 0 0" }}
                >
                  Adjudicate flagged or disputed attempts with an auditable decision and note.
                </p>
              </div>
            </div>
          </div>

          {hasPriorReview && (
            <div className="review-audit-trail" role="region" aria-label="Prior reviewer audit trail">
              <div style={{ display: "flex", flexWrap: "wrap", gap: "0.5rem 1rem" }}>
                <span>
                  <strong>Reviewed by:</strong> {attempt.reviewed_by || "Admin"}
                </span>
                {attempt.reviewed_at && (
                  <span>
                    <strong>Timestamp:</strong> {formatDateTime(attempt.reviewed_at)}
                  </span>
                )}
              </div>
              {attempt.review_note && (
                <p style={{ margin: "0.25rem 0 0", color: "var(--text-primary)" }}>
                  <strong>Note:</strong> {attempt.review_note}
                </p>
              )}
            </div>
          )}

          <form onSubmit={handleSubmitReview} className="no-print">
            {reviewNotice && (
              <div
                className="alert alert--success"
                role="status"
                style={{ marginBottom: "0.875rem" }}
              >
                <CheckCircleIcon size={18} />
                <span>{reviewNotice}</span>
              </div>
            )}

            {reviewError && (
              <div
                className="alert alert--error"
                role="alert"
                style={{ marginBottom: "0.875rem" }}
              >
                <AlertTriangleIcon size={18} />
                <span>{reviewError}</span>
              </div>
            )}

            {attempt.status === "ONGOING" && (
              <div
                className="alert alert--warning"
                style={{ marginBottom: "0.875rem", fontSize: "0.8125rem" }}
              >
                <AlertTriangleIcon size={16} />
                <span>
                  This session is currently <strong>ONGOING</strong>. Saving a proctor decision
                  will override its active status immediately.
                </span>
              </div>
            )}

            <fieldset className="review-options-grid">
              <legend className="visually-hidden">Choose final session status</legend>
              {REVIEW_DECISIONS.map((opt) => {
                const selected = reviewStatus === opt.value;
                return (
                  <label
                    key={opt.value}
                    className={`review-option-card ${opt.modifier} ${
                      selected ? "review-option-card--selected" : ""
                    }`}
                  >
                    <input
                      type="radio"
                      name="proctor-review-status"
                      value={opt.value}
                      checked={selected}
                      onChange={() => setReviewStatus(opt.value)}
                      style={{ marginTop: 3, flexShrink: 0 }}
                    />
                    <div style={{ minWidth: 0 }}>
                      <div
                        style={{
                          fontWeight: 700,
                          fontSize: "0.875rem",
                          color: "var(--text-primary)",
                        }}
                      >
                        {opt.title}
                      </div>
                      <div
                        style={{
                          fontSize: "0.78rem",
                          color: "var(--text-secondary)",
                          marginTop: 2,
                          lineHeight: 1.4,
                        }}
                      >
                        {opt.subtitle}
                      </div>
                    </div>
                  </label>
                );
              })}
            </fieldset>

            <div className="form-field" style={{ marginBlockEnd: "0.875rem" }}>
              <label htmlFor="proctor-review-note" className="form-label">
                Reviewer Note &amp; Audit Justification
              </label>
              <textarea
                id="proctor-review-note"
                className="form-textarea"
                rows={3}
                maxLength={1000}
                placeholder="Document your findings (e.g. verified brief camera glare, confirmed unauthorized phone in frame)..."
                value={reviewNote}
                onChange={(e) => setReviewNote(e.target.value)}
              />
            </div>

            <div style={{ display: "flex", justifyContent: "flex-end", gap: "0.625rem" }}>
              <button
                type="submit"
                className="btn btn--primary"
                disabled={submittingReview}
              >
                {submittingReview ? "Saving Decision..." : "Save Review Decision"}
              </button>
            </div>
          </form>
        </section>

        {/* SUB-TAB SWITCHER (Proctor-first ordering; print stylesheet expands both) */}
        {(() => {
          const hasGradingSection = Boolean(submission && gradeEntries.length > 0);
          const defaultAuditTab =
            !hasGradingSection || attempt.status === "FLAGGED" || attempt.status === "TERMINATED"
              ? "timeline"
              : "grading";
          const activeAuditTab = auditTab || defaultAuditTab;

          return (
            <>
              {hasGradingSection && (
                <div className="audit-subtabs no-print" role="tablist" aria-label="Session audit sections">
                  <button
                    type="button"
                    role="tab"
                    aria-selected={activeAuditTab === "timeline"}
                    className={`audit-subtab ${activeAuditTab === "timeline" ? "audit-subtab--active" : ""}`}
                    onClick={() => setAuditTab("timeline")}
                  >
                    <span>Integrity Log &amp; Snapshots</span>
                    <span className="meta-tag mono">{events.length}</span>
                  </button>
                  <button
                    type="button"
                    role="tab"
                    aria-selected={activeAuditTab === "grading"}
                    className={`audit-subtab ${activeAuditTab === "grading" ? "audit-subtab--active" : ""}`}
                    onClick={() => setAuditTab("grading")}
                  >
                    <span>Responses &amp; Grading</span>
                    <span className="meta-tag mono">{gradeEntries.length}</span>
                  </button>
                </div>
              )}

              {/* CHRONOLOGICAL EVENT TIMELINE */}
              <section
                aria-labelledby="timeline-heading"
                className={hasGradingSection && activeAuditTab !== "timeline" ? "audit-panel--hidden" : ""}
                style={{ marginBottom: "1.5rem" }}
              >
                <h2 id="timeline-heading" style={{ fontSize: "1.0625rem", margin: "0 0 0.875rem" }}>
                  Chronological Integrity Log
                </h2>

                <div
                  className="table-wrapper"
                  tabIndex={0}
                  role="region"
                  aria-labelledby="timeline-table-caption"
                >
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
                          runningScore += Number(e.weight || 0);
                          const scoreColor = getRiskColor(runningScore);
                          const detailsSummary = formatEventDetailsSummary(e.details);
                          const snapIdx = e.evidence_url ? snapshotEvents.indexOf(e) : -1;

                          return (
                            <tr key={`${e.time}-${i}`}>
                              <th scope="row" className="mono" style={{ whiteSpace: "nowrap" }}>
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
                                      style={{ fontSize: "0.75rem", color: "var(--text-muted)" }}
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
                                      onClick={() => setSelectedEvidenceIndex(snapIdx)}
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
                                <span className="meta-tag mono">+{e.weight}</span>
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

              {/* ASSESSMENT ANSWERS & MANUAL GRADING */}
              {hasGradingSection && (
                <section
                  className={`card ${activeAuditTab !== "grading" ? "audit-panel--hidden" : ""}`}
                  style={{ padding: "1.25rem", marginBottom: "1.5rem" }}
                  aria-labelledby="assessment-grading-heading"
                >
                  <div className="review-panel-header" style={{ marginBottom: "1rem" }}>
                    <div>
                      <h2 id="assessment-grading-heading" style={{ fontSize: "1.0625rem", margin: 0 }}>
                        Assessment Responses &amp; Grading
                      </h2>
                      <p style={{ fontSize: "0.8125rem", color: "var(--text-muted)", margin: "0.15rem 0 0" }}>
                        Total: <strong className="mono">{submission.earned_points ?? submission.score} / {submission.max_points ?? submission.total_questions} pts</strong>
                        {submission.graded_by && (
                          <span> • Graded by {submission.graded_by}</span>
                        )}
                      </p>
                    </div>
                    <span
                      className={`badge ${
                        submission.grading_status === "pending_review"
                          ? "badge--flagged"
                          : "badge--completed"
                      }`}
                    >
                      {submission.grading_status === "pending_review" ? "Pending Review" : "Graded"}
                    </span>
                  </div>

                  {gradeNotice && (
                    <div className="alert alert--success" role="status" style={{ marginBottom: "0.875rem" }}>
                      <CheckCircleIcon size={18} />
                      <span>{gradeNotice}</span>
                    </div>
                  )}

                  {gradeError && (
                    <div className="alert alert--error" role="alert" style={{ marginBottom: "0.875rem" }}>
                      <AlertTriangleIcon size={18} />
                      <span>{gradeError}</span>
                    </div>
                  )}

                  <form onSubmit={handleSaveManualGrades} style={{ display: "grid", gap: "0.875rem" }}>
                    {gradeEntries.map(([qKey, gMeta]) => {
                      const idx = Number(qKey);
                      const qObj = Number.isInteger(idx) ? questions[idx] : null;
                      const qType = gMeta?.question_type || qObj?.question_type || "mcq_single";
                      const rawAns = studentAnswers[qKey];
                      const isEditable =
                        gMeta?.status === "pending_manual" ||
                        gMeta?.status === "manually_graded" ||
                        ["short_answer", "exercise_upload", "coding"].includes(qType);
                      const draft = gradeDrafts[qKey] || {
                        earned_points: gMeta?.earned_points ?? 0,
                        feedback: gMeta?.feedback || "",
                      };

                      let renderedAnswer = "Unanswered";
                      if (qType === "mcq_single" && typeof rawAns === "number") {
                        const optText = qObj?.options?.[rawAns];
                        renderedAnswer = optText
                          ? `${String.fromCharCode(65 + rawAns)}. ${optText}`
                          : `Option ${rawAns}`;
                      } else if (qType === "mcq_multi" && Array.isArray(rawAns) && rawAns.length > 0) {
                        renderedAnswer = rawAns
                          .map((i) => {
                            const optText = qObj?.options?.[i];
                            return optText
                              ? `${String.fromCharCode(65 + i)}. ${optText}`
                              : `Option ${i}`;
                          })
                          .join("; ");
                      } else if (qType === "short_answer") {
                        renderedAnswer =
                          typeof rawAns === "string" && rawAns.trim()
                            ? rawAns
                            : rawAns?.text || "Unanswered";
                      } else if (qType === "exercise_upload") {
                        if (rawAns && typeof rawAns === "object") {
                          renderedAnswer = rawAns.notes || (rawAns.file_name ? "File attached" : "Unanswered");
                        } else if (typeof rawAns === "string" && rawAns.trim()) {
                          renderedAnswer = rawAns;
                        }
                      } else if (qType === "coding") {
                        renderedAnswer =
                          typeof rawAns === "string"
                            ? rawAns || "Unanswered"
                            : rawAns?.code || "Unanswered";
                      }

                      const statusBadgeCls =
                        gMeta?.status === "pending_manual"
                          ? "badge--flagged"
                          : gMeta?.status === "manually_graded"
                          ? "badge--ongoing"
                          : "badge--completed";

                      const hasDownloadableUri =
                        typeof rawAns?.data_uri === "string" && rawAns.data_uri.startsWith("data:");

                      return (
                        <div key={qKey} className="question-editor-card">
                          <div className="question-editor-header">
                            <div style={{ display: "flex", alignItems: "center", gap: "0.5rem", flexWrap: "wrap" }}>
                              <span className="meta-tag mono">Q{Number.isInteger(idx) ? idx + 1 : qKey}</span>
                              <span className="meta-tag">{QUESTION_TYPE_LABELS[qType] || qType}</span>
                              <span className={`badge ${statusBadgeCls}`}>
                                {String(gMeta?.status || "auto_graded").replace(/_/g, " ")}
                              </span>
                            </div>
                            <span className="mono" style={{ fontSize: "0.875rem", fontWeight: 700 }}>
                              {gMeta?.earned_points ?? 0} / {gMeta?.max_points ?? 1} pts
                            </span>
                          </div>

                          {qObj?.question && (
                            <div style={{ fontWeight: 600, fontSize: "0.9375rem" }}>
                              <InlineCodeText text={qObj.question} />
                            </div>
                          )}

                          <div
                            style={{
                              padding: "0.625rem 0.75rem",
                              borderRadius: "var(--radius-md)",
                              background: "var(--bg-subtle)",
                              fontSize: "0.875rem",
                              whiteSpace: "pre-wrap",
                            }}
                          >
                            <strong>Student Answer: </strong>
                            {qType === "coding" ? (
                              <>
                                {(rawAns?.language || qObj?.metadata?.language) && (
                                  <span className="meta-tag mono" style={{ marginLeft: "0.4rem" }}>
                                    {rawAns?.language || qObj?.metadata?.language}
                                  </span>
                                )}
                                <pre className="code-response-block mono">{renderedAnswer}</pre>
                              </>
                            ) : (
                              <span>{renderedAnswer}</span>
                            )}
                            {qType === "exercise_upload" && rawAns?.file_name && (
                              <div style={{ marginTop: "0.5rem", display: "flex", alignItems: "center", gap: "0.6rem", flexWrap: "wrap" }}>
                                <span className="mono" style={{ fontSize: "0.8rem" }}>
                                  Attachment: {rawAns.file_name}
                                </span>
                                {hasDownloadableUri ? (
                                  <a
                                    href={rawAns.data_uri}
                                    download={rawAns.file_name}
                                    className="btn btn--secondary btn--sm"
                                  >
                                    Download {rawAns.file_name}
                                  </a>
                                ) : (
                                  <button
                                    type="button"
                                    className="btn btn--secondary btn--sm"
                                    onClick={() => {
                                      const fallbackText =
                                        rawAns.notes ||
                                        `Demo attachment placeholder for ${rawAns.file_name} (Session #${attempt.attempt_id}).`;
                                      const blob = new Blob([fallbackText], { type: "text/plain;charset=utf-8" });
                                      const url = URL.createObjectURL(blob);
                                      const a = document.createElement("a");
                                      a.href = url;
                                      a.download = rawAns.file_name;
                                      a.click();
                                      URL.revokeObjectURL(url);
                                    }}
                                  >
                                    Download {rawAns.file_name}
                                  </button>
                                )}
                              </div>
                            )}
                          </div>

                          {qType === "coding" && gMeta?.test_results && (
                            <div className="code-console-panel" style={{ marginTop: "0.25rem" }}>
                              <div className="code-test-summary" style={{ marginBottom: "0.4rem" }}>
                                <strong className="mono" style={{ fontSize: "0.8125rem" }}>
                                  Test Results: {gMeta.test_results.passed ?? 0} /{" "}
                                  {gMeta.test_results.total ?? 0} passed
                                </strong>
                                {gMeta.test_results.backend && (
                                  <span className="meta-tag mono">
                                    {gMeta.test_results.backend}
                                  </span>
                                )}
                              </div>
                              {Array.isArray(gMeta.test_results.results) &&
                                gMeta.test_results.results.length > 0 && (
                                  <div style={{ display: "flex", flexWrap: "wrap", gap: "0.4rem" }}>
                                    {gMeta.test_results.results.map((tcRes, tcIdx) => {
                                      const st = String(
                                        tcRes.status || (tcRes.passed ? "PASSED" : "FAILED")
                                      ).toUpperCase();
                                      const badgeCls =
                                        st === "PASSED"
                                          ? "badge--completed"
                                          : st === "TIMEOUT"
                                          ? "badge--flagged"
                                          : "badge--terminated";
                                      return (
                                        <span
                                          key={tcRes.index ?? tcIdx}
                                          className={`badge ${badgeCls} mono`}
                                          title={
                                            tcRes.stderr
                                              ? tcRes.stderr
                                              : `Expected: ${tcRes.expected_output ?? ""} | Actual: ${tcRes.stdout ?? ""}`
                                          }
                                        >
                                          Test #{(tcRes.index ?? tcIdx) + 1}: {st}
                                          {tcRes.is_hidden ? " (Hidden)" : ""}
                                          {typeof tcRes.runtime_ms === "number"
                                            ? ` • ${tcRes.runtime_ms}ms`
                                            : ""}
                                        </span>
                                      );
                                    })}
                                  </div>
                                )}
                            </div>
                          )}

                          {qObj?.metadata?.rubric && (
                            <div style={{ fontSize: "0.8rem", color: "var(--text-muted)" }}>
                              <strong>Rubric: </strong>
                              {qObj.metadata.rubric}
                            </div>
                          )}

                          {isEditable ? (
                            <div
                              style={{
                                display: "grid",
                                gridTemplateColumns: "minmax(120px, 160px) 1fr",
                                gap: "0.75rem",
                                alignItems: "start",
                              }}
                            >
                              <div className="form-field" style={{ marginBlockEnd: 0 }}>
                                <label htmlFor={`grade-pts-${qKey}`} className="form-label">
                                  Points (max {gMeta?.max_points ?? 1})
                                </label>
                                <input
                                  id={`grade-pts-${qKey}`}
                                  type="number"
                                  step="0.5"
                                  min={0}
                                  max={gMeta?.max_points ?? 1}
                                  className="form-input mono"
                                  aria-label={`Points for Question ${Number.isInteger(idx) ? idx + 1 : qKey}`}
                                  value={draft.earned_points}
                                  onChange={(e) =>
                                    setGradeDrafts((prev) => ({
                                      ...prev,
                                      [qKey]: { ...draft, earned_points: e.target.value },
                                    }))
                                  }
                                />
                              </div>
                              <div className="form-field" style={{ marginBlockEnd: 0 }}>
                                <label htmlFor={`grade-fb-${qKey}`} className="form-label">
                                  Grader Feedback
                                </label>
                                <input
                                  id={`grade-fb-${qKey}`}
                                  className="form-input"
                                  placeholder="Optional feedback for candidate..."
                                  aria-label={`Feedback for Question ${Number.isInteger(idx) ? idx + 1 : qKey}`}
                                  value={draft.feedback}
                                  onChange={(e) =>
                                    setGradeDrafts((prev) => ({
                                      ...prev,
                                      [qKey]: { ...draft, feedback: e.target.value },
                                    }))
                                  }
                                />
                              </div>
                            </div>
                          ) : (
                            gMeta?.feedback && (
                              <div style={{ fontSize: "0.8125rem", color: "var(--text-secondary)" }}>
                                <strong>Auto-grader note: </strong>
                                {gMeta.feedback}
                              </div>
                            )
                          )}
                        </div>
                      );
                    })}

                    {hasManualItems && (
                      <div style={{ display: "flex", justifyContent: "flex-end" }}>
                        <button type="submit" className="btn btn--primary" disabled={savingGrades}>
                          {savingGrades ? "Saving Grades..." : "Save Grades"}
                        </button>
                      </div>
                    )}
                  </form>
                </section>
              )}
            </>
          );
        })()}

        {/* Evidence Snapshot Lightbox */}
        <dialog
          ref={lightboxRef}
          className="modal-dialog evidence-lightbox-dialog"
          aria-labelledby="evidence-lightbox-title"
          onClose={() => setSelectedEvidenceIndex(-1)}
          onCancel={(e) => {
            e.preventDefault();
            setSelectedEvidenceIndex(-1);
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
              setSelectedEvidenceIndex(-1);
            }
            backdropPressRef.current = false;
          }}
        >
          {selectedEvidence && (
            <>
              <div className="modal-body">
                <div className="modal-head-row">
                  <div style={{ display: "flex", alignItems: "center", gap: "0.625rem", flexWrap: "wrap" }}>
                    <h1 id="evidence-lightbox-title" className="modal-title" style={{ margin: 0 }}>
                      {String(selectedEvidence.event_type || "").replace(/_/g, " ")}
                    </h1>
                    <span className="meta-tag mono">
                      +{selectedEvidence.weight} pts
                    </span>
                  </div>
                  <button
                    type="button"
                    className="modal-close-btn"
                    onClick={() => setSelectedEvidenceIndex(-1)}
                    aria-label="Close snapshot preview"
                  >
                    <svg width="16" height="16" viewBox="0 0 16 16" fill="none" aria-hidden="true">
                      <path d="M4 4l8 8M12 4l-8 8" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" />
                    </svg>
                  </button>
                </div>
                <p className="modal-desc" style={{ margin: "0.375rem 0 1rem" }}>
                  Captured at {formatTimestamp(selectedEvidence.time)}
                  {selectedEvidence.details?.distance !== undefined
                    ? ` • distance ${Number(selectedEvidence.details.distance).toFixed(4)}${
                        selectedEvidence.details.band ? ` (${selectedEvidence.details.band})` : ""
                      }`
                    : ""}
                  {selectedEvidence.details?.confidence !== undefined
                    ? ` • confidence ${(Number(selectedEvidence.details.confidence) * 100).toFixed(1)}%`
                    : ""}
                  {snapshotEvents.length > 1
                    ? ` • Snapshot ${selectedEvidenceIndex + 1} of ${snapshotEvents.length}`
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
              <div className="modal-actions modal-actions--split">
                <div style={{ display: "flex", gap: "0.5rem" }}>
                  {snapshotEvents.length > 1 && (
                    <>
                      <button
                        type="button"
                        className="btn btn--secondary btn--sm"
                        disabled={selectedEvidenceIndex <= 0}
                        onClick={() => setSelectedEvidenceIndex((i) => Math.max(0, i - 1))}
                      >
                        <ChevronLeftIcon size={15} />
                        <span>Prev</span>
                      </button>
                      <button
                        type="button"
                        className="btn btn--secondary btn--sm"
                        disabled={selectedEvidenceIndex >= snapshotEvents.length - 1}
                        onClick={() =>
                          setSelectedEvidenceIndex((i) => Math.min(snapshotEvents.length - 1, i + 1))
                        }
                      >
                        <span>Next</span>
                        <ChevronRightIcon size={15} />
                      </button>
                    </>
                  )}
                </div>
                <button
                  type="button"
                  className="btn btn--primary"
                  onClick={() => setSelectedEvidenceIndex(-1)}
                  autoFocus
                >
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