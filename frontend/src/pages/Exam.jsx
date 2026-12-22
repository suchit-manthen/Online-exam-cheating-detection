import { useCallback, useEffect, useRef, useState } from "react";
import { useLocation, useNavigate } from "react-router-dom";
import ConfirmDialog from "../components/ConfirmDialog";
import {
  AlertTriangleIcon,
  CheckCircleIcon,
  ChevronLeftIcon,
  ChevronRightIcon,
  FlagIcon,
  LogOutIcon,
  RefreshIcon,
  ShieldCheckIcon,
  XCircleIcon,
} from "../components/Icons";
import StatusBadge from "../components/StatusBadge";
import Timer from "../components/Timer";
import Webcam from "../components/Webcam";
import { apiRequest } from "../config/api";
import { clearAuth } from "../utils/auth";
import { blockClipboard } from "../utils/clipboard";
import {
  addFullscreenListener,
  enterFullscreen,
  exitFullscreen,
  isFullscreen,
  removeFullscreenListener,
} from "../utils/fullscreen";
import { startTabMonitoring } from "../utils/monitor";

const WARNING_MESSAGES = {
  PHONE_DETECTED: "Mobile phone detected in frame. Remove prohibited devices immediately.",
  MULTIPLE_FACES: "Multiple faces detected. Only the registered candidate may be in view.",
  NO_FACE: "No face detected. Remain centered in front of the webcam.",
  LOOKING_AWAY: "Head turned away from screen. Please keep looking forward.",
  LOOKING_DOWN: "Head tilted downward away from screen. Keep your eyes on the assessment.",
  GAZE_AWAY: "Suspicious eye movement detected. Keep your focus on the assessment.",
  FINAL_WARNING: "Final integrity warning: further violations will automatically terminate your exam.",
  WARNING_YELLOW: "Elevated risk score recorded. Continue following all proctoring rules.",
  WARNING: "Integrity notice: suspicious activity has been recorded.",
  IDENTITY_MISMATCH: "Face identity mismatch detected. Ensure only the registered candidate is present.",
};

function getWarningTone(w) {
  if (w === "PHONE_DETECTED" || w === "FINAL_WARNING" || w === "IDENTITY_MISMATCH") {
    return "alert--error";
  }
  return "alert--warning";
}

const SESSION_KEY = "secureexam_active_session";

function readSessionBackup() {
  try {
    const raw = sessionStorage.getItem(SESSION_KEY);
    return raw ? JSON.parse(raw) : null;
  } catch {
    return null;
  }
}

