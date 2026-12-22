import { useEffect, useRef, useState } from "react";
import WebcamLib from "react-webcam";
import { classifyEdgeLandmarks, createEdgeFaceLandmarker } from "../utils/edgeVision";
import { AlertTriangleIcon } from "./Icons";

export default function Webcam({
  onCapture,
  onEdgeSignal,
  warningLevel,
  intervalMs = 1500,
  serverIntervalMs = 8000,
  active = true,
}) {
  const webcamRef = useRef(null);
  const onCaptureRef = useRef(onCapture);
  const onEdgeSignalRef = useRef(onEdgeSignal);
  const inFlightRef = useRef(false);
  const lastServerSendRef = useRef(0);
  const [cameraError, setCameraError] = useState("");
  const [edgeActive, setEdgeActive] = useState(false);

  useEffect(() => {
    onCaptureRef.current = onCapture;
  }, [onCapture]);

  useEffect(() => {
    onEdgeSignalRef.current = onEdgeSignal;
  }, [onEdgeSignal]);

  // Progressive enhancement: load local FaceLandmarker only when VITE_ENABLE_EDGE_VISION=true
  useEffect(() => {
    if (!active || cameraError) return undefined;
    let cancelled = false;
    let landmarker = null;
    let edgeTimer = null;

    createEdgeFaceLandmarker().then((instance) => {
      if (cancelled || !instance) {
        instance?.close?.();
        return;
      }
      landmarker = instance;
      setEdgeActive(true);

      edgeTimer = setInterval(async () => {
        const video = webcamRef.current?.video;
        if (!video || video.readyState < 2 || !landmarker) return;

        try {
          const result = landmarker.detectForVideo(video, performance.now());
          const signal = classifyEdgeLandmarks(result?.faceLandmarks || []);
          onEdgeSignalRef.current?.(signal);

          const now = Date.now();
          const shouldUpload = signal.anomaly || now - lastServerSendRef.current >= serverIntervalMs;
          if (!shouldUpload || inFlightRef.current) return;

          const imageSrc = webcamRef.current?.getScreenshot?.();
          if (!imageSrc) return;
          lastServerSendRef.current = now;
          inFlightRef.current = true;
          try {
            await onCaptureRef.current(imageSrc);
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
      setEdgeActive(false);
      if (edgeTimer) clearInterval(edgeTimer);
      landmarker?.close?.();
    };
  }, [active, cameraError, serverIntervalMs]);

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
          <div style={{ padding: "1rem", textAlign: "center", color: "#f8fafc", fontSize: "0.8125rem" }}>
            <AlertTriangleIcon size={22} />
            <p style={{ margin: "0.5rem 0 0", color: "#cbd5e1" }}>{cameraError}</p>
          </div>
        ) : (
          <WebcamLib
            ref={webcamRef}
            audio={false}
            screenshotFormat="image/jpeg"
            screenshotQuality={0.7}
            videoConstraints={{ facingMode: "user", width: 480, height: 360 }}
            onUserMedia={() => setCameraError("")}
            onUserMediaError={() =>
              setCameraError("Camera access was denied or disconnected. Enable webcam permissions to continue.")
            }
            className="camera-video"
          />
        )}
      </div>

      <div className="proctor-cam-footer">
        <span>{edgeActive ? "Edge + AI Vision Active" : "AI Vision Active"}</span>
        <span className="mono">{Math.round((effectiveCadence / 1000) * 10) / 10}s cadence</span>
      </div>
    </section>
  );
}
