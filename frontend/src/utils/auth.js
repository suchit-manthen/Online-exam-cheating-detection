const TOKEN_KEY = "proctor_jwt_token";
const USER_KEY = "proctor_user";
const SESSION_BACKUP_KEY = "secureexam_active_session";

const rawBase = import.meta.env.VITE_API_URL || "http://127.0.0.1:5000";
const AUTH_API_BASE = rawBase.replace(/\/+$/, "");

export const getToken = () => localStorage.getItem(TOKEN_KEY);

export const getUser = () => {
  try {
    const raw = localStorage.getItem(USER_KEY);
    return raw ? JSON.parse(raw) : null;
  } catch {
    return null;
  }
};

export const setAuth = (token, user) => {
  localStorage.setItem(TOKEN_KEY, token);
  localStorage.setItem(USER_KEY, JSON.stringify(user));
};

export const clearAuth = () => {
  localStorage.removeItem(TOKEN_KEY);
  localStorage.removeItem(USER_KEY);
  try {
    sessionStorage.removeItem(SESSION_BACKUP_KEY);
  } catch {
    // Ignore storage access errors
  }
};

export const parseJwtPayload = (token) => {
  if (!token || typeof token !== "string") return null;
  const parts = token.split(".");
  if (parts.length !== 3 || !parts[1]) return null;

  try {
    const base64 = parts[1].replace(/-/g, "+").replace(/_/g, "/");
    const padded = base64.padEnd(base64.length + ((4 - (base64.length % 4)) % 4), "=");
    const binary = atob(padded);
    const bytes = Uint8Array.from(binary, (char) => char.charCodeAt(0));
    const json =
      typeof TextDecoder !== "undefined" ? new TextDecoder().decode(bytes) : binary;
    const payload = JSON.parse(json);
    return payload && typeof payload === "object" ? payload : null;
  } catch {
    return null;
  }
};

export const isTokenExpired = (token) => {
  const payload = parseJwtPayload(token);
  if (!payload || typeof payload.exp !== "number" || !Number.isFinite(payload.exp)) {
    return true;
  }
  return Date.now() >= payload.exp * 1000;
};

export const authHeaders = (extra = {}) => {
  const token = getToken();
  return {
    ...extra,
    ...(token ? { Authorization: `Bearer ${token}` } : {}),
  };
};

export const logoutUser = async () => {
  const token = getToken();
  if (token && !isTokenExpired(token)) {
    const controller = typeof AbortController !== "undefined" ? new AbortController() : null;
    const timeoutId = controller ? setTimeout(() => controller.abort(), 2000) : null;
    try {
      await fetch(`${AUTH_API_BASE}/auth/logout`, {
        method: "POST",
        headers: { Authorization: `Bearer ${token}` },
        keepalive: true,
        ...(controller ? { signal: controller.signal } : {}),
      });
    } catch {
      // Best-effort revocation; always clear local credentials below
    } finally {
      if (timeoutId !== null) clearTimeout(timeoutId);
    }
  }
  clearAuth();
};