export default function Exam() {
  const navigate = useNavigate();
  const location = useLocation();
  const backup = readSessionBackup();

  const attemptId = location.state?.attemptId ?? backup?.attemptId ?? null;
  const examId = location.state?.examId ?? backup?.examId ?? "ai_exam_1";
  const initialExpiresAt = location.state?.expiresAt ?? backup?.expiresAt ?? null;

  const [examMeta, setExamMeta] = useState(location.state?.examMeta ?? null);
  const [expiresAt, setExpiresAt] = useState(initialExpiresAt);
  const [timerSeconds, setTimerSeconds] = useState(() => {
    if (typeof location.state?.remainingSeconds === "number" && location.state.remainingSeconds >= 0) {
      return location.state.remainingSeconds;
    }
    if (initialExpiresAt) {
      const diff = Math.floor((new Date(initialExpiresAt).getTime() - Date.now()) / 1000);
      if (Number.isFinite(diff) && diff > 0) return diff;
    }
    return location.state?.examMeta?.duration_seconds || 1800;
  });
  const [questions, setQuestions] = useState([]);
  const [loadingExam, setLoadingExam] = useState(true);
  const [loadError, setLoadError] = useState("");

  const [current, setCurrent] = useState(0);
  const [answers, setAnswers] = useState(() => location.state?.draftAnswers || {});
  const [flaggedQuestions, setFlaggedQuestions] = useState({});

  const [submitted, setSubmitted] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [submitError, setSubmitError] = useState("");
  const [submissionResult, setSubmissionResult] = useState(null);
  const [confirmOpen, setConfirmOpen] = useState(false);

  const [terminated, setTerminated] = useState(false);
  const [terminationReason, setTerminationReason] = useState("");
  const [warning, setWarning] = useState(null);

  const [fullscreenWarning, setFullscreenWarning] = useState(false);
  const [countdown, setCountdown] = useState(5);

  const fullscreenTimerRef = useRef(null);
  const fullscreenExitCountRef = useRef(0);
  const fullscreenDialogRef = useRef(null);
  const answersRef = useRef(answers);
  const closedRef = useRef(false);

  useEffect(() => {
    answersRef.current = answers;
  }, [answers]);

  // Persist session backup so refresh/crash keeps attempt context
  useEffect(() => {
    if (!attemptId || submitted || terminated) return;
    try {
      sessionStorage.setItem(SESSION_KEY, JSON.stringify({ attemptId, examId, expiresAt }));
    } catch {
      // Ignore storage quota / privacy mode errors
    }
  }, [attemptId, examId, expiresAt, submitted, terminated]);

  // Hydrate draft answers & server clock if page refreshed without location.state
  useEffect(() => {
    if (!attemptId || location.state?.draftAnswers) return;
    let cancelled = false;
    apiRequest("/attempts/active", {
      onUnauthorized: () => navigate("/", { replace: true }),
    })
      .then((res) => {
        if (cancelled) return;
        const active = res?.active_attempt;
        if (active && String(active.attempt_id) === String(attemptId)) {
          if (active.draft_answers && Object.keys(active.draft_answers).length > 0) {
            setAnswers((prev) => (Object.keys(prev).length === 0 ? active.draft_answers : prev));
          }
          if (active.expires_at) setExpiresAt(active.expires_at);
          if (typeof active.remaining_seconds === "number") {
            setTimerSeconds(Math.max(0, active.remaining_seconds));
          }
        }
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [attemptId, location.state?.draftAnswers, navigate]);

  // Debounced draft answer autosave (every 5s after changes)
  const draftTimerRef = useRef(null);
  useEffect(() => {
    if (!attemptId || submitted || terminated || loadingExam) return;
    if (Object.keys(answers).length === 0) return;

    if (draftTimerRef.current) clearTimeout(draftTimerRef.current);
    draftTimerRef.current = setTimeout(() => {
      apiRequest(`/attempts/${encodeURIComponent(attemptId)}/answers`, {
        method: "PUT",
        body: { answers: answersRef.current },
        onUnauthorized: () => navigate("/", { replace: true }),
      }).catch((err) => console.error("Draft autosave failed:", err));
    }, 5000);

    return () => {
      if (draftTimerRef.current) clearTimeout(draftTimerRef.current);
    };
  }, [answers, attemptId, submitted, terminated, loadingExam, navigate]);

  useEffect(() => {
    closedRef.current = submitted || terminated;
  }, [submitted, terminated]);

  useEffect(() => {
    document.title = terminated
      ? "Exam Terminated | SecureExam"
      : submitted
      ? "Exam Submitted | SecureExam"
      : `${examMeta?.title || "Active Exam"} | SecureExam`;
  }, [examMeta?.title, submitted, terminated]);

  // Require an active verified attemptId
  useEffect(() => {
    if (!attemptId) {
      navigate("/face-verify", { replace: true });
    }
  }, [attemptId, navigate]);

  // Fetch server-side question bank (single source of truth)
  const loadQuestions = useCallback(async () => {
    if (!attemptId) return;
    setLoadingExam(true);
    setLoadError("");
    try {
      const data = await apiRequest(
        `/exams/${encodeURIComponent(examId)}/questions?attempt_id=${encodeURIComponent(attemptId)}`,
        {
          onUnauthorized: () => navigate("/", { replace: true }),
        }
      );
      setQuestions(Array.isArray(data.questions) ? data.questions : []);
      const serverDuration = data.duration_seconds || 1800;
      setExamMeta({
        exam_id: data.exam_id,
        title: data.title,
        description: data.description,
        duration_seconds: serverDuration,
        question_count: data.question_count || (data.questions?.length ?? 0),
      });
      if (expiresAt) {
        const diff = Math.floor((new Date(expiresAt).getTime() - Date.now()) / 1000);
        setTimerSeconds(Number.isFinite(diff) ? Math.max(0, diff) : serverDuration);
      } else {
        setTimerSeconds(serverDuration);
      }
    } catch (err) {
      setLoadError(err.message || "Failed to load exam questions from the server.");
    } finally {
      setLoadingExam(false);
    }
  }, [attemptId, examId, expiresAt, navigate]);

  useEffect(() => {
    loadQuestions();
  }, [loadQuestions]);

  // Control native <dialog> for fullscreen warning
  useEffect(() => {
    const dialog = fullscreenDialogRef.current;
    if (!dialog) return;
    if (fullscreenWarning && !submitted && !terminated) {
      if (!dialog.open) dialog.showModal();
    } else if (dialog.open) {
      dialog.close();
    }
  }, [fullscreenWarning, submitted, terminated]);

  const clearFullscreenTimer = useCallback(() => {
    if (fullscreenTimerRef.current) {
      clearInterval(fullscreenTimerRef.current);
      fullscreenTimerRef.current = null;
    }
  }, []);

  const handleTermination = useCallback(
    async (reason) => {
      clearFullscreenTimer();
      setFullscreenWarning(false);
      setTerminationReason(reason || "Multiple integrity violations detected.");
      setTerminated(true);
      try {
        sessionStorage.removeItem(SESSION_KEY);
      } catch {
        // Ignore storage errors
      }
      await exitFullscreen();
    },
    [clearFullscreenTimer]
  );

  // Log behavioral frontend events
  const logEvent = useCallback(
    async (event) => {
      if (!attemptId || closedRef.current) return;

      try {
        const data = await apiRequest("/log-event", {
          method: "POST",
          body: { event, attempt_id: attemptId },
          onUnauthorized: () => navigate("/", { replace: true }),
        });

        if (data?.warning) setWarning(data.warning);
        if (data?.status === "TERMINATED") {
          await handleTermination(data.termination_reason);
        }
      } catch (err) {
        console.error("Failed to log event:", err);
      }
    },
    [attemptId, handleTermination, navigate]
  );

  // Fullscreen exit detection with clean timer lifecycle
  useEffect(() => {
    if (!attemptId || submitted || terminated || loadingExam) return;

    const handleFullscreenChange = () => {
      if (!isFullscreen()) {
        clearFullscreenTimer();
        setFullscreenWarning(true);
        setCountdown(5);

        fullscreenTimerRef.current = setInterval(() => {
          setCountdown((prev) => {
            if (prev <= 1) {
              clearFullscreenTimer();
              fullscreenExitCountRef.current += 1;
              const count = fullscreenExitCountRef.current;

              if (count === 1) {
                logEvent("FULLSCREEN_EXIT_WARNING");
              } else if (count === 2) {
                logEvent("FULLSCREEN_EXIT_REPEAT");
              } else {
                logEvent("FULLSCREEN_TERMINATED");
                handleTermination("Exam terminated due to repeated fullscreen exits.");
              }
              return 0;
            }
            return prev - 1;
          });
        }, 1000);
      } else {
        clearFullscreenTimer();
        setFullscreenWarning(false);
      }
    };

    addFullscreenListener(handleFullscreenChange);
    return () => {
      removeFullscreenListener(handleFullscreenChange);
      clearFullscreenTimer();
    };
  }, [attemptId, submitted, terminated, loadingExam, clearFullscreenTimer, logEvent, handleTermination]);

  // Tab switching & clipboard lockdown
  useEffect(() => {
    if (!attemptId || submitted || terminated || loadingExam) return;
    const cleanupTab = startTabMonitoring(logEvent);
    const cleanupClipboard = blockClipboard(logEvent);
    return () => {
      cleanupTab();
      cleanupClipboard();
    };
  }, [attemptId, submitted, terminated, loadingExam, logEvent]);

  // Webcam frame analysis
  const sendFrameToBackend = useCallback(
    async (image) => {
      if (!attemptId || closedRef.current) return;

      try {
        const data = await apiRequest("/analyze-frame", {
          method: "POST",
          body: { image, attempt_id: attemptId },
          onUnauthorized: () => navigate("/", { replace: true }),
        });

        if (data.status === "TERMINATED") {
          await handleTermination(data.termination_reason);
          return;
        }

        if (data.warning) {
          setWarning(data.warning);
        } else if (data.confirmed_event === "PHONE_DETECTED") {
          setWarning("PHONE_DETECTED");
        } else if (data.confirmed_event === "MULTIPLE_FACES") {
          setWarning("MULTIPLE_FACES");
        } else if (data.confirmed_event === "NO_FACE") {
          setWarning("NO_FACE");
        } else if (data.confirmed_event === "LOOKING_DOWN") {
          setWarning("LOOKING_DOWN");
        } else if (
          data.confirmed_event === "LOOKING_LEFT" ||
          data.confirmed_event === "LOOKING_RIGHT"
        ) {
          setWarning("LOOKING_AWAY");
        } else if (
          data.confirmed_event === "GAZE_LEFT" ||
          data.confirmed_event === "GAZE_RIGHT"
        ) {
          setWarning("GAZE_AWAY");
        } else if (!data.active_event && !data.phone_detected) {
          setWarning(null);
        }
      } catch (err) {
        // Ignore transient rate-limit or network blips without disrupting exam flow
        console.error("Frame analysis error:", err);
      }
    },
    [attemptId, handleTermination, navigate]
  );

  // Submit exam (manual or timer expiry)
  const submitExam = useCallback(async () => {
    if (!attemptId || submitting || closedRef.current) return;
    setSubmitting(true);
    setSubmitError("");
    clearFullscreenTimer();

    try {
      const result = await apiRequest("/end-exam", {
        method: "POST",
        body: { attempt_id: attemptId, answers: answersRef.current },
        onUnauthorized: () => navigate("/", { replace: true }),
      });

      setConfirmOpen(false);
      setFullscreenWarning(false);
      try {
        sessionStorage.removeItem(SESSION_KEY);
      } catch {
        // Ignore storage errors
      }
      await exitFullscreen();

      if (result.status === "TERMINATED") {
        setTerminationReason(result.reason || "Exam terminated due to integrity breach.");
        setTerminated(true);
      } else {
        setSubmissionResult(result);
        setSubmitted(true);
      }
    } catch (err) {
      setSubmitError(err.message || "Failed to submit exam. Please retry.");
      setConfirmOpen(false);
    } finally {
      setSubmitting(false);
    }
  }, [attemptId, clearFullscreenTimer, navigate, submitting]);

  const handleSignOut = () => {
    clearAuth();
    navigate("/", { replace: true });
  };

  const toggleFlagQuestion = (index) => {
    setFlaggedQuestions((prev) => ({ ...prev, [index]: !prev[index] }));
  };

  // ---------------- TERMINATED STATE ----------------
  if (terminated) {
    return (
      <main className="center-screen">
        <section className="card status-panel" aria-labelledby="terminated-title">
          <div className="status-icon-circle status-icon-circle--danger">
            <XCircleIcon size={30} />
          </div>
          <h1 id="terminated-title" style={{ fontSize: "1.5rem", margin: "0 0 0.5rem" }}>
            Exam Terminated
          </h1>
          <p style={{ color: "var(--text-secondary)", fontSize: "0.9375rem", margin: "0 0 1.5rem" }}>
            {terminationReason || "Integrity threshold exceeded during the proctored session."}
          </p>
          <div style={{ display: "flex", gap: "0.75rem", justifyContent: "center", flexWrap: "wrap" }}>
            <button type="button" className="btn btn--danger" onClick={handleSignOut}>
              <LogOutIcon size={16} />
              <span>Sign Out</span>
            </button>
          </div>
        </section>
      </main>
    );
  }

  // ---------------- SUBMITTED STATE ----------------
  if (submitted) {
    const graded = submissionResult?.exam_result;
    return (
      <main className="center-screen">
        <section className="card status-panel" aria-labelledby="submitted-title">
          <div className="status-icon-circle status-icon-circle--success">
            <CheckCircleIcon size={30} />
          </div>
          <h1 id="submitted-title" style={{ fontSize: "1.5rem", margin: "0 0 0.5rem" }}>
            Exam Submitted
          </h1>
          <p style={{ color: "var(--text-secondary)", fontSize: "0.9375rem", margin: "0 0 0.5rem" }}>
            Your responses for <strong>{examMeta?.title || "the assessment"}</strong> have been recorded and graded.
          </p>

          <div className="result-summary-grid">
            <div className="result-stat-box">
              <div className="kpi-label">Score</div>
              <div className="mono" style={{ fontSize: "1.25rem", fontWeight: 700, marginTop: 4 }}>
                {graded ? `${graded.correct} / ${graded.total} (${graded.percentage}%)` : "Recorded"}
              </div>
            </div>
            <div className="result-stat-box">
              <div className="kpi-label">Session Status</div>
              <div style={{ marginTop: 6 }}>
                <StatusBadge status={submissionResult?.status || "COMPLETED"} />
              </div>
            </div>
          </div>

          {submissionResult?.reason && (
            <p style={{ fontSize: "0.8125rem", color: "var(--text-muted)", margin: "0 0 1.5rem" }}>
              {submissionResult.reason}
            </p>
          )}

          <div style={{ display: "flex", gap: "0.75rem", justifyContent: "center", flexWrap: "wrap" }}>
            <button type="button" className="btn btn--secondary" onClick={() => navigate("/face-verify", { replace: true })}>
              Start New Attempt
            </button>
            <button type="button" className="btn btn--primary" onClick={handleSignOut}>
              <LogOutIcon size={16} />
              <span>Sign Out</span>
            </button>
          </div>
        </section>
      </main>
    );
  }

  // ---------------- LOADING / ERROR STATE ----------------
  if (loadingExam || loadError || questions.length === 0) {
    return (
      <main className="center-screen">
        <section className="card status-panel">
          {loadingExam ? (
            <div style={{ display: "flex", flexDirection: "column", alignItems: "center", gap: "0.875rem" }}>
              <span className="spinner" style={{ width: 28, height: 28, color: "var(--primary)" }} aria-hidden="true" />
              <p style={{ margin: 0, color: "var(--text-secondary)", fontWeight: 500 }}>
                Loading assessment questions...
              </p>
            </div>
          ) : (
            <>
              <div className="status-icon-circle status-icon-circle--danger">
                <AlertTriangleIcon size={28} />
              </div>
              <h1 style={{ fontSize: "1.25rem", margin: "0 0 0.5rem" }}>Unable to Load Assessment</h1>
              <p style={{ color: "var(--text-secondary)", fontSize: "0.9rem", margin: "0 0 1.25rem" }}>
                {loadError || "No questions were returned for this exam."}
              </p>
              <button type="button" className="btn btn--primary" onClick={loadQuestions}>
                <RefreshIcon size={16} />
                <span>Retry</span>
              </button>
            </>
          )}
        </section>
      </main>
    );
  }

  const activeQuestion = questions[current];
  const answeredCount = Object.keys(answers).length;
  const unansweredCount = Math.max(0, questions.length - answeredCount);
  const progressPct = Math.round((answeredCount / questions.length) * 100);

  return (
    <div className="page-shell">
      {/* Native Dialog: Fullscreen Enforcement */}
      <dialog
        ref={fullscreenDialogRef}
        className="modal-dialog"
        aria-labelledby="fs-title"
        onCancel={(e) => e.preventDefault()}
      >
        <div className="modal-body" style={{ textAlign: "center" }}>
          <div className="status-icon-circle status-icon-circle--danger" style={{ width: 52, height: 52 }}>
            <AlertTriangleIcon size={24} />
          </div>
          <h1 id="fs-title" className="modal-title">
            Fullscreen Mode Required
          </h1>
          <p className="modal-desc">
            Return to fullscreen within <strong className="mono">{countdown}s</strong> to avoid an integrity penalty.
          </p>
        </div>
        <div className="modal-actions" style={{ justifyContent: "center" }}>
          <button
            type="button"
            className="btn btn--primary"
            onClick={async () => {
              await enterFullscreen();
              setFullscreenWarning(false);
            }}
            autoFocus
          >
            Re-enter Fullscreen
          </button>
        </div>
      </dialog>

      {/* Native Dialog: Confirm Submission */}
      <ConfirmDialog
        open={confirmOpen}
        title="Submit your exam?"
        description={
          unansweredCount > 0
            ? `You have answered ${answeredCount} of ${questions.length} questions (${unansweredCount} unanswered). Once submitted, you cannot change your answers.`
            : `All ${questions.length} questions are answered. Once submitted, your responses will be graded immediately.`
        }
        confirmLabel="Submit Exam"
        cancelLabel="Continue Exam"
        confirmVariant="success"
        busy={submitting}
        onConfirm={submitExam}
        onCancel={() => setConfirmOpen(false)}
      />

      {/* Sticky Exam Header */}
      <header className="exam-header">
        <div style={{ display: "flex", alignItems: "center", gap: "0.75rem" }}>
          <span className="brand-mark">
            <ShieldCheckIcon size={18} />
          </span>
          <div>
            <div style={{ fontWeight: 700, fontSize: "0.95rem", lineHeight: 1.2 }}>
              {examMeta?.title || "SecureExam Assessment"}
            </div>
            <div style={{ fontSize: "0.75rem", color: "var(--text-muted)" }}>
              Session <span className="mono">#{attemptId}</span> • {answeredCount}/{questions.length} answered
            </div>
          </div>
        </div>

        <div className="header-actions">
          <Timer
            key={timerSeconds}
            durationSeconds={timerSeconds}
            paused={submitted || terminated || submitting}
            onExpire={submitExam}
          />
          <button
            type="button"
            className="btn btn--danger-outline btn--sm"
            onClick={() => setConfirmOpen(true)}
            disabled={submitting}
          >
            Finish Exam
          </button>
        </div>
      </header>

      <main className="container">
        {warning && (
          <div className={`alert ${getWarningTone(warning)} exam-banner`} role="alert">
            <AlertTriangleIcon size={18} />
            <div>
              <strong>Proctoring Alert: </strong>
              <span>{WARNING_MESSAGES[warning] || "Integrity warning recorded."}</span>
            </div>
          </div>
        )}

        {submitError && (
          <div className="alert alert--error exam-banner" role="alert">
            <AlertTriangleIcon size={18} />
            <span>{submitError}</span>
          </div>
        )}

        <div className="exam-workspace">
          {/* LEFT: QUESTION WORKSPACE */}
          <section className="card question-card" aria-label={`Question ${current + 1} of ${questions.length}`}>
            <div className="question-meta">
              <div style={{ display: "flex", alignItems: "center", gap: "0.625rem" }}>
                <span className="badge badge--ongoing mono">
                  Question {current + 1} / {questions.length}
                </span>
                {answers[current] !== undefined && (
                  <span className="badge badge--completed">Answered</span>
                )}
              </div>

              <button
                type="button"
                className="btn btn--ghost btn--sm"
                aria-pressed={Boolean(flaggedQuestions[current])}
                onClick={() => toggleFlagQuestion(current)}
                style={flaggedQuestions[current] ? { color: "var(--warning)", background: "var(--warning-bg)" } : undefined}
              >
                <FlagIcon size={14} />
                <span>{flaggedQuestions[current] ? "Flagged for review" : "Flag for review"}</span>
              </button>
            </div>

            <fieldset className="options-fieldset">
              <legend className="question-prompt">{activeQuestion.question}</legend>

              {activeQuestion.options.map((opt, idx) => {
                const isSelected = answers[current] === idx;
                const inputId = `q-${current}-opt-${idx}`;
                return (
                  <label
                    key={idx}
                    htmlFor={inputId}
                    className={`option-label ${isSelected ? "option-label--selected" : ""}`}
                  >
                    <input
                      id={inputId}
                      type="radio"
                      name={`question-${current}`}
                      value={idx}
                      checked={isSelected}
                      onChange={() => setAnswers((prev) => ({ ...prev, [current]: idx }))}
                      className="visually-hidden"
                    />
                    <span className="option-key" aria-hidden="true">
                      {String.fromCharCode(65 + idx)}
                    </span>
                    <span style={{ fontSize: "0.9375rem", color: "var(--text-primary)" }}>{opt}</span>
                  </label>
                );
              })}
            </fieldset>

            <div className="question-footer">
              <button
                type="button"
                className="btn btn--secondary"
                onClick={() => setCurrent((c) => Math.max(0, c - 1))}
                disabled={current === 0}
              >
                <ChevronLeftIcon size={16} />
                <span>Previous</span>
              </button>

              {current < questions.length - 1 ? (
                <button
                  type="button"
                  className="btn btn--primary"
                  onClick={() => setCurrent((c) => Math.min(questions.length - 1, c + 1))}
                >
                  <span>Next Question</span>
                  <ChevronRightIcon size={16} />
                </button>
              ) : (
                <button
                  type="button"
                  className="btn btn--success"
                  onClick={() => setConfirmOpen(true)}
                  disabled={submitting}
                >
                  {submitting ? "Submitting..." : "Submit Exam"}
                </button>
              )}
            </div>
          </section>

          {/* RIGHT: DOCKED PALETTE + LIVE PROCTORING CAMERA */}
          <aside className="exam-sidebar" aria-label="Exam navigation and proctoring">
            <section className="card" style={{ padding: "1.25rem" }}>
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: "0.5rem" }}>
                <h2 style={{ fontSize: "0.875rem", fontWeight: 700, margin: 0 }}>Question Navigator</h2>
                <span className="mono" style={{ fontSize: "0.75rem", color: "var(--text-muted)" }}>
                  {progressPct}%
                </span>
              </div>

              <div className="progress-track" style={{ marginBottom: "1rem" }}>
                <div className="progress-fill" style={{ width: `${progressPct}%` }} />
              </div>

              <div className="palette-grid">
                {questions.map((_, idx) => {
                  const isCurrent = current === idx;
                  const isAnswered = answers[idx] !== undefined;
                  const isFlagged = Boolean(flaggedQuestions[idx]);
                  const btnClass = isCurrent
                    ? "palette-btn palette-btn--current"
                    : isAnswered
                    ? "palette-btn palette-btn--answered"
                    : "palette-btn";
                  return (
                    <button
                      key={idx}
                      type="button"
                      className={btnClass}
                      aria-label={`Question ${idx + 1}${isAnswered ? ", answered" : ""}${isFlagged ? ", flagged" : ""}`}
                      aria-current={isCurrent ? "step" : undefined}
                      onClick={() => setCurrent(idx)}
                    >
                      {idx + 1}
                      {isFlagged && <span className="palette-flag-dot" aria-hidden="true" />}
                    </button>
                  );
                })}
              </div>

              <div style={{ display: "flex", gap: "0.875rem", marginTop: "1rem", fontSize: "0.75rem", color: "var(--text-muted)", flexWrap: "wrap" }}>
                <span style={{ display: "inline-flex", alignItems: "center", gap: 5 }}>
                  <span style={{ width: 8, height: 8, borderRadius: "50%", background: "var(--primary)" }} /> Current
                </span>
                <span style={{ display: "inline-flex", alignItems: "center", gap: 5 }}>
                  <span style={{ width: 8, height: 8, borderRadius: "50%", background: "var(--success)" }} /> Answered
                </span>
                <span style={{ display: "inline-flex", alignItems: "center", gap: 5 }}>
                  <span style={{ width: 8, height: 8, borderRadius: "50%", background: "#d97706" }} /> Flagged
                </span>
              </div>
            </section>

            <Webcam
              onCapture={sendFrameToBackend}
              warningLevel={warning}
              intervalMs={1500}
              active={!submitted && !terminated}
            />
          </aside>
        </div>
      </main>
    </div>
  );
}