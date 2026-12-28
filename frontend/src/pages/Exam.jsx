import { useCallback, useEffect, useMemo, useRef, useState } from "react";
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
import { getToken, logoutUser, parseJwtPayload, setAuth } from "../utils/auth";
import { blockClipboard } from "../utils/clipboard";
import {
  addFullscreenListener,
  enterFullscreen,
  exitFullscreen,
  isFullscreen,
  isFullscreenSupported,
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
  DEVTOOLS_OPEN: "Developer tools activity detected and logged as an integrity violation.",
  RIGHT_CLICK_ATTEMPT: "Context menu is disabled during proctored exams.",
  TAB_SWITCH: "Tab switch detected. Remain on the exam screen at all times.",
  COPY_ATTEMPT: "Copying assessment content is disabled and has been logged.",
  PASTE_ATTEMPT: "Pasting content is disabled and has been logged.",
  CAMERA_DISCONNECTED: "Webcam disconnected or access revoked. Reconnect your camera immediately to continue.",
};

function getWarningTone(w) {
  if (
    w === "PHONE_DETECTED" ||
    w === "FINAL_WARNING" ||
    w === "IDENTITY_MISMATCH" ||
    w === "DEVTOOLS_OPEN" ||
    w === "CAMERA_DISCONNECTED"
  ) {
    return "alert--error";
  }
  return "alert--warning";
}

