import { useCallback, useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import Webcam from "react-webcam";
import AppHeader from "../components/AppHeader";
import {
  AlertTriangleIcon,
  CameraIcon,
  CheckCircleIcon,
  ClockIcon,
  RefreshIcon,
} from "../components/Icons";
import { apiRequest } from "../config/api";
import { enterFullscreen } from "../utils/fullscreen";

export default function FaceVerify() {
  const webcamRef = useRef(null);
  const initializedRef = useRef(false);
  const navigate = useNavigate();

  const [attemptId, setAttemptId] = useState(null);
  const [examMeta, setExamMeta] = useState(null);
  const [expiresAt, setExpiresAt] = useState(null);
  const [resumableAttempt, setResumableAttempt] = useState(null);
  const [error, setError] = useState("");
  const [cameraReady, setCameraReady] = useState(false);
  const [cameraError, setCameraError] = useState("");
  const [verifying, setVerifying] = useState(false);
  const [initializing, setInitializing] = useState(true);

  useEffect(() => {
    document.title = "Identity Verification | SecureExam";
  }, []);

  const initializeSession = useCallback(async () => {
    setInitializing(true);
    setError("");
    setResumableAttempt(null);
    try {
      // Check for an existing ONGOING attempt before creating a duplicate row
      const activeRes = await apiRequest("/attempts/active", {
        onUnauthorized: () => navigate("/", { replace: true }),
      });
      const active = activeRes?.active_attempt || null;

      if (active && active.face_registered) {
        setResumableAttempt(active);
        setAttemptId(active.attempt_id);
        setExamMeta(active.exam || null);
        setExpiresAt(active.expires_at || null);
        return;
      }

      if (active && !active.face_registered) {
        setAttemptId(active.attempt_id);
        setExamMeta(active.exam || null);
        setExpiresAt(active.expires_at || null);
        return;
      }

      const data = await apiRequest("/start-exam", {
        method: "POST",
        body: { exam_id: "ai_exam_1" },
        onUnauthorized: () => navigate("/", { replace: true }),
      });
      setAttemptId(data.attempt_id);
      setExamMeta(data.exam || null);
      setExpiresAt(data.expires_at || null);
    } catch (err) {
      setError(err.message || "Failed to initialize exam session.");
    } finally {
      setInitializing(false);
    }
  }, [navigate]);

  const handleResumeSession = async () => {
    if (!resumableAttempt) return;
    await enterFullscreen();
    navigate("/exam", {
      replace: true,
      state: {
        attemptId: resumableAttempt.attempt_id,
        examId: resumableAttempt.exam_id || "ai_exam_1",
        examMeta: resumableAttempt.exam || examMeta,
        expiresAt: resumableAttempt.expires_at || expiresAt,
        remainingSeconds: resumableAttempt.remaining_seconds,
        draftAnswers: resumableAttempt.draft_answers || {},
      },
    });
  };

  useEffect(() => {
    // Prevent duplicate /start-exam calls under React.StrictMode double-invocation
    if (initializedRef.current) return;
    initializedRef.current = true;
    initializeSession();
  }, [initializeSession]);

  const handleVerifyAndStart = async () => {
    if (!attemptId) {
      setError("Exam session is not initialized yet. Please retry initialization.");
      return;
    }
    if (!webcamRef.current || !cameraReady) {
      setError("Camera is not ready. Please allow webcam access and wait for the preview.");
      return;
    }

    const image = webcamRef.current.getScreenshot();
    if (!image) {
      setError("Unable to capture a frame from your webcam. Please try again.");
      return;
    }

    setVerifying(true);
    setError("");

    try {
      // Capture up to 3 quick frames for a stable multi-frame centroid (resilient to glasses glare)
      const frames = [image];
      for (let i = 0; i < 2; i += 1) {
        await new Promise((resolve) => setTimeout(resolve, 220));
        const extra = webcamRef.current?.getScreenshot?.();
        if (extra) frames.push(extra);
      }

      await apiRequest("/capture-face", {
        method: "POST",
        body: { attempt_id: attemptId, frame: frames[0], frames },
        onUnauthorized: () => navigate("/", { replace: true }),
      });

      // Enter fullscreen only after biometric verification succeeds
      await enterFullscreen();
      navigate("/exam", {
        replace: true,
        state: {
          attemptId,
          examId: examMeta?.exam_id || "ai_exam_1",
          examMeta,
          expiresAt,
        },
      });
    } catch (err) {
      setError(err.message || "Face verification failed. Center your face and try again.");
    } finally {
      setVerifying(false);
    }
  };

  const durationMinutes = examMeta?.duration_seconds ? Math.round(examMeta.duration_seconds / 60) : 30;

  return (
    <div className="page-shell">
      <a href="#verify-main" className="skip-link visually-hidden">
        Skip to verification
      </a>
      <AppHeader sectionLabel="Candidate Check-In" brandTo="/face-verify" />

      <main id="verify-main" className="container container--narrow" tabIndex={-1}>
        <div className="page-title-row">
          <div>
            <h1 className="page-title">Pre-Exam Identity Verification</h1>
            <p className="page-subtitle">
              Capture a clear reference photo before entering your proctored examination session.
            </p>
          </div>
          {attemptId && (
            <span className="badge badge--ongoing mono">Session #{attemptId}</span>
          )}
        </div>

        <div className="verify-grid">
          {/* LEFT: CAMERA CAPTURE CARD */}
          <section className="card" style={{ padding: "1.5rem" }} aria-label="Webcam verification">
            {resumableAttempt && (
              <div className="alert alert--info" role="status" style={{ marginBottom: "1rem", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: "0.75rem" }}>
                <span>
                  You have an active verified session (<strong>#{resumableAttempt.attempt_id}</strong>) with{" "}
                  <strong>{Object.keys(resumableAttempt.draft_answers || {}).length}</strong> saved answer(s).
                </span>
                <button type="button" className="btn btn--primary btn--sm" onClick={handleResumeSession}>
                  Resume Active Session
                </button>
              </div>
            )}
            <div className="camera-stage">
              {initializing ? (
                <div style={{ color: "#e2e8f0", display: "flex", alignItems: "center", gap: "0.625rem", fontSize: "0.9rem" }}>
                  <span className="spinner" aria-hidden="true" />
                  <span>Initializing secure exam session...</span>
                </div>
              ) : cameraError ? (
                <div style={{ padding: "1.5rem", textAlign: "center", color: "#f8fafc", maxWidth: 340 }}>
                  <AlertTriangleIcon size={28} />
                  <h2 style={{ fontSize: "1rem", margin: "0.75rem 0 0.375rem" }}>Camera Access Required</h2>
                  <p style={{ fontSize: "0.85rem", color: "#cbd5e1", margin: 0 }}>{cameraError}</p>
                </div>
              ) : (
                <>
                  <Webcam
                    ref={webcamRef}
                    audio={false}
                    screenshotFormat="image/jpeg"
                    screenshotQuality={0.85}
                    videoConstraints={{ facingMode: "user", width: 640, height: 480 }}
                    onUserMedia={() => {
                      setCameraReady(true);
                      setCameraError("");
                    }}
                    onUserMediaError={() => {
                      setCameraReady(false);
                      setCameraError(
                        "Please grant camera permission in your browser settings and refresh this page to continue."
                      );
                    }}
                    className="camera-video"
                  />
                  <div className="camera-guide-overlay" aria-hidden="true">
                    <div className="camera-face-oval" />
                  </div>
                  <div className="camera-live-pill">
                    <span className={cameraReady ? "live-dot" : "live-dot live-dot--danger"} />
                    {cameraReady ? "CAMERA READY" : "CONNECTING"}
                  </div>
                </>
              )}
            </div>

            {error && (
              <div className="alert alert--error" role="alert" style={{ marginTop: "1rem" }}>
                <AlertTriangleIcon size={18} />
                <span>{error}</span>
              </div>
            )}

            <div style={{ display: "flex", gap: "0.75rem", marginTop: "1.25rem", flexWrap: "wrap" }}>
              {!attemptId && !initializing ? (
                <button type="button" className="btn btn--secondary btn--lg btn--block" onClick={initializeSession}>
                  <RefreshIcon size={16} />
                  <span>Retry Session Initialization</span>
                </button>
              ) : (
                <button
                  type="button"
                  className="btn btn--primary btn--lg btn--block"
                  onClick={handleVerifyAndStart}
                  disabled={verifying || initializing || !cameraReady || Boolean(cameraError)}
                >
                  {verifying ? (
                    <>
                      <span className="spinner" aria-hidden="true" />
                      <span>Verifying Identity...</span>
                    </>
                  ) : (
                    <>
                      <CameraIcon size={18} />
                      <span>Verify Identity &amp; Start Exam</span>
                    </>
                  )}
                </button>
              )}
            </div>
          </section>

          {/* RIGHT: EXAM INFO & CHECKLIST */}
          <aside style={{ display: "flex", flexDirection: "column", gap: "1rem" }}>
            <section className="card" style={{ padding: "1.25rem" }}>
              <span className="badge badge--neutral" style={{ marginBottom: "0.75rem" }}>
                Scheduled Assessment
              </span>
              <h2 style={{ fontSize: "1.0625rem", margin: "0 0 0.375rem" }}>
                {examMeta?.title || "AI & Computer Science Fundamentals"}
              </h2>
              <p style={{ fontSize: "0.85rem", color: "var(--text-muted)", margin: "0 0 1rem" }}>
                {examMeta?.description ||
                  "Proctored multiple-choice assessment graded automatically on submission."}
              </p>

              <div style={{ display: "flex", gap: "1rem", fontSize: "0.8125rem", color: "var(--text-secondary)", flexWrap: "wrap" }}>
                <span style={{ display: "inline-flex", alignItems: "center", gap: 5 }}>
                  <ClockIcon size={15} />
                  {durationMinutes} minutes
                </span>
                <span>{examMeta?.question_count || 10} multiple-choice questions</span>
              </div>
            </section>

            <section className="card" style={{ padding: "1.25rem" }}>
              <h2 style={{ fontSize: "0.9375rem", margin: "0 0 0.875rem" }}>Pre-Flight Checklist</h2>
              <ul className="checklist">
                <li className="checklist-item">
                  <span style={{ color: cameraReady ? "var(--success)" : "var(--text-muted)", flexShrink: 0 }}>
                    <CheckCircleIcon size={17} />
                  </span>
                  <span>Position your face inside the oval guide with balanced front lighting (glasses are supported — tilt slightly if lenses reflect glare).</span>
                </li>
                <li className="checklist-item">
                  <span style={{ color: "var(--primary)", flexShrink: 0 }}>
                    <CheckCircleIcon size={17} />
                  </span>
                  <span>Ensure no other person or mobile phone is visible within the webcam frame.</span>
                </li>
                <li className="checklist-item">
                  <span style={{ color: "var(--primary)", flexShrink: 0 }}>
                    <CheckCircleIcon size={17} />
                  </span>
                  <span>Stay in fullscreen mode and avoid switching tabs or copying text during the exam.</span>
                </li>
              </ul>

              <p style={{ fontSize: "0.75rem", color: "var(--text-muted)", margin: "1rem 0 0", borderTop: "1px solid var(--border)", paddingTop: "0.75rem" }}>
                By starting this exam, you consent to automated AI proctoring and event logging for academic integrity review.
              </p>
            </section>
          </aside>
        </div>
      </main>
    </div>
  );
}