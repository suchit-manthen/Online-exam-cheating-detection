import { API_BASE } from "../config/api";
import { authHeaders } from "./auth";

const DEVTOOLS_THRESHOLD_PX = 160;
const DEVTOOLS_COOLDOWN_MS = 10000;
const DEVTOOLS_SHORTCUT_COOLDOWN_MS = 3000;
const DEVTOOLS_POLL_MS = 2000;
const PAGE_EXIT_DEDUP_MS = 2000;

function isDevtoolsShortcut(e) {
  const key = (e.key || "").toLowerCase();
  const code = e.code || "";
  const hasPrimaryMod = Boolean(e.ctrlKey || e.metaKey);

  if (e.key === "F12" || code === "F12" || e.keyCode === 123) return true;
  if (
    hasPrimaryMod &&
    e.shiftKey &&
    (key === "i" ||
      key === "j" ||
      key === "c" ||
      key === "k" ||
      code === "KeyI" ||
      code === "KeyJ" ||
      code === "KeyC" ||
      code === "KeyK")
  ) {
    return true;
  }
  if (
    e.metaKey &&
    e.altKey &&
    (key === "i" ||
      key === "j" ||
      key === "c" ||
      key === "k" ||
      key === "u" ||
      code === "KeyI" ||
      code === "KeyJ" ||
      code === "KeyC" ||
      code === "KeyK" ||
      code === "KeyU")
  ) {
    return true;
  }
  if (hasPrimaryMod && !e.shiftKey && !e.altKey && (key === "u" || code === "KeyU")) {
    return true;
  }
  return false;
}

function isLikelyMobileOrZoomed() {
  if (typeof window === "undefined") return true;
  if (window.matchMedia?.("(pointer: coarse)")?.matches) return true;
  if (window.screen?.width && window.screen.width < 768) return true;
  if (window.visualViewport && Math.abs(window.visualViewport.scale - 1) > 0.05) {
    return true;
  }
  return false;
}

export const startTabMonitoring = (logEvent, options = {}) => {
  const {
    attemptId = null,
    isClosed = null,
    apiBase = API_BASE,
    devtoolsThreshold = DEVTOOLS_THRESHOLD_PX,
    devtoolsCooldownMs = DEVTOOLS_COOLDOWN_MS,
  } = options;

  let lastDevtoolsLogAt = 0;
  let lastPageExitAt = 0;
  let resizeTimer = null;

  const isSessionClosed = () => Boolean(typeof isClosed === "function" && isClosed());

  const handleVisibilityChange = () => {
    if (isSessionClosed()) return;
    if (document.hidden) {
      logEvent("TAB_SWITCH");
    }
  };

  const handleBlur = () => {
    if (isSessionClosed()) return;
    logEvent("WINDOW_BLUR");
  };

  const handleKeyDown = (e) => {
    if (isSessionClosed()) return;
    if (isDevtoolsShortcut(e)) {
      e.preventDefault();
      e.stopPropagation();
      if (e.repeat) return;
      const now = Date.now();
      if (now - lastDevtoolsLogAt < DEVTOOLS_SHORTCUT_COOLDOWN_MS) return;
      lastDevtoolsLogAt = now;
      logEvent("DEVTOOLS_OPEN");
    }
  };

  const checkDevtoolsDimensions = () => {
    if (isSessionClosed() || isLikelyMobileOrZoomed()) return;

    const { outerWidth, innerWidth, outerHeight, innerHeight } = window;
    if (
      !Number.isFinite(outerWidth) ||
      !Number.isFinite(innerWidth) ||
      !Number.isFinite(outerHeight) ||
      !Number.isFinite(innerHeight) ||
      outerWidth <= 0 ||
      innerWidth <= 0 ||
      outerHeight <= 0 ||
      innerHeight <= 0
    ) {
      return;
    }

    const widthDiff = outerWidth - innerWidth;
    const heightDiff = outerHeight - innerHeight;
    const widthExceeded = widthDiff > devtoolsThreshold;
    const heightExceeded = heightDiff > devtoolsThreshold;

    if (!widthExceeded && !heightExceeded) return;

    // Guard against uniform desktop browser zoom shrinking both inner axes proportionally
    if (widthExceeded && heightExceeded) {
      const widthRatio = outerWidth / innerWidth;
      const heightRatio = outerHeight / innerHeight;
      if (Math.abs(widthRatio - heightRatio) < 0.25) {
        return;
      }
    }

    const now = Date.now();
    if (now - lastDevtoolsLogAt >= devtoolsCooldownMs) {
      lastDevtoolsLogAt = now;
      logEvent("DEVTOOLS_OPEN");
    }
  };

  const handleResize = () => {
    if (resizeTimer) clearTimeout(resizeTimer);
    resizeTimer = setTimeout(checkDevtoolsDimensions, 250);
  };

  const sendPageExit = () => {
    if (isSessionClosed()) return;
    const now = Date.now();
    if (now - lastPageExitAt < PAGE_EXIT_DEDUP_MS) return;
    lastPageExitAt = now;

    if (attemptId != null) {
      try {
        fetch(`${apiBase}/log-event`, {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            ...authHeaders(),
          },
          body: JSON.stringify({ event: "PAGE_EXIT", attempt_id: attemptId }),
          keepalive: true,
        }).catch(() => {});
      } catch {
        // Ignore unload network errors
      }
    } else {
      logEvent("PAGE_EXIT");
    }
  };

  document.addEventListener("visibilitychange", handleVisibilityChange);
  window.addEventListener("blur", handleBlur);
  window.addEventListener("keydown", handleKeyDown, true);
  window.addEventListener("resize", handleResize);
  window.addEventListener("pagehide", sendPageExit);
  window.addEventListener("beforeunload", sendPageExit);

  const devtoolsInterval = setInterval(checkDevtoolsDimensions, DEVTOOLS_POLL_MS);

  return () => {
    document.removeEventListener("visibilitychange", handleVisibilityChange);
    window.removeEventListener("blur", handleBlur);
    window.removeEventListener("keydown", handleKeyDown, true);
    window.removeEventListener("resize", handleResize);
    window.removeEventListener("pagehide", sendPageExit);
    window.removeEventListener("beforeunload", sendPageExit);
    clearInterval(devtoolsInterval);
    if (resizeTimer) clearTimeout(resizeTimer);
  };
};
