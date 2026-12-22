import { useEffect, useRef, useState } from "react";

function Timer({ duration = 45 * 60, onExpire }) {
  const [time, setTime] = useState(duration);
  const onExpireRef = useRef(onExpire);

  useEffect(() => {
    onExpireRef.current = onExpire;
  }, [onExpire]);

  useEffect(() => {
    const interval = setInterval(() => {
      setTime((prev) => {
        if (prev <= 1) {
          clearInterval(interval);
          if (onExpireRef.current) onExpireRef.current();
          return 0;
        }
        return prev - 1;
      });
    }, 1000);

    return () => clearInterval(interval);
  }, []);

  const mins = String(Math.floor(time / 60)).padStart(2, "0");
  const secs = String(time % 60).padStart(2, "0");
  const isLow = time <= 5 * 60;

  return (
    <span style={{ color: isLow ? "#dc2626" : "inherit" }}>
      ⏱️ Time Remaining: {mins}:{secs}
    </span>
  );
}

export default Timer;
