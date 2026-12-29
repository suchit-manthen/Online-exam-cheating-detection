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

const TOTAL_LIVENESS_FRAMES = 4;
const LIVENESS_FRAME_INTERVAL_MS = 300;
const DEMO_CAMERA_JPEG_DATA_URI =
  "data:image/jpeg;base64,/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAA0JCgsKCA0LCgsODg0PEyAVExISEyccHhcgLikxMC4pLSwzOko+MzZGNywtQFdBRkxOUlNSMj5aYVpQYEpRUk//2wBDAQ4ODhMREyYVFSZPNS01T09PT09PT09PT09PT09PT09PT09PT09PT09PT09PT09PT09PT09PT09PT09PT09PT0//wAARCAAQABADASIAAhEBAxEB/8QAHwAAAQUBAQEBAQEAAAAAAAAAAAECAwQFBgcICQoL/8QAtRAAAgEDAwIEAwUFBAQAAAF9AQIDAAQRBRIhMUEGE1FhByJxFDKBkaEII0KxwRVS0fAkM2JyggkKFhcYGRolJicoKSo0NTY3ODk6Q0RFRkdISUpTVFVWV1hZWmNkZWZnaGlqc3R1dnd4eXqDhIWGh4iJipKTlJWWl5iZmqKjpKWmp6ipqrKztLW2t7i5usLDxMXGx8jJytLT1NXW19jZ2uHi4+Tl5ufo6erx8vP09fb3+Pn6/8QAHwEAAwEBAQEBAQEBAQAAAAAAAAECAwQFBgcICQoL/8QAtREAAgECBAQDBAcFBAQAAQJ3AAECAxEEBSExBhJBUQdhcRMiMoEIFEKRobHBCSMzUvAVYnLRChYkNOEl8RcYGRomJygpKjU2Nzg5OkNERUZHSElKU1RVVldYWVpjZGVmZ2hpanN0dXZ3eHl6goOEhYaHiImKkpOUlZaXmJmaoqOkpaanqKmqsrO0tba3uLm6wsPExcbHyMnK0tPU1dbX2Nna4uPk5ebn6Onq8vP09fb3+Pn6/9oADAMBAAIRAxEAPwDz+iiigD//2Q==";

const LIVENESS_PROMPTS = [
  "Capturing liveness frames 1/4 — look directly at the camera...",
  "Capturing liveness frames 2/4 — blink or move slightly...",
  "Capturing liveness frames 3/4 — blink or move slightly...",
  "Capturing liveness frames 4/4 — hold steady...",
];

