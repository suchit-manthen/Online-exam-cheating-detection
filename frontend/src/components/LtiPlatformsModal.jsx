import { useCallback, useEffect, useId, useRef, useState } from "react";
import { API_BASE, apiRequest } from "../config/api";
import { AlertTriangleIcon, CheckCircleIcon, PlusIcon, RefreshIcon, TrashIcon } from "./Icons";

function formatDateTime(iso) {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString(undefined, {
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

function getSyncBadgeClass(status) {
  if (status === "synced") return "badge--completed";
  if (status === "failed") return "badge--terminated";
  if (status === "pending") return "badge--flagged";
  return "badge--neutral";
}

export default function LtiPlatformsModal({ open, exams = [], onClose, onUnauthorized, inline = false }) {
  const dialogRef = useRef(null);
  const titleId = useId();
  const descId = useId();

  const [platforms, setPlatforms] = useState([]);
  const [launches, setLaunches] = useState([]);
  const [toolUrls, setToolUrls] = useState({
    login_url: `${API_BASE}/lti/login`,
    launch_url: `${API_BASE}/lti/launch`,
    jwks_url: `${API_BASE}/lti/jwks`,
  });

  const [loading, setLoading] = useState(false);
  const [creating, setCreating] = useState(false);
  const [deletingId, setDeletingId] = useState(null);
  const [syncingLaunchId, setSyncingLaunchId] = useState(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [copiedField, setCopiedField] = useState("");

  // Registration form fields
  const [name, setName] = useState("");
  const [issuer, setIssuer] = useState("");
  const [clientId, setClientId] = useState("");
  const [deploymentId, setDeploymentId] = useState("");
  const [authLoginUrl, setAuthLoginUrl] = useState("");
  const [authTokenUrl, setAuthTokenUrl] = useState("");
  const [jwksUrl, setJwksUrl] = useState("");
  const [defaultExamId, setDefaultExamId] = useState("");

  useEffect(() => {
    if (inline) return;
    const el = dialogRef.current;
    if (!el) return;
    if (open && !el.open) {
      el.showModal?.();
    } else if (!open && el.open) {
      el.close?.();
    }
  }, [open, inline]);

  const fetchLtiData = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const [platformsRes, launchesRes] = await Promise.all([
        apiRequest("/admin/lti/platforms", { onUnauthorized }),
        apiRequest("/admin/lti/launches", { onUnauthorized }),
      ]);
      setPlatforms(Array.isArray(platformsRes?.platforms) ? platformsRes.platforms : []);
      if (platformsRes?.tool_urls) {
        setToolUrls(platformsRes.tool_urls);
      }
      setLaunches(Array.isArray(launchesRes?.launches) ? launchesRes.launches : []);
    } catch (err) {
      setError(err.message || "Failed to load LTI 1.3 configuration.");
    } finally {
      setLoading(false);
    }
  }, [onUnauthorized]);

  useEffect(() => {
    if (open) {
      fetchLtiData();
    }
  }, [open, fetchLtiData]);

  const handleCopy = async (label, value) => {
    try {
      if (navigator.clipboard?.writeText) {
        await navigator.clipboard.writeText(value);
      }
      setCopiedField(label);
      setTimeout(() => {
        setCopiedField((prev) => (prev === label ? "" : prev));
      }, 2000);
    } catch {
      setError("Clipboard copy failed. Please copy the URL manually.");
    }
  };

  const handleCreatePlatform = async (e) => {
    e.preventDefault();
    setError("");
    setNotice("");

    if (
      !name.trim() ||
      !issuer.trim() ||
      !clientId.trim() ||
      !deploymentId.trim() ||
      !authLoginUrl.trim() ||
      !authTokenUrl.trim() ||
      !jwksUrl.trim()
    ) {
      setError("All platform fields except Default Exam ID are required.");
      return;
    }

    setCreating(true);
    try {
      await apiRequest("/admin/lti/platforms", {
        method: "POST",
        body: {
          name: name.trim(),
          issuer: issuer.trim(),
          client_id: clientId.trim(),
          deployment_id: deploymentId.trim(),
          auth_login_url: authLoginUrl.trim(),
          auth_token_url: authTokenUrl.trim(),
          jwks_url: jwksUrl.trim(),
          ...(defaultExamId.trim() ? { default_exam_id: defaultExamId.trim() } : {}),
        },
        onUnauthorized,
      });

      setNotice(`Registered LTI 1.3 platform "${name.trim()}".`);
      setName("");
      setIssuer("");
      setClientId("");
      setDeploymentId("");
      setAuthLoginUrl("");
      setAuthTokenUrl("");
      setJwksUrl("");
      setDefaultExamId("");
      await fetchLtiData();
    } catch (err) {
      setError(err.message || "Failed to register LTI 1.3 platform.");
    } finally {
      setCreating(false);
    }
  };

  const handleDeletePlatform = async (platform) => {
    setDeletingId(platform.id);
    setError("");
    setNotice("");
    try {
      await apiRequest(`/admin/lti/platforms/${platform.id}`, {
        method: "DELETE",
        onUnauthorized,
      });
      setNotice(`Deleted LTI platform "${platform.name}".`);
      await fetchLtiData();
    } catch (err) {
      setError(err.message || `Failed to delete platform "${platform.name}".`);
    } finally {
      setDeletingId(null);
    }
  };

  const handleRetrySync = async (launch) => {
    setSyncingLaunchId(launch.id);
    setError("");
    setNotice("");
    try {
      const res = await apiRequest(`/admin/lti/launches/${launch.id}/sync-grade`, {
        method: "POST",
        onUnauthorized,
      });
      const syncResult = res?.sync_result;
      if (syncResult?.status === "synced") {
        setNotice(`Grade synced back to LMS for launch #${launch.id}.`);
      } else {
        setError(syncResult?.error || `Grade sync failed for launch #${launch.id}.`);
      }
      await fetchLtiData();
    } catch (err) {
      setError(err.message || `Failed to retry grade sync for launch #${launch.id}.`);
    } finally {
      setSyncingLaunchId(null);
    }
  };

  const handleClose = () => {
    if (creating || deletingId !== null || syncingLaunchId !== null) return;
    onClose?.();
  };

  const innerContent = (
      <div className={inline ? "admin-inline-panel" : "modal-body"} style={inline ? undefined : { maxHeight: "78vh", overflowY: "auto", paddingBottom: "1.75rem" }}>
        <div className="modal-head-row" style={{ marginBottom: inline ? 0 : "0.75rem" }}>
          <div>
            <h2 id={titleId} className="modal-title" style={{ margin: 0 }}>
              LMS Integration (LTI 1.3)
            </h2>
            <p id={descId} className="modal-desc" style={{ margin: "0.25rem 0 0" }}>
              Configure Canvas, Moodle, or Blackboard LTI 1.3 platforms with OIDC login, RS256 JWKS
              verification, and Assignment &amp; Grade Services (AGS) grade passback.
            </p>
          </div>
          <div style={{ display: "inline-flex", alignItems: "center", gap: "0.5rem", flexShrink: 0 }}>
            <button
              type="button"
              className="btn btn--secondary btn--sm"
              onClick={fetchLtiData}
              disabled={loading}
            >
              <RefreshIcon size={14} />
              <span>{loading ? "Loading..." : "Refresh"}</span>
            </button>
            {!inline && (
              <button
                type="button"
                className="modal-close-btn"
                onClick={handleClose}
                aria-label="Close LTI integration dialog"
              >
                <svg width="16" height="16" viewBox="0 0 16 16" fill="none" aria-hidden="true">
                  <path d="M4 4l8 8M12 4l-8 8" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" />
                </svg>
              </button>
            )}
          </div>
        </div>

        {notice && (
          <div className="alert alert--success" role="status" style={{ marginBottom: "1rem" }}>
            <CheckCircleIcon size={16} />
            <span>{notice}</span>
          </div>
        )}

        {error && (
          <div className="alert alert--error" role="alert" style={{ marginBottom: "1rem" }}>
            <AlertTriangleIcon size={16} />
            <span>{error}</span>
          </div>
        )}

        {/* TOOL CONFIGURATION URLS */}
        <section className="card" style={{ padding: "1rem", marginBottom: "1rem" }}>
          <h3 style={{ fontSize: "0.95rem", margin: "0 0 0.5rem" }}>
            SecureExam Tool URLs (Paste into Your LMS)
          </h3>
          <div style={{ display: "grid", gap: "0.55rem" }}>
            {[
              { key: "login_url", label: "OIDC Login Initiation URL", value: toolUrls.login_url },
              { key: "launch_url", label: "Target Link / Redirect Launch URL", value: toolUrls.launch_url },
              { key: "jwks_url", label: "Public Tool JWKS URL", value: toolUrls.jwks_url },
            ].map((item) => (
              <div key={item.key}>
                <div style={{ fontSize: "0.75rem", fontWeight: 600, marginBottom: "0.2rem" }}>
                  {item.label}
                </div>
                <div style={{ display: "flex", gap: "0.5rem", alignItems: "center" }}>
                  <code
                    className="mono"
                    style={{
                      flex: 1,
                      padding: "0.4rem 0.65rem",
                      background: "var(--bg-subtle)",
                      border: "1px solid var(--border)",
                      borderRadius: "var(--radius-sm)",
                      fontSize: "0.78rem",
                      overflowX: "auto",
                    }}
                  >
                    {item.value}
                  </code>
                  <button
                    type="button"
                    className="btn btn--secondary btn--sm"
                    onClick={() => handleCopy(item.key, item.value)}
                  >
                    {copiedField === item.key ? "Copied!" : "Copy"}
                  </button>
                </div>
              </div>
            ))}
          </div>
        </section>

        {/* PLATFORM REGISTRATION FORM */}
        <form
          onSubmit={handleCreatePlatform}
          className="card"
          style={{ padding: "1rem", marginBottom: "1rem" }}
        >
          <h3 style={{ fontSize: "0.95rem", margin: "0 0 0.75rem" }}>
            Register LTI 1.3 Platform
          </h3>
          <div className="admin-form-grid-2">
            <div className="form-field" style={{ marginBlockEnd: 0 }}>
              <label htmlFor="lti-name" className="form-label">
                Platform Name
              </label>
              <input
                id="lti-name"
                type="text"
                className="form-input"
                placeholder="e.g. Canvas Production"
                value={name}
                onChange={(e) => setName(e.target.value)}
                required
              />
            </div>

            <div className="form-field" style={{ marginBlockEnd: 0 }}>
              <label htmlFor="lti-issuer" className="form-label">
                Issuer (iss)
              </label>
              <input
                id="lti-issuer"
                type="text"
                className="form-input mono"
                placeholder="https://canvas.instructure.com"
                value={issuer}
                onChange={(e) => setIssuer(e.target.value)}
                required
              />
            </div>

            <div className="form-field" style={{ marginBlockEnd: 0 }}>
              <label htmlFor="lti-client-id" className="form-label">
                Client ID
              </label>
              <input
                id="lti-client-id"
                type="text"
                className="form-input mono"
                placeholder="10000000000001"
                value={clientId}
                onChange={(e) => setClientId(e.target.value)}
                required
              />
            </div>

            <div className="form-field" style={{ marginBlockEnd: 0 }}>
              <label htmlFor="lti-deployment-id" className="form-label">
                Deployment ID
              </label>
              <input
                id="lti-deployment-id"
                type="text"
                className="form-input mono"
                placeholder="1:abc123"
                value={deploymentId}
                onChange={(e) => setDeploymentId(e.target.value)}
                required
              />
            </div>

            <div className="form-field" style={{ marginBlockEnd: 0 }}>
              <label htmlFor="lti-auth-login-url" className="form-label">
                OIDC Auth Login URL
              </label>
              <input
                id="lti-auth-login-url"
                type="url"
                className="form-input mono"
                placeholder="https://canvas.instructure.com/api/lti/authorize_redirect"
                value={authLoginUrl}
                onChange={(e) => setAuthLoginUrl(e.target.value)}
                required
              />
            </div>

            <div className="form-field" style={{ marginBlockEnd: 0 }}>
              <label htmlFor="lti-auth-token-url" className="form-label">
                OAuth2 Token URL
              </label>
              <input
                id="lti-auth-token-url"
                type="url"
                className="form-input mono"
                placeholder="https://canvas.instructure.com/login/oauth2/token"
                value={authTokenUrl}
                onChange={(e) => setAuthTokenUrl(e.target.value)}
                required
              />
            </div>

            <div className="form-field" style={{ marginBlockEnd: 0 }}>
              <label htmlFor="lti-jwks-url" className="form-label">
                Platform JWKS URL
              </label>
              <input
                id="lti-jwks-url"
                type="url"
                className="form-input mono"
                placeholder="https://canvas.instructure.com/api/lti/security/jwks"
                value={jwksUrl}
                onChange={(e) => setJwksUrl(e.target.value)}
                required
              />
            </div>

            <div className="form-field" style={{ marginBlockEnd: 0 }}>
              <label htmlFor="lti-default-exam" className="form-label">
                Default Exam ID (optional)
              </label>
              {exams.length > 0 ? (
                <select
                  id="lti-default-exam"
                  className="form-select mono"
                  value={defaultExamId}
                  onChange={(e) => setDefaultExamId(e.target.value)}
                >
                  <option value="">Default (ai_exam_1)</option>
                  {exams.map((ex) => (
                    <option key={ex.exam_id} value={ex.exam_id}>
                      {ex.title} ({ex.exam_id})
                    </option>
                  ))}
                </select>
              ) : (
                <input
                  id="lti-default-exam"
                  type="text"
                  className="form-input mono"
                  placeholder="ai_exam_1"
                  value={defaultExamId}
                  onChange={(e) => setDefaultExamId(e.target.value)}
                />
              )}
            </div>
          </div>

          <div style={{ marginTop: "0.875rem", display: "flex", justifyContent: "flex-end" }}>
            <button type="submit" className="btn btn--primary" disabled={creating}>
              <PlusIcon size={15} />
              <span>{creating ? "Registering..." : "Register Platform"}</span>
            </button>
          </div>
        </form>

        {/* REGISTERED PLATFORMS TABLE */}
        <section style={{ marginBottom: "1rem" }}>
          <h3 style={{ fontSize: "0.95rem", margin: "0 0 0.5rem" }}>
            Registered Platforms ({platforms.length})
          </h3>
          <div className="table-wrapper" tabIndex={0}>
            <table className="data-table">
              <thead>
                <tr>
                  <th scope="col">Platform</th>
                  <th scope="col">Issuer / Client ID</th>
                  <th scope="col">Deployment</th>
                  <th scope="col">Default Exam</th>
                  <th scope="col" className="cell-right">
                    Action
                  </th>
                </tr>
              </thead>
              <tbody>
                {platforms.length > 0 ? (
                  platforms.map((p) => (
                    <tr key={p.id}>
                      <td>
                        <div style={{ fontWeight: 600 }}>{p.name}</div>
                        <div style={{ fontSize: "0.75rem", color: "var(--text-muted)" }}>
                          {formatDateTime(p.created_at)}
                        </div>
                      </td>
                      <td className="mono" style={{ fontSize: "0.78rem", wordBreak: "break-all" }}>
                        <div>{p.issuer}</div>
                        <div style={{ color: "var(--text-muted)" }}>client: {p.client_id}</div>
                      </td>
                      <td className="mono" style={{ fontSize: "0.78rem" }}>
                        {p.deployment_id}
                      </td>
                      <td className="mono" style={{ fontSize: "0.78rem" }}>
                        {p.default_exam_id || "ai_exam_1"}
                      </td>
                      <td className="cell-right">
                        <button
                          type="button"
                          className="btn btn--danger btn--sm"
                          onClick={() => handleDeletePlatform(p)}
                          disabled={deletingId === p.id}
                        >
                          <TrashIcon size={13} />
                          <span>{deletingId === p.id ? "Deleting..." : "Delete"}</span>
                        </button>
                      </td>
                    </tr>
                  ))
                ) : (
                  <tr>
                    <td
                      colSpan={5}
                      style={{ textAlign: "center", padding: "1.25rem", color: "var(--text-muted)" }}
                    >
                      {loading ? "Loading LTI platforms..." : "No LTI 1.3 platforms registered yet."}
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        </section>

        {/* RECENT LTI LAUNCHES & GRADE SYNC TABLE */}
        <section>
          <h3 style={{ fontSize: "0.95rem", margin: "0 0 0.5rem" }}>
            Recent LTI Launches &amp; AGS Grade Sync ({launches.length})
          </h3>
          <div className="table-wrapper" tabIndex={0}>
            <table className="data-table">
              <thead>
                <tr>
                  <th scope="col">Learner / Role</th>
                  <th scope="col">Platform</th>
                  <th scope="col">Attempt / Exam</th>
                  <th scope="col">Grade Sync</th>
                  <th scope="col" className="cell-right">
                    Action
                  </th>
                </tr>
              </thead>
              <tbody>
                {launches.length > 0 ? (
                  launches.map((l) => (
                    <tr key={l.id}>
                      <td>
                        <div style={{ fontWeight: 600, fontSize: "0.85rem" }}>
                          {l.lms_user_email || l.lms_user_sub}
                        </div>
                        <div className="mono" style={{ fontSize: "0.74rem", color: "var(--text-muted)" }}>
                          sub: {l.lms_user_sub}
                        </div>
                      </td>
                      <td>
                        <div style={{ fontSize: "0.82rem" }}>{l.platform_name}</div>
                        <div style={{ fontSize: "0.72rem", color: "var(--text-muted)" }}>
                          {formatDateTime(l.created_at)}
                        </div>
                      </td>
                      <td className="mono" style={{ fontSize: "0.78rem" }}>
                        {l.attempt_id ? `#${l.attempt_id}` : "—"} {l.exam_id ? `(${l.exam_id})` : ""}
                        {l.earned_points !== null && l.max_points !== null && (
                          <div style={{ color: "var(--text-muted)" }}>
                            {l.earned_points}/{l.max_points} pts
                          </div>
                        )}
                      </td>
                      <td>
                        <span
                          className={`badge ${getSyncBadgeClass(l.grade_sync_status)}`}
                          title={l.grade_sync_error || ""}
                        >
                          {l.grade_sync_status}
                        </span>
                        {l.grade_sync_error && (
                          <div style={{ fontSize: "0.72rem", color: "var(--danger)", marginTop: "0.2rem" }}>
                            {l.grade_sync_error}
                          </div>
                        )}
                      </td>
                      <td className="cell-right">
                        {l.ags_lineitem_url && l.attempt_id ? (
                          <button
                            type="button"
                            className="btn btn--secondary btn--sm"
                            onClick={() => handleRetrySync(l)}
                            disabled={syncingLaunchId === l.id}
                          >
                            <RefreshIcon size={13} />
                            <span>{syncingLaunchId === l.id ? "Syncing..." : "Retry Sync"}</span>
                          </button>
                        ) : (
                          <span style={{ fontSize: "0.75rem", color: "var(--text-muted)" }}>No AGS</span>
                        )}
                      </td>
                    </tr>
                  ))
                ) : (
                  <tr>
                    <td
                      colSpan={5}
                      style={{ textAlign: "center", padding: "1.25rem", color: "var(--text-muted)" }}
                    >
                      {loading ? "Loading LTI launches..." : "No LTI launches recorded yet."}
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        </section>
      </div>
  );

  if (inline) {
    return innerContent;
  }

  return (
    <dialog
      ref={dialogRef}
      className="modal-dialog"
      style={{ maxWidth: "920px", width: "min(96vw, 920px)" }}
      aria-labelledby={titleId}
      aria-describedby={descId}
      onCancel={(e) => {
        e.preventDefault();
        handleClose();
      }}
    >
      {innerContent}
      <div className="modal-actions modal-sticky-footer">
        <button type="button" className="btn btn--secondary" onClick={handleClose}>
          Close
        </button>
      </div>
    </dialog>
  );
}
