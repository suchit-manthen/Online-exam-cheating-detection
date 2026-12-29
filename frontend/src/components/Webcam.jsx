import { useCallback, useEffect, useRef, useState } from "react";
import WebcamLib from "react-webcam";
import {
  classifyEdgeLandmarks,
  createEdgeFaceLandmarker,
  decideEdgeUploadMode,
} from "../utils/edgeVision";
import { AlertTriangleIcon, RefreshIcon } from "./Icons";

const CAMERA_DENIED_MESSAGE =
  "Camera access was denied or disconnected. Enable webcam permissions to continue.";
const CAMERA_DISCONNECTED_MESSAGE =
  "Camera stream was disconnected or revoked mid-exam. Reconnect your webcam immediately to continue.";

export default function Webcam({
  onCapture,
  onEdgeSignal,
  onCameraError,
  warningLevel,
  identityTracking,
  intervalMs = 1500,
  serverIntervalMs = 8000,
  active = true,
}) {
  const webcamRef = useRef(null);
  const onCaptureRef = useRef(onCapture);
  const onEdgeSignalRef = useRef(onEdgeSignal);
  const onCameraErrorRef = useRef(onCameraError);
  const attachedTracksRef = useRef({ tracks: [], handler: null });
  const inFlightRef = useRef(false);
  const lastServerSendRef = useRef(0);
  const cleanEdgeCyclesRef = useRef(0);
  const [cameraError, setCameraError] = useState("");
  const [cameraAttemptKey, setCameraAttemptKey] = useState(0);
  const [edgeStatus, setEdgeStatus] = useState("disabled");

  useEffect(() => {
    onCaptureRef.current = onCapture;
  }, [onCapture]);

  useEffect(() => {
    onEdgeSignalRef.current = onEdgeSignal;
  }, [onEdgeSignal]);

  useEffect(() => {
    onCameraErrorRef.current = onCameraError;
  }, [onCameraError]);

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
    return () => {
      detachTrackListeners();
    };
  }, [detachTrackListeners]);

  const handleUserMedia = useCallback(
    (stream) => {
      detachTrackListeners();
      setCameraError("");
      onCameraErrorRef.current?.(null);

      const tracks = stream?.getVideoTracks?.() || [];
      const handleTrackEnded = () => {
        setEdgeStatus("disabled");
        setCameraError(CAMERA_DISCONNECTED_MESSAGE);
        onCameraErrorRef.current?.(CAMERA_DISCONNECTED_MESSAGE);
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
    setEdgeStatus("disabled");
    setCameraError(CAMERA_DENIED_MESSAGE);
    onCameraErrorRef.current?.(CAMERA_DENIED_MESSAGE);
  }, [detachTrackListeners]);

  const handleReconnectCamera = () => {
    detachTrackListeners();
    setEdgeStatus("disabled");
    setCameraError("");
    onCameraErrorRef.current?.(null);
    setCameraAttemptKey((prev) => prev + 1);
  };

  // Progressive enhancement: load local FaceLandmarker only when VITE_ENABLE_EDGE_VISION=true
  useEffect(() => {
    if (!active || cameraError) return undefined;
    let cancelled = false;
    let landmarker = null;
    let edgeTimer = null;
    let lastTimestampMs = 0;

    createEdgeFaceLandmarker().then(({ landmarker: instance, status }) => {
      if (cancelled) {
        instance?.close?.();
        return;
      }

      setEdgeStatus(status || "disabled");
      if (status !== "active" || !instance) {
        instance?.close?.();
        return;
      }

      landmarker = instance;
      edgeTimer = setInterval(async () => {
        const video = webcamRef.current?.video;
        if (
          !video ||
          video.readyState < 2 ||
          video.videoWidth === 0 ||
          video.videoHeight === 0 ||
          !landmarker
        ) {
          return;
        }

        try {
          const nowPerf = performance.now();
          const ts = nowPerf > lastTimestampMs ? nowPerf : lastTimestampMs + 1;
          lastTimestampMs = ts;
          const result = landmarker.detectForVideo(video, ts);
          const signal = classifyEdgeLandmarks(result?.faceLandmarks || []);
          onEdgeSignalRef.current?.(signal);

          const now = Date.now();
          const cadenceDue = now - lastServerSendRef.current >= intervalMs;
          if ((!signal.anomaly && !cadenceDue) || inFlightRef.current) return;

          const { mode, nextCleanCycleCount } = decideEdgeUploadMode(
            signal,
            cleanEdgeCyclesRef.current,
            4
          );
          const edgeHint = {
            faces: typeof signal.faces === "number" ? signal.faces : 1,
            suspicious: Boolean(signal.anomaly),
          };

          let imageSrc = null;
          if (mode === "full") {
            imageSrc = webcamRef.current?.getScreenshot?.();
            if (!imageSrc) return;
          }

          cleanEdgeCyclesRef.current = nextCleanCycleCount;
          lastServerSendRef.current = now;
          inFlightRef.current = true;
          try {
            await onCaptureRef.current(imageSrc, { mode, edgeHint });
          } finally {
            inFlightRef.current = false;
          }
        } catch {
          // Ignore single-frame edge inference failures
        }
      }, 600);
    });

    return () => {
      cancelled = true;
      if (edgeTimer) clearInterval(edgeTimer);
      landmarker?.close?.();
      cleanEdgeCyclesRef.current = 0;
      setEdgeStatus("disabled");
    };
  }, [active, cameraError, intervalMs, serverIntervalMs]);

  const edgeActive = edgeStatus === "active" && active && !cameraError;

  // Default server-driven frame upload loop when edge vision is disabled/unavailable
  useEffect(() => {
    if (!active || cameraError || edgeActive) return undefined;

    const interval = setInterval(async () => {
      if (inFlightRef.current || !webcamRef.current) return;
      const imageSrc = webcamRef.current.getScreenshot();
      if (!imageSrc) return;

      lastServerSendRef.current = Date.now();
      inFlightRef.current = true;
      try {
        await onCaptureRef.current(imageSrc);
      } finally {
        inFlightRef.current = false;
      }
    }, intervalMs);

    return () => clearInterval(interval);
  }, [active, cameraError, edgeActive, intervalMs]);

  const isCritical =
    warningLevel === "FINAL_WARNING" ||
    warningLevel === "PHONE_DETECTED" ||
    warningLevel === "IDENTITY_MISMATCH";

  const statusText = cameraError
    ? "Camera unavailable"
    : isCritical
    ? "Critical alert"
    : warningLevel
    ? "Attention required"
    : "Monitoring active";

  const dotClass = cameraError || isCritical ? "live-dot live-dot--danger" : "live-dot";
  const effectiveCadence = edgeActive ? serverIntervalMs : intervalMs;
  const visionFooterLabel =
    edgeStatus === "active"
      ? "Edge + AI Vision Active"
      : edgeStatus === "unavailable"
      ? "AI Vision Active (Edge Unavailable)"
      : identityTracking === "unavailable_lite_mode"
      ? "Presence Proctoring (Lite Mode)"
      : "AI Vision Active";

  return (
    <section className="card proctor-cam-card" aria-label="Live proctoring camera">
      <div className="proctor-cam-header">
        <span style={{ display: "inline-flex", alignItems: "center", gap: 6 }}>
          <span className={dotClass} aria-hidden="true" />
          Live Proctoring
        </span>
        <span className={`badge ${cameraError || isCritical ? "badge--terminated" : warningLevel ? "badge--flagged" : "badge--completed"}`}>
          {statusText}
        </span>
      </div>

      <div className="proctor-cam-viewport">
        {cameraError ? (
          <div style={{ padding: "1rem", textAlign: "center", color: "var(--bg-surface)", fontSize: "0.8125rem" }} role="alert">
            <AlertTriangleIcon size={22} />
            <p style={{ margin: "0.5rem 0 0.75rem", color: "var(--border-strong)" }}>{cameraError}</p>
            <button
              type="button"
              className="btn btn--secondary btn--sm"
              onClick={handleReconnectCamera}
            >
              <RefreshIcon size={14} />
              <span>Reconnect Camera</span>
            </button>
          </div>
        ) : (
          <WebcamLib
            key={cameraAttemptKey}
            ref={webcamRef}
            audio={false}
            screenshotFormat="image/jpeg"
            screenshotQuality={0.7}
            videoConstraints={{ facingMode: "user", width: 480, height: 360 }}
            onUserMedia={handleUserMedia}
            onUserMediaError={handleUserMediaError}
            className="camera-video"
          />
        )}
      </div>

      <div className="proctor-cam-footer">
        <span>{visionFooterLabel}</span>
        <span className="mono">{Math.round((effectiveCadence / 1000) * 10) / 10}s cadence</span>
      </div>
    </section>
  );
}
