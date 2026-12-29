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

function buildEmbedSnippet(apiBase) {
  return `<script src="${apiBase}/sdk/secureexam-proctor.js"></script>
<script>
  window.SecureExamProctor.start({
    apiBaseUrl: "${apiBase}",
    sessionToken: "<SESSION_TOKEN_FROM_POST_/api/v1/partner/sessions>",
    attemptId: 123,
    intervalMs: 1500,
    enableLockdown: true,
    onWarning: (evt) => console.warn("Proctor warning:", evt),
    onTerminated: (evt) => console.error("Session terminated:", evt),
    onStatus: (state) => console.log("Proctor state:", state)
  });
</script>`;
}

export default function PartnerIntegrationsModal({ open, onClose, onUnauthorized, inline = false }) {
  const dialogRef = useRef(null);
  const titleId = useId();
  const descId = useId();

  const [partners, setPartners] = useState([]);
  const [loading, setLoading] = useState(false);
  const [creating, setCreating] = useState(false);
  const [revokingId, setRevokingId] = useState(null);
  const [error, setError] = useState("");
  const [copiedField, setCopiedField] = useState("");

  // Create form state
  const [partnerName, setPartnerName] = useState("");
  const [webhookUrl, setWebhookUrl] = useState("");

  // One-time secret reveal immediately after partner creation
  const [createdCredentials, setCreatedCredentials] = useState(null);

  // Selected partner webhook delivery log
  const [selectedPartnerId, setSelectedPartnerId] = useState(null);
  const [deliveries, setDeliveries] = useState([]);
  const [loadingDeliveries, setLoadingDeliveries] = useState(false);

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

  const fetchPartners = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const data = await apiRequest("/admin/partners", {
        onUnauthorized,
      });
      setPartners(Array.isArray(data?.partners) ? data.partners : []);
    } catch (err) {
      setError(err.message || "Failed to load partner integrations.");
    } finally {
      setLoading(false);
    }
  }, [onUnauthorized]);

  const fetchDeliveries = useCallback(
    async (partnerId) => {
      setSelectedPartnerId(partnerId);
      setLoadingDeliveries(true);
      setError("");
      try {
        const data = await apiRequest(`/admin/partners/${partnerId}/deliveries`, {
          onUnauthorized,
        });
        setDeliveries(Array.isArray(data?.deliveries) ? data.deliveries : []);
      } catch (err) {
        setError(err.message || "Failed to load webhook deliveries.");
        setDeliveries([]);
      } finally {
        setLoadingDeliveries(false);
      }
    },
    [onUnauthorized]
  );

  useEffect(() => {
    if (open) {
      fetchPartners();
    }
  }, [open, fetchPartners]);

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
      setError("Clipboard copy failed. Please copy the value manually.");
    }
  };

  const handleCreatePartner = async (e) => {
    e.preventDefault();
    const cleanedName = partnerName.trim();
    if (!cleanedName) {
      setError("Partner name is required.");
      return;
    }
    setCreating(true);
    setError("");
    try {
      const res = await apiRequest("/admin/partners", {
        method: "POST",
        body: {
          name: cleanedName,
          ...(webhookUrl.trim() ? { webhook_url: webhookUrl.trim() } : {}),
        },
        onUnauthorized,
      });
      setCreatedCredentials({
        name: res?.partner?.name || cleanedName,
        api_key: res?.api_key || "",
        webhook_secret: res?.webhook_secret || "",
      });
      setPartnerName("");
      setWebhookUrl("");
      await fetchPartners();
    } catch (err) {
      setError(err.message || "Failed to create partner integration.");
    } finally {
      setCreating(false);
    }
  };

  const handleRevokePartner = async (partner) => {
    setRevokingId(partner.id);
    setError("");
    try {
      await apiRequest(`/admin/partners/${partner.id}`, {
        method: "DELETE",
        onUnauthorized,
      });
      await fetchPartners();
    } catch (err) {
      setError(err.message || `Failed to revoke partner "${partner.name}".`);
    } finally {
      setRevokingId(null);
    }
  };

  const handleClose = () => {
    if (creating || revokingId !== null) return;
    onClose?.();
  };

  const embedSnippet = buildEmbedSnippet(API_BASE);
  const selectedPartner = partners.find((p) => p.id === selectedPartnerId) || null;

  const innerContent = (
      <div className={inline ? "admin-inline-panel" : "modal-body"} style={inline ? undefined : { maxHeight: "78vh", overflowY: "auto", paddingBottom: "1.75rem" }}>
        <div className="modal-head-row" style={{ marginBottom: inline ? 0 : "0.75rem" }}>
          <div>
            <h2 id={titleId} className="modal-title" style={{ margin: 0 }}>
              Partner API, Webhooks &amp; Embeddable SDK
            </h2>
            <p id={descId} className="modal-desc" style={{ margin: "0.25rem 0 0" }}>
              Issue scoped partner API keys for external LMS/ATS platforms, configure HMAC-SHA256
              webhooks, and copy the browser proctoring SDK snippet.
            </p>
          </div>
          <div style={{ display: "inline-flex", alignItems: "center", gap: "0.5rem", flexShrink: 0 }}>
            <button
              type="button"
              className="btn btn--secondary btn--sm"
              onClick={fetchPartners}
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
                aria-label="Close partner integrations dialog"
              >
                <svg width="16" height="16" viewBox="0 0 16 16" fill="none" aria-hidden="true">
                  <path d="M4 4l8 8M12 4l-8 8" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" />
                </svg>
              </button>
            )}
          </div>
        </div>

        {error && (
          <div className="alert alert--error" role="alert" style={{ marginBottom: "1rem" }}>
            <AlertTriangleIcon size={16} />
            <span>{error}</span>
          </div>
        )}

        {/* ONE-TIME CREDENTIALS BANNER */}
        {createdCredentials && (
          <section
            className="card"
            style={{
              padding: "1rem",
              marginBottom: "1rem",
              background: "var(--success-bg)",
              borderColor: "var(--success-border)",
            }}
            aria-label="New partner credentials"
          >
            <div
              style={{
                display: "flex",
                alignItems: "center",
                justifyContent: "space-between",
                gap: "0.5rem",
                marginBottom: "0.5rem",
              }}
            >
              <strong style={{ color: "var(--success)", display: "inline-flex", alignItems: "center", gap: "0.4rem" }}>
                <CheckCircleIcon size={16} />
                Partner &ldquo;{createdCredentials.name}&rdquo; Created — Copy Secrets Now
              </strong>
              <button
                type="button"
                className="btn btn--secondary btn--sm"
                onClick={() => setCreatedCredentials(null)}
              >
                Dismiss
              </button>
            </div>
            <p style={{ fontSize: "0.8rem", color: "var(--text-secondary)", margin: "0 0 0.75rem" }}>
              The plaintext API key and webhook signing secret are shown only once. Store them in
              your partner&apos;s secret manager.
            </p>

            <div style={{ display: "grid", gap: "0.6rem" }}>
              <div>
                <div style={{ fontSize: "0.75rem", fontWeight: 600, marginBottom: "0.25rem" }}>
                  X-Partner-API-Key
                </div>
                <div style={{ display: "flex", gap: "0.5rem", alignItems: "center" }}>
                  <code
                    className="mono"
                    style={{
                      flex: 1,
                      padding: "0.45rem 0.65rem",
                      background: "var(--bg-surface)",
                      border: "1px solid var(--border)",
                      borderRadius: "var(--radius-sm)",
                      fontSize: "0.78rem",
                      overflowX: "auto",
                    }}
                  >
                    {createdCredentials.api_key}
                  </code>
                  <button
                    type="button"
                    className="btn btn--secondary btn--sm"
                    onClick={() => handleCopy("api_key", createdCredentials.api_key)}
                  >
                    {copiedField === "api_key" ? "Copied!" : "Copy Key"}
                  </button>
                </div>
              </div>

              <div>
                <div style={{ fontSize: "0.75rem", fontWeight: 600, marginBottom: "0.25rem" }}>
                  Webhook Signing Secret (HMAC-SHA256)
                </div>
                <div style={{ display: "flex", gap: "0.5rem", alignItems: "center" }}>
                  <code
                    className="mono"
                    style={{
                      flex: 1,
                      padding: "0.45rem 0.65rem",
                      background: "var(--bg-surface)",
                      border: "1px solid var(--border)",
                      borderRadius: "var(--radius-sm)",
                      fontSize: "0.78rem",
                      overflowX: "auto",
                    }}
                  >
                    {createdCredentials.webhook_secret}
                  </code>
                  <button
                    type="button"
                    className="btn btn--secondary btn--sm"
                    onClick={() => handleCopy("webhook_secret", createdCredentials.webhook_secret)}
                  >
                    {copiedField === "webhook_secret" ? "Copied!" : "Copy Secret"}
                  </button>
                </div>
              </div>
            </div>
          </section>
        )}

        {/* CREATE PARTNER FORM */}
        <form
          onSubmit={handleCreatePartner}
          className="card"
          style={{ padding: "1rem", marginBottom: "1rem" }}
        >
          <h3 style={{ fontSize: "0.95rem", margin: "0 0 0.75rem" }}>Create Partner API Key</h3>
          <div
            style={{
              display: "grid",
              gridTemplateColumns: "repeat(auto-fit, minmax(220px, 1fr))",
              gap: "0.75rem",
              alignItems: "end",
            }}
          >
            <div className="form-field" style={{ marginBlockEnd: 0 }}>
              <label htmlFor="partner-name-input" className="form-label">
                Partner Name
              </label>
              <input
                id="partner-name-input"
                type="text"
                className="form-input"
                placeholder="e.g. Acme LMS Production"
                value={partnerName}
                onChange={(e) => setPartnerName(e.target.value)}
                required
              />
            </div>

            <div className="form-field" style={{ marginBlockEnd: 0 }}>
              <label htmlFor="partner-webhook-input" className="form-label">
                Webhook URL (optional)
              </label>
              <input
                id="partner-webhook-input"
                type="url"
                className="form-input"
                placeholder="https://partner.example.com/webhooks/secureexam"
                value={webhookUrl}
                onChange={(e) => setWebhookUrl(e.target.value)}
              />
            </div>

            <button
              type="submit"
              className="btn btn--primary"
              disabled={creating}
            >
              <PlusIcon size={15} />
              <span>{creating ? "Creating..." : "Create Partner Key"}</span>
            </button>
          </div>
        </form>

        {/* PARTNERS TABLE */}
        <section style={{ marginBottom: "1rem" }}>
          <h3 style={{ fontSize: "0.95rem", margin: "0 0 0.5rem" }}>
            Configured Partners ({partners.length})
          </h3>
          <div className="table-wrapper" tabIndex={0}>
            <table className="data-table">
              <thead>
                <tr>
                  <th scope="col">Partner</th>
                  <th scope="col">Key Prefix</th>
                  <th scope="col">Webhook</th>
                  <th scope="col">Deliveries</th>
                  <th scope="col">Status</th>
                  <th scope="col" className="cell-right">
                    Actions
                  </th>
                </tr>
              </thead>
              <tbody>
                {partners.length > 0 ? (
                  partners.map((p) => (
                    <tr key={p.id}>
                      <td>
                        <div style={{ fontWeight: 600 }}>{p.name}</div>
                        <div style={{ fontSize: "0.75rem", color: "var(--text-muted)" }}>
                          {p.sessions_count || 0} session{p.sessions_count === 1 ? "" : "s"} •{" "}
                          {formatDateTime(p.created_at)}
                        </div>
                      </td>
                      <td className="mono" style={{ fontSize: "0.8rem" }}>
                        {p.api_key_prefix}...
                      </td>
                      <td style={{ fontSize: "0.8rem", maxWidth: "200px", wordBreak: "break-all" }}>
                        {p.webhook_url || <span style={{ color: "var(--text-muted)" }}>Not set</span>}
                      </td>
                      <td className="mono" style={{ fontSize: "0.8rem" }}>
                        <span style={{ color: "var(--success)" }}>{p.deliveries_delivered || 0} ok</span>
                        {" / "}
                        <span style={{ color: p.deliveries_failed ? "var(--danger)" : "var(--text-muted)" }}>
                          {p.deliveries_failed || 0} err
                        </span>
                      </td>
                      <td>
                        <span
                          className={`badge ${
                            p.is_active ? "badge--completed" : "badge--terminated"
                          }`}
                        >
                          {p.is_active ? "Active" : "Revoked"}
                        </span>
                      </td>
                      <td className="cell-right">
                        <div style={{ display: "inline-flex", gap: "0.375rem" }}>
                          <button
                            type="button"
                            className="btn btn--secondary btn--sm"
                            onClick={() => fetchDeliveries(p.id)}
                          >
                            Deliveries
                          </button>
                          {p.is_active && (
                            <button
                              type="button"
                              className="btn btn--danger btn--sm"
                              onClick={() => handleRevokePartner(p)}
                              disabled={revokingId === p.id}
                            >
                              <TrashIcon size={13} />
                              <span>{revokingId === p.id ? "Revoking..." : "Revoke"}</span>
                            </button>
                          )}
                        </div>
                      </td>
                    </tr>
                  ))
                ) : (
                  <tr>
                    <td
                      colSpan={6}
                      style={{ textAlign: "center", padding: "1.5rem", color: "var(--text-muted)" }}
                    >
                      {loading
                        ? "Loading partner integrations..."
                        : "No partner integrations configured yet."}
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        </section>

        {/* WEBHOOK DELIVERY LOG */}
        {selectedPartner && (
          <section className="card" style={{ padding: "1rem", marginBottom: "1rem" }}>
            <div
              style={{
                display: "flex",
                alignItems: "center",
                justifyContent: "space-between",
                gap: "0.5rem",
                marginBottom: "0.5rem",
              }}
            >
              <h3 style={{ fontSize: "0.95rem", margin: 0 }}>
                Webhook Deliveries — {selectedPartner.name}
              </h3>
              <button
                type="button"
                className="btn btn--secondary btn--sm"
                onClick={() => fetchDeliveries(selectedPartner.id)}
                disabled={loadingDeliveries}
              >
                {loadingDeliveries ? "Loading..." : "Reload"}
              </button>
            </div>
            {deliveries.length > 0 ? (
              <div className="table-wrapper" tabIndex={0}>
                <table className="data-table">
                  <thead>
                    <tr>
                      <th scope="col">Event</th>
                      <th scope="col">Attempt</th>
                      <th scope="col">Status</th>
                      <th scope="col">HTTP</th>
                      <th scope="col">Timestamp</th>
                    </tr>
                  </thead>
                  <tbody>
                    {deliveries.map((d) => (
                      <tr key={d.id}>
                        <td className="mono" style={{ fontSize: "0.8rem" }}>
                          {d.event_name}
                        </td>
                        <td className="mono">#{d.attempt_id ?? "—"}</td>
                        <td>
                          <span
                            className={`badge ${
                              d.status === "delivered"
                                ? "badge--completed"
                                : d.status === "failed"
                                ? "badge--terminated"
                                : "badge--flagged"
                            }`}
                            title={d.last_error || ""}
                          >
                            {d.status}
                          </span>
                          {d.last_error && (
                            <div style={{ fontSize: "0.72rem", color: "var(--danger)", marginTop: "0.2rem" }}>
                              {d.last_error}
                            </div>
                          )}
                        </td>
                        <td className="mono">{d.http_status ?? "—"}</td>
                        <td style={{ fontSize: "0.8rem" }}>{formatDateTime(d.created_at)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : (
              <p style={{ margin: 0, fontSize: "0.85rem", color: "var(--text-muted)" }}>
                {loadingDeliveries
                  ? "Loading webhook deliveries..."
                  : "No webhook deliveries recorded for this partner yet."}
              </p>
            )}
          </section>
        )}

        {/* EMBEDDABLE JS SDK SNIPPET */}
        <section className="card" style={{ padding: "1rem" }}>
          <div
            style={{
              display: "flex",
              alignItems: "center",
              justifyContent: "space-between",
              gap: "0.5rem",
              marginBottom: "0.5rem",
            }}
          >
            <div>
              <h3 style={{ fontSize: "0.95rem", margin: 0 }}>Embeddable Browser SDK Snippet</h3>
              <p style={{ margin: "0.15rem 0 0", fontSize: "0.78rem", color: "var(--text-muted)" }}>
                Drop this zero-dependency script into any third-party LMS or exam portal.
              </p>
            </div>
            <button
              type="button"
              className="btn btn--secondary btn--sm"
              onClick={() => handleCopy("snippet", embedSnippet)}
            >
              {copiedField === "snippet" ? "Copied!" : "Copy Snippet"}
            </button>
          </div>
          <pre
            className="mono"
            style={{
              margin: 0,
              padding: "0.75rem",
              borderRadius: "var(--radius-sm)",
              background: "var(--text-primary)",
              color: "var(--border)",
              fontSize: "0.76rem",
              overflowX: "auto",
              lineHeight: 1.5,
            }}
          >
            {embedSnippet}
          </pre>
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
      style={{ maxWidth: "880px", width: "min(96vw, 880px)" }}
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
