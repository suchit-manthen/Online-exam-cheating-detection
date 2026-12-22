import { useEffect, useRef, useState } from "react";
import WebcamLib from "react-webcam";
import { AlertTriangleIcon } from "./Icons";

export default function Webcam({ onCapture, warningLevel, intervalMs = 1500, active = true }) {
  const webcamRef = useRef(null);
  const onCaptureRef = useRef(onCapture);
  const inFlightRef = useRef(false);
  const [cameraError, setCameraError] = useState("");

  useEffect(() => {
    onCaptureRef.current = onCapture;
  }, [onCapture]);

  useEffect(() => {
    if (!active || cameraError) return;

    const interval = setInterval(async () => {
      if (inFlightRef.current || !webcamRef.current) return;
      const imageSrc = webcamRef.current.getScreenshot();
      if (!imageSrc) return;

      inFlightRef.current = true;
      try {
        await onCaptureRef.current(imageSrc);
      } finally {
        inFlightRef.current = false;
      }
    }, intervalMs);

    return () => clearInterval(interval);
  }, [active, cameraError, intervalMs]);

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
        <span>AI Vision Active</span>
        <span className="mono">{Math.round(intervalMs / 1000 * 10) / 10}s cadence</span>
      </div>
    </section>
  );
}
