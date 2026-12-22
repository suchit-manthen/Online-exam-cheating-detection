export const startTabMonitoring = (logEvent) => {
  const handleVisibilityChange = () => {
    if (document.hidden) {
      logEvent("TAB_SWITCH");
    }
  };

  const handleBlur = () => {
    logEvent("WINDOW_BLUR");
  };

  document.addEventListener("visibilitychange", handleVisibilityChange);
  window.addEventListener("blur", handleBlur);

  return () => {
    document.removeEventListener("visibilitychange", handleVisibilityChange);
    window.removeEventListener("blur", handleBlur);
  };
};
