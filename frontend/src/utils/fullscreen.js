// utils/fullscreen.js

const FULLSCREEN_TIMEOUT_MS = 700;

// ---------------- CHECK FULLSCREEN SUPPORT ----------------
export const isFullscreenSupported = () => {
  if (typeof document === "undefined") return false;
  const element = document.documentElement;
  const hasRequestMethod = Boolean(
    element?.requestFullscreen ||
      element?.webkitRequestFullscreen ||
      element?.mozRequestFullScreen ||
      element?.msRequestFullscreen
  );
  if (!hasRequestMethod) return false;
  if (typeof document.fullscreenEnabled === "boolean") {
    return document.fullscreenEnabled;
  }
  return true;
};

// ---------------- CHECK FULLSCREEN STATE ----------------
export const isFullscreen = () => {
  if (typeof document === "undefined") return false;
  return !!(
    document.fullscreenElement ||
    document.webkitFullscreenElement ||
    document.mozFullScreenElement ||
    document.msFullscreenElement
  );
};

// ---------------- ENTER FULLSCREEN ----------------
// Races the browser request against a short timeout so an unsettled fullscreen
// promise (e.g., expired transient user activation or headless/webview policy)
// can never deadlock exam navigation.
export const enterFullscreen = async () => {
  if (typeof document === "undefined") return false;
  if (isFullscreen()) return true;
  const element = document.documentElement;

  let reqPromise = null;
  try {
    if (element?.requestFullscreen) {
      reqPromise = element.requestFullscreen();
    } else if (element?.webkitRequestFullscreen) {
      reqPromise = element.webkitRequestFullscreen();
    } else if (element?.mozRequestFullScreen) {
      reqPromise = element.mozRequestFullScreen();
    } else if (element?.msRequestFullscreen) {
      reqPromise = element.msRequestFullscreen();
    }
  } catch (err) {
    console.error("Fullscreen request failed:", err);
    return isFullscreen();
  }

  if (reqPromise && typeof reqPromise.then === "function") {
    let timerId = null;
    try {
      await Promise.race([
        reqPromise.catch((err) => {
          console.error("Fullscreen request failed:", err);
        }),
        new Promise((resolve) => {
          timerId = setTimeout(resolve, FULLSCREEN_TIMEOUT_MS);
        }),
      ]);
    } finally {
      if (timerId !== null) clearTimeout(timerId);
    }
  }

  return isFullscreen();
};

// ---------------- EXIT FULLSCREEN ----------------
export const exitFullscreen = async () => {
  if (typeof document === "undefined" || !isFullscreen()) return;

  try {
    if (document.exitFullscreen) {
      await document.exitFullscreen();
    } else if (document.webkitExitFullscreen) {
      await document.webkitExitFullscreen();
    } else if (document.mozCancelFullScreen) {
      await document.mozCancelFullScreen();
    } else if (document.msExitFullscreen) {
      await document.msExitFullscreen();
    }
  } catch (err) {
    console.error("Fullscreen exit failed:", err);
  }
};

// ---------------- LISTEN FOR FULLSCREEN CHANGE ----------------
export const addFullscreenListener = (callback) => {
  document.addEventListener("fullscreenchange", callback);
  document.addEventListener("webkitfullscreenchange", callback);
  document.addEventListener("mozfullscreenchange", callback);
  document.addEventListener("msfullscreenchange", callback);
};

export const removeFullscreenListener = (callback) => {
  document.removeEventListener("fullscreenchange", callback);
  document.removeEventListener("webkitfullscreenchange", callback);
  document.removeEventListener("mozfullscreenchange", callback);
  document.removeEventListener("msfullscreenchange", callback);
};