const SESSION_KEY = "secureexam_active_session";
const FULLSCREEN_POLL_MS = 2000;
const JWT_REFRESH_WINDOW_MS = 15 * 60 * 1000;
const JWT_REFRESH_CHECK_MS = 60 * 1000;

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
  const backup = useMemo(() => readSessionBackup(), []);

  const attemptId = location.state?.attemptId ?? backup?.attemptId ?? null;
  const examId = location.state?.examId ?? backup?.examId ?? "ai_exam_1";
  const initialExpiresAt = location.state?.expiresAt ?? backup?.expiresAt ?? null;
  const identityTracking = location.state?.identityTracking ?? backup?.identityTracking ?? null;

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
  const [loadErrorStatus, setLoadErrorStatus] = useState(null);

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
  const [cameraError, setCameraError] = useState("");

  const [fullscreenWarning, setFullscreenWarning] = useState(false);
  const [countdown, setCountdown] = useState(5);

  const fullscreenTimerRef = useRef(null);
  const countdownRef = useRef(5);
  const fullscreenWarningActiveRef = useRef(false);
  const fullscreenExitCountRef = useRef(0);
  const fullscreenDialogRef = useRef(null);
  const expiresAtRef = useRef(expiresAt);
  const answersRef = useRef(answers);
  const answersModifiedRef = useRef(false);
  const closedRef = useRef(false);
  const cameraDisconnectedLoggedRef = useRef(false);

  useEffect(() => {
    answersRef.current = answers;
  }, [answers]);

  useEffect(() => {
    expiresAtRef.current = expiresAt;
  }, [expiresAt]);

  // Persist session backup so refresh/crash keeps attempt context
  useEffect(() => {
    if (!attemptId || submitted || terminated) return;
    try {
      sessionStorage.setItem(
        SESSION_KEY,
        JSON.stringify({ attemptId, examId, expiresAt, identityTracking })
      );
    } catch {
      // Ignore storage quota / privacy mode errors
    }
  }, [attemptId, examId, expiresAt, identityTracking, submitted, terminated]);

  // Always re-hydrate latest server draft answers & server clock on mount
  // (location.state.draftAnswers survives F5 in history.state and may be stale)
  useEffect(() => {
    if (!attemptId) return;
    let cancelled = false;
    apiRequest("/attempts/active", {
      onUnauthorized: () => navigate("/", { replace: true }),
    })
      .then((res) => {
        if (cancelled) return;
        const active = res?.active_attempt;
        if (active && String(active.attempt_id) === String(attemptId)) {
          if (
            active.draft_answers &&
            typeof active.draft_answers === "object" &&
            Object.keys(active.draft_answers).length > 0
          ) {
            setAnswers((prev) =>
              answersModifiedRef.current
                ? { ...active.draft_answers, ...prev }
                : active.draft_answers
            );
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
  }, [attemptId, navigate]);

  // Keep JWT alive during long 2–4 hour exams by refreshing within 15 min of expiry
  useEffect(() => {
    if (!attemptId || submitted || terminated) return undefined;
    let cancelled = false;

    const maybeRefreshToken = async () => {
      const token = getToken();
      if (!token) return;
      const payload = parseJwtPayload(token);
      if (!payload || typeof payload.exp !== "number" || !Number.isFinite(payload.exp)) {
        return;
      }
      const remainingMs = payload.exp * 1000 - Date.now();
      if (remainingMs <= 0 || remainingMs > JWT_REFRESH_WINDOW_MS) return;

      try {
        const data = await apiRequest("/auth/refresh", {
          method: "POST",
          onUnauthorized: () => {
            if (!cancelled) navigate("/", { replace: true });
          },
        });
        if (!cancelled && data?.token && data?.user) {
          setAuth(data.token, data.user);
        }
      } catch {
        // Best-effort refresh; next interval tick will retry before expiry
      }
    };

    maybeRefreshToken();
    const refreshIntervalId = setInterval(maybeRefreshToken, JWT_REFRESH_CHECK_MS);
    return () => {
      cancelled = true;
      clearInterval(refreshIntervalId);
    };
  }, [attemptId, submitted, terminated, navigate]);

  // Debounced draft answer autosave (every 5s after changes)
  const draftTimerRef = useRef(null);
  useEffect(() => {
    if (!attemptId || submitted || terminated || loadingExam || loadError || questions.length === 0) {
      return undefined;
    }
    if (Object.keys(answers).length === 0) return undefined;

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
  }, [answers, attemptId, submitted, terminated, loadingExam, loadError, questions.length, navigate]);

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
    setLoadErrorStatus(null);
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
      const currentExpiresAt = expiresAtRef.current;
      if (currentExpiresAt) {
        const diff = Math.floor((new Date(currentExpiresAt).getTime() - Date.now()) / 1000);
        setTimerSeconds(Number.isFinite(diff) ? Math.max(0, diff) : serverDuration);
      } else {
        setTimerSeconds(serverDuration);
      }
    } catch (err) {
      const status = err?.status ?? null;
      setLoadErrorStatus(status);
      if (status === 403 || status === 404 || status === 409) {
        try {
          sessionStorage.removeItem(SESSION_KEY);
        } catch {
          // Ignore storage errors
        }
      }
      setLoadError(err.message || "Failed to load exam questions from the server.");
    } finally {
      setLoadingExam(false);
    }
  }, [attemptId, examId, navigate]);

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
      closedRef.current = true;
      clearFullscreenTimer();
      fullscreenWarningActiveRef.current = false;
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

  const handleServerClosure = useCallback(
    async (status, reason) => {
      if (status === "TERMINATED") {
        await handleTermination(reason);
        return;
      }
      closedRef.current = true;
      clearFullscreenTimer();
      fullscreenWarningActiveRef.current = false;
      setFullscreenWarning(false);
      try {
        sessionStorage.removeItem(SESSION_KEY);
      } catch {
        // Ignore storage errors
      }
      await exitFullscreen();
      setSubmissionResult({
        status,
        reason:
          reason ||
          (status === "FLAGGED"
            ? "This exam session was closed and flagged by a proctor."
            : "This exam session has already been closed."),
      });
      setSubmitted(true);
    },
    [clearFullscreenTimer, handleTermination]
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

        if (
          data?.status === "TERMINATED" ||
          data?.status === "FLAGGED" ||
          data?.status === "COMPLETED"
        ) {
          await handleServerClosure(data.status, data.termination_reason || data.reason);
          return;
        }
        if (data?.warning) {
          setWarning(data.warning);
        } else if (WARNING_MESSAGES[event]) {
          setWarning(event);
        }
      } catch (err) {
        console.error("Failed to log event:", err);
      }
    },
    [attemptId, handleServerClosure, navigate]
  );

  // Fullscreen enforcement: fullscreenchange + initial mount check + 2s safety interval (defeats F5 bypass)
  useEffect(() => {
    if (!attemptId || submitted || terminated || loadingExam || loadError || questions.length === 0) {
      return undefined;
    }

    const triggerFullscreenWarning = () => {
      if (closedRef.current || fullscreenWarningActiveRef.current) return;
      fullscreenWarningActiveRef.current = true;
      clearFullscreenTimer();
      countdownRef.current = 5;
      setFullscreenWarning(true);
      setCountdown(5);

      fullscreenTimerRef.current = setInterval(() => {
        if (closedRef.current || isFullscreen()) {
          clearFullscreenTimer();
          fullscreenWarningActiveRef.current = false;
          setFullscreenWarning(false);
          return;
        }

        const next = countdownRef.current - 1;
        if (next > 0) {
          countdownRef.current = next;
          setCountdown(next);
          return;
        }

        fullscreenExitCountRef.current += 1;
        const count = fullscreenExitCountRef.current;

        if (count === 1) {
          countdownRef.current = 5;
          setCountdown(5);
          logEvent("FULLSCREEN_EXIT_WARNING");
          return;
        }
        if (count === 2) {
          countdownRef.current = 5;
          setCountdown(5);
          logEvent("FULLSCREEN_EXIT_REPEAT");
          return;
        }

        clearFullscreenTimer();
        countdownRef.current = 0;
        setCountdown(0);
        (async () => {
          await logEvent("FULLSCREEN_TERMINATED");
          if (!closedRef.current) {
            await handleTermination("Exam terminated due to repeated fullscreen exits.");
          }
        })();
      }, 1000);
    };

    const resolveFullscreenWarning = () => {
      clearFullscreenTimer();
      fullscreenWarningActiveRef.current = false;
      setFullscreenWarning(false);
    };

    const enforceFullscreenState = () => {
      if (closedRef.current) return;
      if (!isFullscreen()) {
        triggerFullscreenWarning();
      } else {
        resolveFullscreenWarning();
      }
    };

    addFullscreenListener(enforceFullscreenState);

    let mountCheckId = null;
    let safetyIntervalId = null;
    if (isFullscreenSupported()) {
      mountCheckId = setTimeout(enforceFullscreenState, 0);
      safetyIntervalId = setInterval(enforceFullscreenState, FULLSCREEN_POLL_MS);
    }

    return () => {
      removeFullscreenListener(enforceFullscreenState);
      if (mountCheckId !== null) clearTimeout(mountCheckId);
      if (safetyIntervalId !== null) clearInterval(safetyIntervalId);
      clearFullscreenTimer();
      fullscreenWarningActiveRef.current = false;
    };
  }, [
    attemptId,
    submitted,
    terminated,
    loadingExam,
    loadError,
    questions.length,
    clearFullscreenTimer,
    logEvent,
    handleTermination,
  ]);

  // Tab switching, DevTools, PAGE_EXIT keepalive, clipboard, and right-click lockdown
  useEffect(() => {
    if (!attemptId || submitted || terminated || loadingExam || loadError || questions.length === 0) {
      return undefined;
    }
    const cleanupTab = startTabMonitoring(logEvent, {
      attemptId,
      isClosed: () => closedRef.current,
    });
    const cleanupClipboard = blockClipboard(logEvent);
    return () => {
      cleanupTab();
      cleanupClipboard();
    };
  }, [attemptId, submitted, terminated, loadingExam, loadError, questions.length, logEvent]);

  const handleCameraError = useCallback(
    (message) => {
      const msg = message || "";
      setCameraError(msg);
      if (!msg) {
        cameraDisconnectedLoggedRef.current = false;
        return;
      }
      if (!closedRef.current && !cameraDisconnectedLoggedRef.current) {
        cameraDisconnectedLoggedRef.current = true;
        setWarning("CAMERA_DISCONNECTED");
        logEvent("CAMERA_DISCONNECTED");
      }
    },
    [logEvent]
  );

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

        if (
          data?.status === "TERMINATED" ||
          data?.status === "FLAGGED" ||
          data?.status === "COMPLETED"
        ) {
          await handleServerClosure(data.status, data.termination_reason || data.reason);
          return;
        }

        if (data.warning === "FINAL_WARNING" || data.warning === "IDENTITY_MISMATCH") {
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
        } else if (data.warning) {
          setWarning(data.warning);
        } else if (!data.active_event && !data.phone_detected) {
          setWarning(null);
        }
      } catch (err) {
        // Ignore transient rate-limit or network blips without disrupting exam flow
        console.error("Frame analysis error:", err);
      }
    },
    [attemptId, handleServerClosure, navigate]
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

      closedRef.current = true;
      setConfirmOpen(false);
      fullscreenWarningActiveRef.current = false;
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

  const handleSignOut = async () => {
    await logoutUser();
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
          <p style={{ color: "var(--text-secondary)", fontSize: "0.9375rem", margin: "0 0 0.75rem" }}>
            {terminationReason || "Integrity threshold exceeded during the proctored session."}
          </p>
          <p style={{ color: "var(--text-muted)", fontSize: "0.8125rem", margin: "0 0 1.5rem" }}>
            This attempt has been locked and logged for administrator review. Contact your proctor if you believe this was an error.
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
    const finalStatus = submissionResult?.status || "COMPLETED";
    const isCleanCompletion = finalStatus === "COMPLETED";

    return (
      <main className="center-screen">
        <section className="card status-panel" aria-labelledby="submitted-title">
          <div
            className={`status-icon-circle ${isCleanCompletion ? "status-icon-circle--success" : ""}`}
            style={
              isCleanCompletion
                ? undefined
                : { background: "var(--warning-bg)", color: "var(--warning)" }
            }
          >
            {isCleanCompletion ? <CheckCircleIcon size={30} /> : <AlertTriangleIcon size={30} />}
          </div>
          <h1 id="submitted-title" style={{ fontSize: "1.5rem", margin: "0 0 0.5rem" }}>
            {finalStatus === "FLAGGED" ? "Session Flagged & Closed" : "Exam Submitted"}
          </h1>
          <p style={{ color: "var(--text-secondary)", fontSize: "0.9375rem", margin: "0 0 0.5rem" }}>
            {graded ? (
              <>
                Your responses for <strong>{examMeta?.title || "the assessment"}</strong> have been recorded and graded.
              </>
            ) : (
              <>
                Your session for <strong>{examMeta?.title || "the assessment"}</strong> has been closed by the server.
              </>
            )}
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
                <StatusBadge status={finalStatus} />
              </div>
            </div>
          </div>

          {submissionResult?.reason && (
            <p style={{ fontSize: "0.8125rem", color: "var(--text-muted)", margin: "0 0 1.5rem" }}>
              {submissionResult.reason}
            </p>
          )}

          <div style={{ display: "flex", gap: "0.75rem", justifyContent: "center", flexWrap: "wrap" }}>
            {isCleanCompletion && (
              <button
                type="button"
                className="btn btn--secondary"
                onClick={() => navigate("/face-verify", { replace: true })}
              >
                Back to Exam Selection
              </button>
            )}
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
              <div style={{ display: "flex", gap: "0.75rem", justifyContent: "center", flexWrap: "wrap" }}>
                <button
                  type="button"
                  className={`btn ${[403, 404, 409].includes(loadErrorStatus) ? "btn--secondary" : "btn--primary"}`}
                  onClick={loadQuestions}
                >
                  <RefreshIcon size={16} />
                  <span>Retry</span>
                </button>
                <button
                  type="button"
                  className={`btn ${[403, 404, 409].includes(loadErrorStatus) ? "btn--primary" : "btn--secondary"}`}
                  onClick={() => navigate("/face-verify", { replace: true })}
                >
                  <span>Back to Check-In</span>
                </button>
                <button type="button" className="btn btn--danger-outline" onClick={handleSignOut}>
                  <LogOutIcon size={16} />
                  <span>Sign Out</span>
                </button>
              </div>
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
        closedby="none"
        onCancel={(e) => e.preventDefault()}
        onClose={() => {
          if (fullscreenWarningActiveRef.current && !closedRef.current && !isFullscreen()) {
            fullscreenDialogRef.current?.showModal?.();
          }
        }}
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
              const entered = await enterFullscreen();
              if (entered || isFullscreen()) {
                clearFullscreenTimer();
                fullscreenWarningActiveRef.current = false;
                setFullscreenWarning(false);
              }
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
            expiresAt={expiresAt}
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
        {cameraError && (
          <div className="alert alert--error exam-banner" role="alert">
            <AlertTriangleIcon size={18} />
            <div>
              <strong>Webcam Disconnected: </strong>
              <span>{cameraError}</span>
            </div>
          </div>
        )}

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
                      onChange={() => {
                        answersModifiedRef.current = true;
                        setAnswers((prev) => ({ ...prev, [current]: idx }));
                      }}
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
              onCameraError={handleCameraError}
              warningLevel={warning}
              identityTracking={identityTracking}
              intervalMs={1500}
              active={!submitted && !terminated}
            />
          </aside>
        </div>
      </main>
    </div>
  );
}