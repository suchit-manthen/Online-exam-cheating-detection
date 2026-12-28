import { useEffect, useRef, useState } from "react";
import { ClockIcon } from "./Icons";

function formatClock(totalSeconds) {
  const safe = Math.max(0, totalSeconds);
  const mins = Math.floor(safe / 60);
  const secs = safe % 60;
  return `${String(mins).padStart(2, "0")}:${String(secs).padStart(2, "0")}`;
}

function parseExpiresAtMs(expiresAt) {
  if (!expiresAt) return null;
  const parsed = new Date(expiresAt).getTime();
  return Number.isFinite(parsed) ? parsed : null;
}

function computeRemainingSeconds(deadlineMs) {
  return Math.max(0, Math.floor((deadlineMs - Date.now()) / 1000));
}

export default function Timer({
  durationSeconds = 1800,
  expiresAt = null,
  paused = false,
  onExpire,
}) {
  const deadlineMs = parseExpiresAtMs(expiresAt);

  const initialRemaining =
    deadlineMs !== null
      ? computeRemainingSeconds(deadlineMs)
      : Math.max(0, Math.floor(durationSeconds));
  const [remaining, setRemaining] = useState(initialRemaining);
  const remainingRef = useRef(initialRemaining);
  const onExpireRef = useRef(onExpire);
  const expiredRef = useRef(false);

  useEffect(() => {
    onExpireRef.current = onExpire;
  }, [onExpire]);

  useEffect(() => {
    remainingRef.current = remaining;
  }, [remaining]);

  useEffect(() => {
    if (paused) return undefined;

    if (deadlineMs !== null) {
      let intervalId = null;

      const syncFromDeadline = () => {
        const next = computeRemainingSeconds(deadlineMs);
        remainingRef.current = next;
        setRemaining(next);
        if (next <= 0) {
          if (intervalId !== null) {
            clearInterval(intervalId);
            intervalId = null;
          }
          if (!expiredRef.current) {
            expiredRef.current = true;
            onExpireRef.current?.();
          }
        } else {
          expiredRef.current = false;
        }
      };

      const immediateId = setTimeout(syncFromDeadline, 0);
      intervalId = setInterval(syncFromDeadline, 1000);
      document.addEventListener("visibilitychange", syncFromDeadline);

      return () => {
        clearTimeout(immediateId);
        if (intervalId !== null) clearInterval(intervalId);
        document.removeEventListener("visibilitychange", syncFromDeadline);
      };
    }

    const interval = setInterval(() => {
      const next = remainingRef.current - 1;
      if (next <= 0) {
        remainingRef.current = 0;
        setRemaining(0);
        clearInterval(interval);
        if (!expiredRef.current) {
          expiredRef.current = true;
          onExpireRef.current?.();
        }
        return;
      }
      remainingRef.current = next;
      setRemaining(next);
    }, 1000);

    return () => clearInterval(interval);
  }, [deadlineMs, paused]);

  const isCritical = remaining <= 60;
  const isWarning = !isCritical && remaining <= 300;
  const chipClass = isCritical
    ? "timer-chip timer-chip--critical"
    : isWarning
    ? "timer-chip timer-chip--warning"
    : "timer-chip";

  return (
    <div className={chipClass} role="timer" aria-label={`Time remaining: ${formatClock(remaining)}`}>
      <ClockIcon size={16} />
      <span className="mono">{formatClock(remaining)}</span>
    </div>
  );
}
