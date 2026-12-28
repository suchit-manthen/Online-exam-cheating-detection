// utils/fullscreen.js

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
export const enterFullscreen = async () => {
  if (typeof document === "undefined") return false;
  if (isFullscreen()) return true;
  const element = document.documentElement;

  try {
    if (element?.requestFullscreen) {
      await element.requestFullscreen();
    } else if (element?.webkitRequestFullscreen) {
      await element.webkitRequestFullscreen();
    } else if (element?.mozRequestFullScreen) {
      await element.mozRequestFullScreen();
    } else if (element?.msRequestFullscreen) {
      await element.msRequestFullscreen();
    }
  } catch (err) {
    console.error("Fullscreen request failed:", err);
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
