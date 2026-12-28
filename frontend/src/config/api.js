import { authHeaders, clearAuth } from "../utils/auth";

const rawBase = import.meta.env.VITE_API_URL || "http://127.0.0.1:5000";
export const API_BASE = rawBase.replace(/\/+$/, "");

export class ApiError extends Error {
  constructor(message, { status = 0, code = "REQUEST_FAILED", data = null } = {}) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.data = data;
  }
}

export function extractErrorMessage(data, fallback = "Something went wrong. Please try again.") {
  if (!data) return fallback;
  if (typeof data.error === "string") return data.error;
  if (data.error && typeof data.error.message === "string") return data.error.message;
  if (typeof data.message === "string") return data.message;
  return fallback;
}

export async function apiRequest(
  path,
  { method = "GET", body, auth = true, headers = {}, signal, keepalive = false, onUnauthorized } = {}
) {
  const reqHeaders = {
    ...(body !== undefined ? { "Content-Type": "application/json" } : {}),
    ...(auth ? authHeaders(headers) : headers),
  };

  let res;
  try {
    res = await fetch(`${API_BASE}${path}`, {
      method,
      headers: reqHeaders,
      body: body !== undefined ? JSON.stringify(body) : undefined,
      signal,
      ...(keepalive ? { keepalive: true } : {}),
    });
  } catch (err) {
    if (err.name === "AbortError") {
      throw err;
    }
    throw new ApiError("Unable to reach the server. Check your network connection or backend status.", {
      status: 0,
      code: "NETWORK_ERROR",
    });
  }

  let data = null;
  const contentType = res.headers.get("content-type") || "";
  if (contentType.includes("application/json")) {
    try {
      data = await res.json();
    } catch {
      data = null;
    }
  }

  if (res.status === 401 && auth) {
    clearAuth();
    if (typeof onUnauthorized === "function") {
      onUnauthorized();
    }
  }

  if (!res.ok) {
    const code = data?.error?.code || `HTTP_${res.status}`;
    const message = extractErrorMessage(data, `Request failed with status ${res.status}`);
    throw new ApiError(message, { status: res.status, code, data });
  }

  return data;
}
