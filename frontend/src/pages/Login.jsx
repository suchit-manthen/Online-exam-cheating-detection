import { useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { apiRequest } from "../config/api";
import { clearAuth, getToken, getUser, isTokenExpired, setAuth } from "../utils/auth";
import {
  AlertTriangleIcon,
  EyeIcon,
  EyeOffIcon,
  LockIcon,
  ShieldCheckIcon,
  SmartphoneIcon,
} from "../components/Icons";

export default function Login() {
  const navigate = useNavigate();
  const emailInputRef = useRef(null);
  const passwordInputRef = useRef(null);

  const [role, setRole] = useState("student");
  const [mode, setMode] = useState("login"); // "login" | "register"
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    document.title = mode === "register" ? "Create Account | SecureExam" : "Sign In | SecureExam";
  }, [mode]);

  // Redirect already authenticated non-expired sessions to their portal
  useEffect(() => {
    const token = getToken();
    const user = getUser();
    if (token && user) {
      if (isTokenExpired(token)) {
        clearAuth();
      } else {
        navigate(user.role === "admin" ? "/admin" : "/face-verify", { replace: true });
      }
    }
  }, [navigate]);

  const handleRoleChange = (nextRole) => {
    setRole(nextRole);
    setError("");
    if (nextRole === "admin") {
      setMode("login");
    }
  };

  const fillDemoCredentials = () => {
    if (import.meta.env.DEV || import.meta.env.VITE_SHOW_DEMO_CREDENTIALS === "true") {
      setError("");
      setMode("login");
      if (role === "admin") {
        setEmail("admin@example.com");
        setPassword("admin123");
      } else {
        setEmail("student@example.com");
        setPassword("exam123");
      }
    }
  };

  const handleSubmit = async (e) => {
    e.preventDefault();
    setError("");

    const trimmedEmail = email.trim();
    if (!trimmedEmail || !password) {
      setError("Please enter both your email address and password.");
      if (!trimmedEmail) {
        emailInputRef.current?.focus();
      } else {
        passwordInputRef.current?.focus();
      }
      return;
    }

    if (mode === "register" && password.length < 8) {
      setError("Password must be at least 8 characters long.");
      passwordInputRef.current?.focus();
      return;
    }

    setLoading(true);
    try {
      const endpoint = mode === "register" ? "/auth/register" : "/auth/login";
      const data = await apiRequest(endpoint, {
        method: "POST",
        auth: false,
        body: { email: trimmedEmail, password },
      });

      setAuth(data.token, data.user);
      navigate(data.user.role === "admin" ? "/admin" : "/face-verify", { replace: true });
    } catch (err) {
      setError(err.message || "Authentication failed. Please check your credentials.");
    } finally {
      setLoading(false);
    }
  };

  const passwordDescribedBy = [
    mode === "register" ? "password-hint" : null,
    error ? "auth-error" : null,
  ]
    .filter(Boolean)
    .join(" ") || undefined;

  return (
    <div className="auth-page">
      <main className="auth-shell">
        {/* LEFT: AUTHENTICATION FORM */}
        <section className="auth-form-pane" aria-labelledby="auth-heading">
          <div className="brand-link" style={{ pointerEvents: "none" }}>
            <span className="brand-mark">
              <ShieldCheckIcon size={18} />
            </span>
            <span>SecureExam</span>
          </div>

          <h1 id="auth-heading" className="auth-heading">
            {mode === "register" ? "Create student account" : "Sign in to portal"}
          </h1>
          <p className="auth-subtext">
            {role === "admin"
              ? "Access proctoring audit logs, live sessions, and attempt analytics."
              : mode === "register"
              ? "Register your student account to begin verified assessments."
              : "Verify your identity and enter your proctored exam workspace."}
          </p>

          {/* Role Switcher */}
          <div className="segmented-control" role="group" aria-label="Account portal type">
            <button
              type="button"
              className={`segmented-btn ${role === "student" ? "segmented-btn--active" : ""}`}
              aria-pressed={role === "student"}
              onClick={() => handleRoleChange("student")}
            >
              Student
            </button>
            <button
              type="button"
              className={`segmented-btn ${role === "admin" ? "segmented-btn--active" : ""}`}
              aria-pressed={role === "admin"}
              onClick={() => handleRoleChange("admin")}
            >
              Administrator
            </button>
          </div>

          <form onSubmit={handleSubmit} noValidate>
            <div className="form-field">
              <label htmlFor="auth-email" className="form-label">
                Email address
              </label>
              <input
                ref={emailInputRef}
                id="auth-email"
                name="email"
                type="email"
                className="form-input"
                placeholder={role === "admin" ? "admin@institution.edu" : "student@institution.edu"}
                value={email}
                onChange={(e) => {
                  setEmail(e.target.value);
                  if (error) setError("");
                }}
                autoComplete="username"
                autoCorrect="off"
                autoCapitalize="none"
                spellCheck={false}
                enterKeyHint="next"
                required
                aria-invalid={Boolean(error) || undefined}
                aria-describedby={error ? "auth-error" : undefined}
              />
            </div>

            <div className="form-field">
              <label htmlFor="auth-password" className="form-label">
                Password
              </label>
              {mode === "register" && (
                <span id="password-hint" className="form-hint">
                  Minimum 8 characters.
                </span>
              )}
              <div className="input-wrapper">
                <input
                  ref={passwordInputRef}
                  id="auth-password"
                  name="password"
                  type={showPassword ? "text" : "password"}
                  className="form-input form-input--with-action"
                  placeholder="Enter your password"
                  value={password}
                  onChange={(e) => {
                    setPassword(e.target.value);
                    if (error) setError("");
                  }}
                  autoComplete={mode === "register" ? "new-password" : "current-password"}
                  minLength={mode === "register" ? 8 : undefined}
                  aria-describedby={passwordDescribedBy}
                  enterKeyHint="done"
                  required
                  aria-invalid={Boolean(error) || undefined}
                />
                <button
                  type="button"
                  className="input-action-btn"
                  onClick={() => setShowPassword((prev) => !prev)}
                  aria-pressed={showPassword}
                  aria-label={showPassword ? "Hide password" : "Show password"}
                >
                  {showPassword ? <EyeOffIcon size={18} /> : <EyeIcon size={18} />}
                </button>
              </div>
            </div>

            {error && (
              <div id="auth-error" className="alert alert--error" role="alert" style={{ marginBottom: "1rem" }}>
                <AlertTriangleIcon size={17} />
                <span>{error}</span>
              </div>
            )}

            <button type="submit" className="btn btn--primary btn--lg btn--block" disabled={loading}>
              {loading ? (
                <>
                  <span className="spinner" aria-hidden="true" />
                  <span>{mode === "register" ? "Creating account..." : "Signing in..."}</span>
                </>
              ) : mode === "register" ? (
                "Create Student Account"
              ) : (
                "Sign In"
              )}
            </button>
          </form>

          {role === "student" && (
            <p style={{ marginTop: "1rem", marginBottom: 0, textAlign: "center", fontSize: "0.875rem", color: "var(--text-muted)" }}>
              {mode === "login" ? "New student? " : "Already have an account? "}
              <button
                type="button"
                className="link-btn"
                onClick={() => {
                  setMode(mode === "login" ? "register" : "login");
                  setError("");
                }}
              >
                {mode === "login" ? "Create an account" : "Sign in"}
              </button>
            </p>
          )}

          {(import.meta.env.DEV || import.meta.env.VITE_SHOW_DEMO_CREDENTIALS === "true") && (
            <div className="demo-box">
              <div>
                <strong style={{ color: "var(--text-primary)" }}>Demo {role}:</strong>{" "}
                <span className="mono">
                  {role === "admin" ? "admin@example.com" : "student@example.com"}
                </span>
              </div>
              <button type="button" className="btn btn--secondary btn--sm" onClick={fillDemoCredentials}>
                Use demo
              </button>
            </div>
          )}
        </section>

        {/* RIGHT: SYSTEM OVERVIEW */}
        <aside className="auth-info-pane" aria-label="Proctoring capabilities">
          <div>
            <h2 className="auth-info-title">Automated Academic Integrity</h2>
            <p className="auth-info-desc">
              Continuous computer-vision monitoring, identity verification, and browser lockdown with complete audit trails.
            </p>

            <ul className="feature-list">
              <li className="feature-item">
                <span className="feature-icon">
                  <SmartphoneIcon size={18} />
                </span>
                <div>
                  <h3 className="feature-title">Prohibited Device Detection</h3>
                  <p className="feature-desc">
                    Real-time YOLO detection identifies mobile phones and unauthorized devices in frame.
                  </p>
                </div>
              </li>

              <li className="feature-item">
                <span className="feature-icon">
                  <EyeIcon size={18} />
                </span>
                <div>
                  <h3 className="feature-title">Head Pose, Gaze & Identity</h3>
                  <p className="feature-desc">
                    Tracks presence, multiple faces, head turns, eye gaze, and continuous biometric identity matching.
                  </p>
                </div>
              </li>

              <li className="feature-item">
                <span className="feature-icon">
                  <LockIcon size={18} />
                </span>
                <div>
                  <h3 className="feature-title">Browser Lockdown & Audit Log</h3>
                  <p className="feature-desc">
                    Enforces fullscreen mode, blocks copy/paste, logs tab switches, and generates timestamped review reports.
                  </p>
                </div>
              </li>
            </ul>
          </div>

          <div style={{ fontSize: "0.75rem", color: "#94a3b8", borderTop: "1px solid rgba(255,255,255,0.1)", paddingTop: "1rem" }}>
            Server-side grading • JWT-authenticated API • Real-time risk scoring
          </div>
        </aside>
      </main>
    </div>
  );
}