import { useEffect, useRef, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import BrandLogo from "../components/BrandLogo";
import { AlertTriangleIcon } from "../components/Icons";
import { parseJwtPayload, setAuth } from "../utils/auth";

function resolveLtiLaunchFromHash() {
  const rawHash = window.location.hash || "";
  const hashQuery = rawHash.startsWith("#") ? rawHash.slice(1) : rawHash;
  const params = new URLSearchParams(hashQuery);

  const hashError = (params.get("error") || "").trim();
  if (hashError) {
    return { error: hashError, shouldClearHash: true };
  }

  const token = (params.get("token") || "").trim();
  if (!token) {
    return {
      error: "Missing LTI authentication token. Please launch the assessment again from your LMS.",
      shouldClearHash: false,
    };
  }

  const claims = parseJwtPayload(token);
  if (
    claims &&
    typeof claims.exp === "number" &&
    Number.isFinite(claims.exp) &&
    Date.now() >= claims.exp * 1000
  ) {
    return {
      error: "Your LTI launch token has expired. Please relaunch from your LMS.",
      shouldClearHash: true,
    };
  }

  const rawRole = (params.get("role") || claims?.role || "student").trim().toLowerCase();
  const normalizedRole =
    rawRole === "admin" || rawRole === "instructor" || rawRole === "administrator"
      ? "admin"
      : "student";

  const email = (params.get("email") || claims?.email || "").trim();
  const userId = claims?.sub ?? (email || "lti_user");

  return {
    error: "",
    shouldClearHash: true,
    token,
    user: {
      id: userId,
      email,
      role: normalizedRole,
    },
    targetPath: normalizedRole === "admin" ? "/admin" : "/face-verify",
  };
}

export default function LtiCallback() {
  const navigate = useNavigate();
  const handledRef = useRef(false);
  const [launchState] = useState(() => resolveLtiLaunchFromHash());

  useEffect(() => {
    document.title = "LMS Single Sign-On | SecureExam";
    if (handledRef.current) return;
    handledRef.current = true;

    if (launchState.error) {
      if (launchState.shouldClearHash) {
        window.history.replaceState(
          null,
          "",
          `${window.location.pathname}${window.location.search}`
        );
      }
      return;
    }

    setAuth(launchState.token, launchState.user);
    window.history.replaceState(
      null,
      "",
      `${window.location.pathname}${window.location.search}`
    );
    navigate(launchState.targetPath, { replace: true });
  }, [launchState, navigate]);

  return (
    <div className="auth-page">
      <main className="card auth-single-card">
        <div style={{ marginBottom: "1.25rem" }}>
          <BrandLogo to="/" />
        </div>

        {launchState.error ? (
          <div>
            <h1 className="page-title" style={{ fontSize: "1.35rem", margin: "0 0 0.75rem" }}>
              LMS Launch Failed
            </h1>
            <div className="alert alert--error" role="alert" style={{ marginBottom: "1.25rem" }}>
              <AlertTriangleIcon size={17} />
              <span>{launchState.error}</span>
            </div>
            <div style={{ display: "grid", gap: "0.625rem" }}>
              <Link to="/login" className="btn btn--primary btn--block">
                Go to Sign In
              </Link>
              <Link to="/" className="btn btn--secondary btn--block">
                Return to SecureExam Home
              </Link>
            </div>
          </div>
        ) : (
          <div style={{ display: "flex", alignItems: "center", gap: "0.75rem" }} role="status">
            <span className="spinner" aria-hidden="true" />
            <span>Completing LMS single sign-on...</span>
          </div>
        )}
      </main>
    </div>
  );
}
