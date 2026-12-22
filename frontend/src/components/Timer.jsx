import { useEffect, useRef, useState } from "react";
import { ClockIcon } from "./Icons";

function formatClock(totalSeconds) {
  const safe = Math.max(0, totalSeconds);
  const mins = Math.floor(safe / 60);
  const secs = safe % 60;
  return `${String(mins).padStart(2, "0")}:${String(secs).padStart(2, "0")}`;
}

export default function Timer({ durationSeconds = 1800, paused = false, onExpire }) {
  const [remaining, setRemaining] = useState(durationSeconds);
  const onExpireRef = useRef(onExpire);
  const expiredRef = useRef(false);

  useEffect(() => {
    onExpireRef.current = onExpire;
  }, [onExpire]);

  useEffect(() => {
    if (paused) return;

    const interval = setInterval(() => {
      setRemaining((prev) => {
        if (prev <= 1) {
          clearInterval(interval);
          if (!expiredRef.current) {
            expiredRef.current = true;
            onExpireRef.current?.();
          }
          return 0;
        }
        return prev - 1;
      });
    }, 1000);

    return () => clearInterval(interval);
  }, [paused]);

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