export default function FaceVerify() {
  const webcamRef = useRef(null);
  const initializedRef = useRef(false);
  const mountedRef = useRef(true);
  const attachedTracksRef = useRef({ tracks: [], handler: null });
  const navigate = useNavigate();

  const [availableExams, setAvailableExams] = useState([]);
  const [selectedExamId, setSelectedExamId] = useState("");
  const [attemptId, setAttemptId] = useState(null);
  const [examMeta, setExamMeta] = useState(null);
  const [expiresAt, setExpiresAt] = useState(null);
  const [resumableAttempt, setResumableAttempt] = useState(null);
  const [blockedExamIds, setBlockedExamIds] = useState({});

  const [error, setError] = useState("");
  const [infoNotice, setInfoNotice] = useState("");
  const [verifiedPendingContinue, setVerifiedPendingContinue] = useState(null);

  const [cameraReady, setCameraReady] = useState(false);
  const [cameraError, setCameraError] = useState("");
  const [cameraKey, setCameraKey] = useState(0);

  const [verifying, setVerifying] = useState(false);
  const [captureStatus, setCaptureStatus] = useState("");
  const [captureStep, setCaptureStep] = useState(0);
  const [initializing, setInitializing] = useState(true);
  const [biometricConsentAccepted, setBiometricConsentAccepted] = useState(true);

  useEffect(() => {
    document.title = "Identity Verification | SecureExam";
  }, []);

  const detachTrackListeners = useCallback(() => {
    const { tracks, handler } = attachedTracksRef.current;
    if (handler && Array.isArray(tracks)) {
      tracks.forEach((track) => {
        track.removeEventListener?.("ended", handler);
      });
    }
    attachedTracksRef.current = { tracks: [], handler: null };
  }, []);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      detachTrackListeners();
    };
  }, [detachTrackListeners]);

  const handleUserMedia = useCallback(
    (stream) => {
      detachTrackListeners();
      setCameraReady(true);
      setCameraError("");

      const tracks = stream?.getVideoTracks?.() || [];
      const handleTrackEnded = () => {
        setCameraReady(false);
        setCameraError(
          "Camera stream was disconnected. Reconnect your webcam and retry to complete verification."
        );
      };
      tracks.forEach((track) => {
        track.addEventListener?.("ended", handleTrackEnded);
        if (track.readyState === "ended") {
          handleTrackEnded();
        }
      });
      attachedTracksRef.current = { tracks, handler: handleTrackEnded };
    },
    [detachTrackListeners]
  );

  const handleUserMediaError = useCallback(() => {
    detachTrackListeners();
    setCameraReady(false);
    setCameraError(
      "Please grant camera permission in your browser settings and retry to continue."
    );
  }, [detachTrackListeners]);

  const handleRetryCamera = () => {
    detachTrackListeners();
    setCameraError("");
    setCameraReady(false);
    setCameraKey((prev) => prev + 1);
  };

  const initializeSession = useCallback(async ({ preserveError = false } = {}) => {
    setInitializing(true);
    if (!preserveError) {
      setError("");
      setBlockedExamIds({});
    }
    setInfoNotice("");
    setResumableAttempt(null);
    setVerifiedPendingContinue(null);

    try {
      const [activeRes, examsRes] = await Promise.all([
        apiRequest("/attempts/active", {
          onUnauthorized: () => navigate("/", { replace: true }),
        }),
        apiRequest("/exams", {
          onUnauthorized: () => navigate("/", { replace: true }),
        }),
      ]);

      if (!mountedRef.current) return;

      const exams = Array.isArray(examsRes?.exams) ? examsRes.exams : [];
      setAvailableExams(exams);

      const active = activeRes?.active_attempt || null;
      if (active) {
        const matchedExam =
          active.exam || exams.find((ex) => ex.exam_id === active.exam_id) || null;
        setAttemptId(active.attempt_id);
        setSelectedExamId(active.exam_id || matchedExam?.exam_id || "");
        setExamMeta(matchedExam);
        setExpiresAt(active.expires_at || null);

        if (active.face_registered) {
          setResumableAttempt(active);
        } else {
          setInfoNotice(
            `Continuing identity check-in for your active session (#${active.attempt_id}).`
          );
        }
        return;
      }

      // No active attempt: let the student choose an exam before creating an attempt
      setAttemptId(null);
      setExpiresAt(null);
      if (exams.length > 0) {
        setSelectedExamId((prev) =>
          exams.some((ex) => ex.exam_id === prev) ? prev : exams[0].exam_id
        );
        setExamMeta(exams[0]);
      } else {
        setSelectedExamId("");
        setExamMeta(null);
      }
    } catch (err) {
      if (!mountedRef.current) return;
      setError(err.message || "Failed to load available assessments.");
    } finally {
      if (mountedRef.current) {
        setInitializing(false);
      }
    }
  }, [navigate]);

  useEffect(() => {
    if (initializedRef.current) return;
    initializedRef.current = true;
    initializeSession();
  }, [initializeSession]);

  const selectedExam =
    availableExams.find((ex) => ex.exam_id === selectedExamId) || examMeta;

  const enterExamSession = useCallback(
    async (sessionState) => {
      await enterFullscreen();
      navigate("/exam", {
        replace: true,
        state: sessionState,
      });
    },
    [navigate]
  );

  const handleResumeSession = async () => {
    if (!resumableAttempt) return;
    await enterExamSession({
      attemptId: resumableAttempt.attempt_id,
      examId: resumableAttempt.exam_id || selectedExam?.exam_id || "",
      examMeta: resumableAttempt.exam || selectedExam,
      expiresAt: resumableAttempt.expires_at || expiresAt,
      remainingSeconds: resumableAttempt.remaining_seconds,
      draftAnswers: resumableAttempt.draft_answers || {},
    });
  };

  const handleVerifyAndStart = async () => {
    if (resumableAttempt) {
      setError("You already have a verified active session. Click Resume Active Session to continue.");
      return;
    }

    const targetExamId = selectedExamId || examMeta?.exam_id || "";
    if (!attemptId && !targetExamId) {
      setError("Please select an active exam before starting verification.");
      return;
    }
    if (!attemptId && blockedExamIds[targetExamId]) {
      setError(blockedExamIds[targetExamId]);
      return;
    }
    if (!webcamRef.current || !cameraReady || cameraError) {
      setError("Camera is not ready. Please allow webcam access and wait for the preview.");
      return;
    }

    setVerifying(true);
    setError("");
    setInfoNotice("");
    setVerifiedPendingContinue(null);
    setCaptureStep(0);

    try {
      let activeAttemptId = attemptId;
      let activeExamMeta = selectedExam;
      let activeExpiresAt = expiresAt;
      let activeExamId = targetExamId;

      // Create the exam attempt only after the student selects an exam and clicks Verify & Start
      if (!activeAttemptId) {
        setCaptureStatus("Initializing secure exam session...");
        const startData = await apiRequest("/start-exam", {
          method: "POST",
          body: { exam_id: targetExamId },
          onUnauthorized: () => navigate("/", { replace: true }),
        });

        if (!mountedRef.current) return;

        activeAttemptId = startData.attempt_id;
        activeExamMeta = startData.exam || selectedExam;
        activeExpiresAt = startData.expires_at || null;
        activeExamId = startData.exam?.exam_id || targetExamId;

        setAttemptId(activeAttemptId);
        setExamMeta(activeExamMeta);
        setExpiresAt(activeExpiresAt);
      }

      // Best-effort biometric consent audit record (never blocks verification flow)
      if (activeAttemptId) {
        try {
          await apiRequest(`/attempts/${encodeURIComponent(activeAttemptId)}/consent`, {
            method: "POST",
            body: {
              consent_version: "v1.0",
              accepted: Boolean(biometricConsentAccepted),
            },
          });
        } catch {
          // Non-blocking consent audit recording
        }
      }

      // Capture 4 spaced frames (~300ms apart) so backend anti-spoofing sees natural motion
      const frames = [];
      for (let i = 0; i < TOTAL_LIVENESS_FRAMES; i += 1) {
        if (!mountedRef.current) return;
        setCaptureStep(i + 1);
        setCaptureStatus(LIVENESS_PROMPTS[i]);
        if (i > 0) {
          await new Promise((resolve) => setTimeout(resolve, LIVENESS_FRAME_INTERVAL_MS));
          if (!mountedRef.current) return;
        }
        const shot = webcamRef.current?.getScreenshot?.();
        if (shot) {
          frames.push(shot);
        }
      }

      if (!mountedRef.current) return;

      if (frames.length < 2) {
        setError(
          "Unable to capture enough webcam frames for liveness verification. Ensure your camera feed is steady and unobstructed, then try again."
        );
        return;
      }

      setCaptureStatus("Verifying identity and liveness...");
      const verifyData = await apiRequest("/capture-face", {
        method: "POST",
        body: { attempt_id: activeAttemptId, frame: frames[0], frames },
        onUnauthorized: () => navigate("/", { replace: true }),
      });

      if (!mountedRef.current) return;

      if (
        verifyData?.liveness &&
        verifyData.liveness.passed === false &&
        verifyData.liveness.mode !== "single_frame" &&
        verifyData.liveness.mode !== "disabled"
      ) {
        setError(
          verifyData.liveness.reason ||
            "Liveness verification failed. Blink naturally or move your head slightly while frames are captured, then try again."
        );
        return;
      }

      const nextSessionState = {
        attemptId: activeAttemptId,
        examId: activeExamId,
        examMeta: activeExamMeta,
        expiresAt: activeExpiresAt,
        identityTracking: verifyData?.identity_tracking || "enabled",
      };

      if (verifyData?.identity_tracking === "unavailable_lite_mode") {
        const qualityNote = verifyData?.quality_hint ? ` ${verifyData.quality_hint}` : "";
        setInfoNotice(
          `Check-in complete (Lite Proctoring Mode): Neural biometric face matching is unavailable on this server. Presence detection, liveness check, and browser lockdown remain active.${qualityNote}`
        );
        setVerifiedPendingContinue(nextSessionState);
        return;
      }

      await enterExamSession(nextSessionState);
    } catch (err) {
      if (!mountedRef.current) return;
      const code = err?.code || err?.data?.error?.code;
      if (code === "LIVENESS_FAILED" || err?.data?.liveness?.passed === false) {
        const serverReason = err?.data?.liveness?.reason || err.message || "";
        const lowerReason = serverReason.toLowerCase();
        const alreadyHasHint =
          lowerReason.includes("blink") || lowerReason.includes("move your head");
        setError(
          serverReason
            ? alreadyHasHint
              ? serverReason
              : `${serverReason} Blink naturally or move your head slightly during capture, then retry.`
            : "Liveness check failed. Blink naturally or move your head slightly during capture, then retry."
        );
      } else if (code === "EXAM_LOCKED" || code === "ATTEMPT_LIMIT_REACHED") {
        const msg =
          err.message ||
          (code === "EXAM_LOCKED"
            ? "This exam is locked because a previous attempt was terminated. Contact an administrator or select another exam."
            : "Maximum attempt limit reached for this exam. Select another exam or contact an administrator.");
        if (targetExamId) {
          setBlockedExamIds((prev) => ({ ...prev, [targetExamId]: msg }));
        }
        setError(msg);
      } else if (err?.status === 409) {
        setError(err.message || "An active attempt already exists for this assessment.");
        await initializeSession({ preserveError: true });
      } else {
        setError(err.message || "Face verification failed. Center your face and try again.");
      }
    } finally {
      if (mountedRef.current) {
        setVerifying(false);
        setCaptureStatus("");
        setCaptureStep(0);
      }
    }
  };

  const handleDemoCameraContinue = async () => {
    if (resumableAttempt) {
      setError("You already have a verified active session. Click Resume Active Session to continue.");
      return;
    }

    const targetExamId = selectedExamId || examMeta?.exam_id || "";
    if (!attemptId && !targetExamId) {
      setError("Please select an active exam before starting verification.");
      return;
    }
    if (!attemptId && blockedExamIds[targetExamId]) {
      setError(blockedExamIds[targetExamId]);
      return;
    }

    setVerifying(true);
    setError("");
    setInfoNotice("");
    setVerifiedPendingContinue(null);
    setCaptureStep(0);

    try {
      let activeAttemptId = attemptId;
      let activeExamMeta = selectedExam;
      let activeExpiresAt = expiresAt;
      let activeExamId = targetExamId;

      if (!activeAttemptId) {
        setCaptureStatus("Initializing secure exam session...");
        const startData = await apiRequest("/start-exam", {
          method: "POST",
          body: { exam_id: targetExamId },
          onUnauthorized: () => navigate("/", { replace: true }),
        });

        if (!mountedRef.current) return;

        activeAttemptId = startData.attempt_id;
        activeExamMeta = startData.exam || selectedExam;
        activeExpiresAt = startData.expires_at || null;
        activeExamId = startData.exam?.exam_id || targetExamId;

        setAttemptId(activeAttemptId);
        setExamMeta(activeExamMeta);
        setExpiresAt(activeExpiresAt);
      }

      if (activeAttemptId) {
        try {
          await apiRequest(`/attempts/${encodeURIComponent(activeAttemptId)}/consent`, {
            method: "POST",
            body: {
              consent_version: "v1.0",
              accepted: Boolean(biometricConsentAccepted),
            },
          });
        } catch {
          // Non-blocking consent audit recording
        }
      }

      setCaptureStatus("Completing Demo Camera check-in...");
      const verifyData = await apiRequest("/capture-face", {
        method: "POST",
        body: {
          attempt_id: activeAttemptId,
          frame: DEMO_CAMERA_JPEG_DATA_URI,
          demo_camera: true,
        },
        onUnauthorized: () => navigate("/", { replace: true }),
      });

      if (!mountedRef.current) return;

      await enterExamSession({
        attemptId: activeAttemptId,
        examId: activeExamId,
        examMeta: activeExamMeta,
        expiresAt: activeExpiresAt,
        identityTracking: verifyData?.identity_tracking || "demo_camera",
      });
    } catch (err) {
      if (!mountedRef.current) return;
      const code = err?.code || err?.data?.error?.code;
      if (code === "DEMO_MODE_DISABLED") {
        setError("Demo camera fallback is disabled on this server. Please connect a webcam to continue.");
      } else if (code === "EXAM_LOCKED" || code === "ATTEMPT_LIMIT_REACHED") {
        const msg =
          err.message ||
          (code === "EXAM_LOCKED"
            ? "This exam is locked because a previous attempt was terminated. Contact an administrator or select another exam."
            : "Maximum attempt limit reached for this exam. Select another exam or contact an administrator.");
        if (targetExamId) {
          setBlockedExamIds((prev) => ({ ...prev, [targetExamId]: msg }));
        }
        setError(msg);
      } else if (err?.status === 409) {
        setError(err.message || "An active attempt already exists for this assessment.");
        await initializeSession({ preserveError: true });
      } else {
        setError(err.message || "Demo camera check-in failed. Please try again.");
      }
    } finally {
      if (mountedRef.current) {
        setVerifying(false);
        setCaptureStatus("");
        setCaptureStep(0);
      }
    }
  };

  const durationMinutes = selectedExam?.duration_seconds
    ? Math.round(selectedExam.duration_seconds / 60)
    : 30;
  const hasActiveInList = availableExams.some((ex) => ex.exam_id === selectedExamId);
  const displayedExams =
    attemptId && examMeta && !hasActiveInList
      ? [examMeta, ...availableExams]
      : availableExams;
  const hasSelectableExams = displayedExams.length > 0;
  const selectedExamBlockedReason =
    !attemptId && selectedExamId ? blockedExamIds[selectedExamId] || "" : "";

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
              {resumableAttempt
                ? "Your identity is verified for an active session. Resume directly into your assessment below."
                : "Select your assessment, review proctoring rules, and verify your face before entering lockdown."}
            </p>
          </div>
          {attemptId && (
            <span className="meta-tag mono">Session #{attemptId}</span>
          )}
        </div>

        <div className="verify-grid">
          {/* LEFT: CAMERA CAPTURE CARD */}
          <section className="card" style={{ padding: "1.375rem" }} aria-label="Webcam verification">
            {resumableAttempt && (
              <div
                className="alert alert--info"
                role="status"
                style={{
                  marginBottom: "1rem",
                  justifyContent: "space-between",
                  alignItems: "center",
                  flexWrap: "wrap",
                  gap: "0.75rem",
                }}
              >
                <span>
                  You have an active verified session (<strong>#{resumableAttempt.attempt_id}</strong>
                  {resumableAttempt.exam?.title ? ` — ${resumableAttempt.exam.title}` : ""}) with{" "}
                  <strong>{Object.keys(resumableAttempt.draft_answers || {}).length}</strong> saved answer(s).
                </span>
              </div>
            )}

            <div className="camera-stage">
              {initializing ? (
                <div style={{ color: "var(--console-ink)", display: "flex", alignItems: "center", gap: "0.625rem", fontSize: "0.9rem" }}>
                  <span className="spinner" aria-hidden="true" />
                  <span>Loading assessments and checking active sessions...</span>
                </div>
              ) : cameraError ? (
                <div style={{ padding: "1.5rem", textAlign: "center", color: "var(--bg-surface)", maxWidth: 340 }} role="alert">
                  <AlertTriangleIcon size={28} />
                  <h2 style={{ fontSize: "1rem", margin: "0.75rem 0 0.375rem" }}>Camera Access Required</h2>
                  <p style={{ fontSize: "0.85rem", color: "var(--border-strong)", margin: "0 0 1rem" }}>{cameraError}</p>
                  <button type="button" className="btn btn--secondary btn--sm" onClick={handleRetryCamera}>
                    <RefreshIcon size={14} />
                    <span>Retry Camera</span>
                  </button>
                </div>
              ) : (
                <>
                  <Webcam
                    key={cameraKey}
                    ref={webcamRef}
                    audio={false}
                    screenshotFormat="image/jpeg"
                    screenshotQuality={0.85}
                    videoConstraints={{ facingMode: "user", width: 640, height: 480 }}
                    onUserMedia={handleUserMedia}
                    onUserMediaError={handleUserMediaError}
                    className="camera-video"
                  />
                  <div className="camera-guide-overlay" aria-hidden="true">
                    <div
                      className={`camera-reticle ${
                        captureStep > 0
                          ? "camera-reticle--capturing"
                          : cameraReady
                          ? "camera-reticle--ready"
                          : ""
                      }`}
                    >
                      <span className="camera-reticle__corner camera-reticle__corner--tl" />
                      <span className="camera-reticle__corner camera-reticle__corner--tr" />
                      <span className="camera-reticle__corner camera-reticle__corner--bl" />
                      <span className="camera-reticle__corner camera-reticle__corner--br" />
                    </div>
                  </div>
                  <div className="camera-live-pill">
                    <span className={cameraReady ? "live-dot" : "live-dot live-dot--danger"} />
                    {cameraReady ? "CAMERA READY" : "CONNECTING"}
                  </div>
                </>
              )}
            </div>

            {captureStatus && (
              <div className="alert alert--info" role="status" aria-live="polite" style={{ marginTop: "1rem", alignItems: "center" }}>
                <span className="spinner" aria-hidden="true" />
                <div style={{ flex: 1 }}>
                  <div>{captureStatus}</div>
                  {captureStep > 0 && (
                    <div className="progress-track" style={{ marginTop: "0.5rem" }}>
                      <div
                        className="progress-fill"
                        style={{ width: `${Math.round((captureStep / TOTAL_LIVENESS_FRAMES) * 100)}%` }}
                      />
                    </div>
                  )}
                </div>
              </div>
            )}

            {infoNotice && (
              <div className="alert alert--warning" role="status" aria-live="polite" style={{ marginTop: "1rem" }}>
                <CheckCircleIcon size={18} />
                <span>{infoNotice}</span>
              </div>
            )}

            {error && (
              <div className="alert alert--error" role="alert" style={{ marginTop: "1rem" }}>
                <AlertTriangleIcon size={18} />
                <span>{error}</span>
              </div>
            )}

            <div style={{ display: "flex", gap: "0.75rem", marginTop: "1.25rem", flexWrap: "wrap" }}>
              {verifiedPendingContinue ? (
                <button
                  type="button"
                  className="btn btn--primary btn--lg btn--block"
                  onClick={() => enterExamSession(verifiedPendingContinue)}
                  autoFocus
                >
                  <CheckCircleIcon size={18} />
                  <span>Continue to Exam</span>
                </button>
              ) : resumableAttempt ? (
                <button
                  type="button"
                  className="btn btn--primary btn--lg btn--block"
                  onClick={handleResumeSession}
                >
                  <CheckCircleIcon size={18} />
                  <span>Resume Active Session</span>
                </button>
              ) : !hasSelectableExams && !attemptId && !initializing ? (
                <button type="button" className="btn btn--secondary btn--lg btn--block" onClick={() => initializeSession()}>
                  <RefreshIcon size={16} />
                  <span>Reload Assessments</span>
                </button>
              ) : (
                <>
                  <button
                    type="button"
                    className="btn btn--primary btn--lg btn--block"
                    onClick={handleVerifyAndStart}
                    disabled={
                      verifying ||
                      initializing ||
                      !cameraReady ||
                      Boolean(cameraError) ||
                      (!attemptId && !selectedExamId) ||
                      Boolean(selectedExamBlockedReason) ||
                      !biometricConsentAccepted
                    }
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

                  {!initializing && (hasSelectableExams || attemptId) && (
                    <button
                      type="button"
                      className="btn btn--secondary btn--block"
                      onClick={handleDemoCameraContinue}
                      disabled={
                        verifying ||
                        initializing ||
                        (!attemptId && !selectedExamId) ||
                        Boolean(selectedExamBlockedReason) ||
                        !biometricConsentAccepted
                      }
                      style={{ justifyContent: "center", paddingInline: "1rem" }}
                    >
                      {selectedExam?.title
                        ? `No webcam? Demo Camera (${selectedExam.title})`
                        : "No webcam? Continue with Demo Camera"}
                    </button>
                  )}
                </>
              )}
            </div>
          </section>

          {/* RIGHT: ASSESSMENT SELECTOR (ABOVE THE FOLD) & PROCTORING RULES */}
          <aside style={{ display: "flex", flexDirection: "column", gap: "1rem" }}>
            <section className="card" style={{ padding: "1.25rem" }} aria-label="Available assessments">
              {initializing ? (
                <div style={{ display: "grid", gap: "0.625rem" }} aria-busy="true">
                  <div className="skeleton-block" style={{ height: 18, width: "45%" }} />
                  <div className="skeleton-block" style={{ height: 74, width: "100%" }} />
                  <div className="skeleton-block" style={{ height: 74, width: "100%" }} />
                </div>
              ) : resumableAttempt ? (
                <div>
                  <div style={{ fontSize: "0.75rem", fontWeight: 700, textTransform: "uppercase", letterSpacing: "0.04em", color: "var(--text-muted)", marginBottom: "0.35rem" }}>
                    Active Assessment
                  </div>
                  <h2 style={{ fontSize: "1.0625rem", margin: "0 0 0.375rem" }}>
                    {selectedExam?.title || "Active Proctored Session"}
                  </h2>
                  {selectedExam?.description && (
                    <p style={{ fontSize: "0.85rem", color: "var(--text-muted)", margin: "0 0 0.75rem" }}>
                      {selectedExam.description}
                    </p>
                  )}
                  <div style={{ display: "flex", gap: "1rem", fontSize: "0.8125rem", color: "var(--text-secondary)", flexWrap: "wrap" }}>
                    <span style={{ display: "inline-flex", alignItems: "center", gap: 5 }}>
                      <ClockIcon size={15} />
                      {durationMinutes} minutes
                    </span>
                    <span>{selectedExam?.question_count ?? 0} questions</span>
                  </div>
                </div>
              ) : hasSelectableExams ? (
                <fieldset className="options-fieldset">
                  <legend className="form-label" style={{ marginBottom: "0.75rem", fontSize: "0.9375rem", color: "var(--text-primary)" }}>
                    {attemptId ? "Active Assessment" : "Choose Your Assessment"}
                  </legend>
                  <div style={{ display: "grid", gap: "0.625rem" }}>
                    {displayedExams.map((exam) => {
                      const isSelected = selectedExamId === exam.exam_id;
                      const inputId = `exam-choice-${exam.exam_id}`;
                      const mins = exam.duration_seconds ? Math.round(exam.duration_seconds / 60) : 30;
                      const isBlocked = !attemptId && Boolean(blockedExamIds[exam.exam_id]);
                      const isArchived = exam.is_active === false;

                      return (
                        <label
                          key={exam.exam_id}
                          htmlFor={inputId}
                          className={`exam-option-card ${isSelected ? "exam-option-card--selected" : ""}`}
                        >
                          <input
                            id={inputId}
                            type="radio"
                            name="selected-exam"
                            value={exam.exam_id}
                            checked={isSelected}
                            disabled={verifying || Boolean(attemptId)}
                            onChange={() => {
                              setSelectedExamId(exam.exam_id);
                              setExamMeta(exam);
                              setError(blockedExamIds[exam.exam_id] || "");
                            }}
                            className="visually-hidden"
                          />
                          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", gap: "0.5rem", width: "100%" }}>
                            <strong className="exam-option-title">{exam.title}</strong>
                            <div style={{ display: "flex", gap: "0.375rem", flexShrink: 0, flexWrap: "wrap", justifyContent: "flex-end" }}>
                              {isArchived && <span className="badge badge--flagged">Archived</span>}
                              {isBlocked && <span className="badge badge--terminated">Unavailable</span>}
                              {isSelected && <span className="meta-tag" style={{ color: "var(--primary)" }}>Selected</span>}
                            </div>
                          </div>
                          {exam.description && (
                            <p className="exam-option-desc">{exam.description}</p>
                          )}
                          <div className="exam-option-meta">
                            <span style={{ display: "inline-flex", alignItems: "center", gap: 4 }}>
                              <ClockIcon size={14} />
                              {mins} minutes
                            </span>
                            <span>{exam.question_count ?? 0} questions</span>
                          </div>
                        </label>
                      );
                    })}
                  </div>
                </fieldset>
              ) : (
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "1rem", flexWrap: "wrap" }}>
                  <div>
                    <strong style={{ color: "var(--text-primary)" }}>No active assessments available</strong>
                    <p style={{ margin: "0.25rem 0 0", fontSize: "0.85rem", color: "var(--text-muted)" }}>
                      Contact your administrator to publish an assessment, or refresh to check again.
                    </p>
                  </div>
                  <button type="button" className="btn btn--secondary btn--sm" onClick={() => initializeSession()}>
                    <RefreshIcon size={14} />
                    <span>Refresh Exams</span>
                  </button>
                </div>
              )}
            </section>

            <section className="card" style={{ padding: "1.25rem" }}>
              <h2 style={{ fontSize: "0.9375rem", margin: "0 0 0.875rem" }}>Pre-Flight Checklist</h2>
              <ul className="checklist">
                <li className="checklist-item">
                  <span style={{ color: cameraReady ? "var(--success)" : "var(--text-muted)", flexShrink: 0 }}>
                    <CheckCircleIcon size={17} />
                  </span>
                  <span>
                    Center your face inside the corner reticle with balanced front lighting and blink naturally during check-in.
                  </span>
                </li>
                <li className="checklist-item">
                  <span style={{ color: "var(--text-muted)", flexShrink: 0 }}>
                    <CheckCircleIcon size={17} />
                  </span>
                  <span>Ensure no other person or mobile phone is visible within the webcam frame.</span>
                </li>
                <li className="checklist-item">
                  <span style={{ color: "var(--text-muted)", flexShrink: 0 }}>
                    <CheckCircleIcon size={17} />
                  </span>
                  <span>Stay in fullscreen mode and avoid switching tabs, opening DevTools, right-clicking, or copying text.</span>
                </li>
              </ul>

              <div
                style={{
                  marginTop: "1rem",
                  borderTop: "1px solid var(--border)",
                  paddingTop: "0.75rem",
                  fontSize: "0.8rem",
                  color: "var(--text-secondary)",
                }}
              >
                <label
                  htmlFor="biometric-consent-checkbox"
                  style={{ display: "flex", alignItems: "flex-start", gap: "0.5rem", cursor: "pointer" }}
                >
                  <input
                    id="biometric-consent-checkbox"
                    type="checkbox"
                    checked={biometricConsentAccepted}
                    onChange={(e) => setBiometricConsentAccepted(e.target.checked)}
                    style={{ marginTop: 2, flexShrink: 0 }}
                  />
                  <span>
                    I consent to temporary biometric identity verification, automated AI proctoring,
                    and integrity event logging under the organization&apos;s data retention policy.
                  </span>
                </label>
                {!biometricConsentAccepted && (
                  <p style={{ margin: "0.4rem 0 0", color: "var(--warning)", fontSize: "0.75rem" }}>
                    Biometric consent is required to start online proctoring. Uncheck to opt out and
                    contact your exam administrator for an alternative in-person proctoring arrangement.
                  </p>
                )}
              </div>
            </section>
          </aside>
        </div>
      </main>
    </div>
  );
}