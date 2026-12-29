import { useCallback, useEffect, useId, useRef, useState } from "react";
import { apiRequest } from "../config/api";
import {
  AlertTriangleIcon,
  CheckCircleIcon,
  EditIcon,
  PlusIcon,
  RefreshIcon,
  ShieldCheckIcon,
  TrashIcon,
} from "./Icons";

const PROFILE_OPTIONS = ["relaxed", "balanced", "strict"];

function createDefaultOrgForm() {
  return {
    slug: "",
    name: "",
    brand_color: "#1d4ed8",
    logo_url: "",
    proctoring_profile: "balanced",
    retention_days: 30,
    require_biometric_consent: true,
  };
}

export default function OrgGovernanceModal({ open, onClose, onUnauthorized, inline = false }) {
  const dialogRef = useRef(null);
  const titleId = useId();
  const descId = useId();

  const [orgs, setOrgs] = useState([]);
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [editingOrgId, setEditingOrgId] = useState(null);
  const [orgForm, setOrgForm] = useState(createDefaultOrgForm);

  // Privacy Retention Purge state
  const [purgeRetentionDays, setPurgeRetentionDays] = useState(30);
  const [purgeOrgId, setPurgeOrgId] = useState("");
  const [purging, setPurging] = useState(false);
  const [purgeResult, setPurgeResult] = useState(null);

  const [error, setError] = useState("");
  const [forbidden, setForbidden] = useState(false);
  const [notice, setNotice] = useState("");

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

  const fetchOrganizations = useCallback(async () => {
    setLoading(true);
    setError("");
    setForbidden(false);
    try {
      const data = await apiRequest("/admin/organizations", { onUnauthorized });
      setOrgs(Array.isArray(data?.organizations) ? data.organizations : []);
    } catch (err) {
      if (err?.status === 403) setForbidden(true);
      setError(err.message || "Failed to load organizations.");
    } finally {
      setLoading(false);
    }
  }, [onUnauthorized]);

  useEffect(() => {
    if (open) {
      fetchOrganizations();
    }
  }, [open, fetchOrganizations]);

  const resetOrgForm = () => {
    setEditingOrgId(null);
    setOrgForm(createDefaultOrgForm());
  };

  const handleEditOrg = (org) => {
    setEditingOrgId(org.id);
    setOrgForm({
      slug: org.slug || "",
      name: org.name || "",
      brand_color: org.brand_color || "#2563eb",
      logo_url: org.logo_url || "",
      proctoring_profile: org.proctoring_profile || "balanced",
      retention_days: org.retention_days ?? 30,
      require_biometric_consent: Boolean(org.require_biometric_consent),
    });
    setError("");
    setNotice("");
  };

  const handleSaveOrg = async (e) => {
    e.preventDefault();
    const cleanedSlug = orgForm.slug.trim().toLowerCase();
    const cleanedName = orgForm.name.trim();
    const days = Number(orgForm.retention_days);

    if (!cleanedSlug || !cleanedName) {
      setError("Organization slug and name are required.");
      return;
    }
    if (!Number.isInteger(days) || days < 1) {
      setError("Retention days must be a whole number of at least 1.");
      return;
    }

    setSaving(true);
    setError("");
    setNotice("");

    try {
      const payload = {
        slug: cleanedSlug,
        name: cleanedName,
        brand_color: orgForm.brand_color.trim() || "#2563eb",
        logo_url: orgForm.logo_url.trim() || null,
        proctoring_profile: orgForm.proctoring_profile,
        retention_days: days,
        require_biometric_consent: Boolean(orgForm.require_biometric_consent),
      };

      const isEdit = editingOrgId !== null;
      const endpoint = isEdit
        ? `/admin/organizations/${editingOrgId}`
        : "/admin/organizations";
      const method = isEdit ? "PUT" : "POST";

      const res = await apiRequest(endpoint, {
        method,
        body: payload,
        onUnauthorized,
      });
      const saved = res?.organization || payload;
      setNotice(
        `${isEdit ? "Updated" : "Created"} organization "${saved.name}" (${saved.slug}).`
      );
      resetOrgForm();
      await fetchOrganizations();
    } catch (err) {
      setError(err.message || "Failed to save organization.");
    } finally {
      setSaving(false);
    }
  };

  const handleRunPurge = async ({ dryRun }) => {
    const days = Number(purgeRetentionDays);
    if (!Number.isInteger(days) || days < 1) {
      setError("Purge retention days must be an integer >= 1.");
      return;
    }

    setPurging(true);
    setError("");
    setNotice("");
    try {
      const body = {
        retention_days: days,
        dry_run: Boolean(dryRun),
      };
      if (purgeOrgId) {
        body.org_id = Number(purgeOrgId);
      }
      const res = await apiRequest("/admin/privacy/purge-expired", {
        method: "POST",
        body,
        onUnauthorized,
      });
      setPurgeResult(res);
      if (!dryRun) {
        setNotice(
          `Privacy purge complete: cleared ${res.purged_embeddings ?? 0} face embedding(s) and ${res.purged_snapshots ?? 0} evidence snapshot(s) across ${res.expired_attempts ?? 0} expired attempt(s).`
        );
      }
    } catch (err) {
      setError(err.message || "Failed to run biometric retention purge.");
    } finally {
      setPurging(false);
    }
  };

  const handleClose = () => {
    if (saving || purging) return;
    onClose?.();
  };

  const innerContent = (
      <div className={inline ? "admin-inline-panel" : "modal-body"} style={inline ? undefined : { maxHeight: "78vh", overflowY: "auto", paddingBottom: "1.75rem" }}>
        <div className="modal-head-row" style={{ marginBottom: inline ? 0 : "0.75rem" }}>
          <div>
            <h2 id={titleId} className="modal-title" style={{ margin: 0 }}>
              Organizations, Branding &amp; Privacy Retention
            </h2>
            <p id={descId} className="modal-desc" style={{ margin: "0.25rem 0 0" }}>
              Configure tenant organizations, proctoring profiles, biometric consent rules, and
              automated retention purges for expired snapshots and face embeddings.
            </p>
          </div>
          <div style={{ display: "inline-flex", alignItems: "center", gap: "0.5rem", flexShrink: 0 }}>
            <button
              type="button"
              className="btn btn--secondary btn--sm"
              onClick={fetchOrganizations}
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
                aria-label="Close organizations dialog"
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

        {!forbidden && (
        <>
        {/* CREATE / EDIT ORGANIZATION FORM */}
        <form
          onSubmit={handleSaveOrg}
          className="card"
          style={{ padding: "1rem", marginBottom: "1rem" }}
        >
          <div
            style={{
              display: "flex",
              alignItems: "center",
              justifyContent: "space-between",
              marginBottom: "0.75rem",
            }}
          >
            <h3 style={{ fontSize: "0.95rem", margin: 0 }}>
              {editingOrgId !== null ? "Edit Organization" : "Create Tenant Organization"}
            </h3>
            {editingOrgId !== null && (
              <button
                type="button"
                className="btn btn--ghost btn--sm"
                onClick={resetOrgForm}
              >
                Cancel Edit
              </button>
            )}
          </div>

          <div className="admin-form-grid-2" style={{ marginBottom: "0.75rem" }}>
            <div className="form-field" style={{ marginBlockEnd: 0 }}>
              <label htmlFor="org-slug-input" className="form-label">
                Organization Slug
              </label>
              <input
                id="org-slug-input"
                type="text"
                className="form-input mono"
                placeholder="e.g. acme-university"
                value={orgForm.slug}
                onChange={(e) => setOrgForm((p) => ({ ...p, slug: e.target.value }))}
                required
              />
            </div>

            <div className="form-field" style={{ marginBlockEnd: 0 }}>
              <label htmlFor="org-name-input" className="form-label">
                Organization Name
              </label>
              <input
                id="org-name-input"
                type="text"
                className="form-input"
                placeholder="e.g. Acme University"
                value={orgForm.name}
                onChange={(e) => setOrgForm((p) => ({ ...p, name: e.target.value }))}
                required
              />
            </div>

            <div className="form-field" style={{ marginBlockEnd: 0 }}>
              <label htmlFor="org-color-input" className="form-label">
                Brand Color
              </label>
              <div style={{ display: "flex", gap: "0.5rem", alignItems: "center" }}>
                <input
                  id="org-color-input"
                  type="color"
                  aria-label="Brand Color Picker"
                  value={
                    /^#[0-9a-fA-F]{6}$/.test(orgForm.brand_color)
                      ? orgForm.brand_color
                      : "#2563eb"
                  }
                  onChange={(e) => setOrgForm((p) => ({ ...p, brand_color: e.target.value }))}
                  style={{ width: 40, height: 36, padding: 2, borderRadius: "var(--radius-sm)", border: "1px solid var(--border)" }}
                />
                <input
                  type="text"
                  aria-label="Brand Color Hex"
                  className="form-input mono"
                  value={orgForm.brand_color}
                  onChange={(e) => setOrgForm((p) => ({ ...p, brand_color: e.target.value }))}
                />
              </div>
            </div>

            <div className="form-field" style={{ marginBlockEnd: 0 }}>
              <label htmlFor="org-profile-select" className="form-label">
                Proctoring Profile
              </label>
              <select
                id="org-profile-select"
                className="form-input"
                value={orgForm.proctoring_profile}
                onChange={(e) =>
                  setOrgForm((p) => ({ ...p, proctoring_profile: e.target.value }))
                }
              >
                {PROFILE_OPTIONS.map((prof) => (
                  <option key={prof} value={prof}>
                    {prof.charAt(0).toUpperCase() + prof.slice(1)}
                  </option>
                ))}
              </select>
            </div>

            <div className="form-field" style={{ marginBlockEnd: 0 }}>
              <label htmlFor="org-retention-input" className="form-label">
                Retention Days
              </label>
              <input
                id="org-retention-input"
                type="number"
                min={1}
                max={3650}
                className="form-input mono"
                value={orgForm.retention_days}
                onChange={(e) =>
                  setOrgForm((p) => ({ ...p, retention_days: e.target.value }))
                }
                required
              />
            </div>

            <div className="form-field" style={{ marginBlockEnd: 0 }}>
              <label htmlFor="org-logo-input" className="form-label">
                Logo URL (optional)
              </label>
              <input
                id="org-logo-input"
                type="text"
                className="form-input"
                placeholder="https://example.edu/logo.png"
                value={orgForm.logo_url}
                onChange={(e) => setOrgForm((p) => ({ ...p, logo_url: e.target.value }))}
              />
            </div>
          </div>

          <div
            style={{
              display: "flex",
              alignItems: "center",
              justifyContent: "space-between",
              gap: "0.75rem",
              flexWrap: "wrap",
            }}
          >
            <label style={{ display: "inline-flex", alignItems: "center", gap: "0.5rem", fontSize: "0.85rem" }}>
              <input
                type="checkbox"
                checked={orgForm.require_biometric_consent}
                onChange={(e) =>
                  setOrgForm((p) => ({
                    ...p,
                    require_biometric_consent: e.target.checked,
                  }))
                }
              />
              <span>Require candidate biometric consent before check-in</span>
            </label>

            <button type="submit" className="btn btn--primary" disabled={saving}>
              <PlusIcon size={15} />
              <span>
                {saving
                  ? "Saving..."
                  : editingOrgId !== null
                  ? "Save Organization"
                  : "Create Organization"}
              </span>
            </button>
          </div>
        </form>

        {/* ORGANIZATIONS TABLE */}
        <section style={{ marginBottom: "1rem" }}>
          <h3 style={{ fontSize: "0.95rem", margin: "0 0 0.5rem" }}>
            Configured Organizations ({orgs.length})
          </h3>
          <div className="table-wrapper" tabIndex={0}>
            <table className="data-table">
              <thead>
                <tr>
                  <th scope="col">Organization</th>
                  <th scope="col">Profile</th>
                  <th scope="col">Retention</th>
                  <th scope="col">Consent</th>
                  <th scope="col">Usage</th>
                  <th scope="col" className="cell-right">
                    Actions
                  </th>
                </tr>
              </thead>
              <tbody>
                {orgs.length > 0 ? (
                  orgs.map((org) => (
                    <tr key={org.id}>
                      <td>
                        <div style={{ display: "flex", alignItems: "center", gap: "0.5rem" }}>
                          <span
                            aria-hidden="true"
                            style={{
                              width: 12,
                              height: 12,
                              borderRadius: "50%",
                              backgroundColor: org.brand_color || "#2563eb",
                              flexShrink: 0,
                              border: "1px solid rgba(0,0,0,0.12)",
                            }}
                          />
                          <div>
                            <div style={{ fontWeight: 600 }}>{org.name}</div>
                            <div className="mono" style={{ fontSize: "0.75rem", color: "var(--text-muted)" }}>
                              {org.slug}
                            </div>
                          </div>
                        </div>
                      </td>
                      <td>
                        <span className="badge badge--neutral">{org.proctoring_profile}</span>
                      </td>
                      <td className="mono" style={{ fontSize: "0.82rem" }}>
                        {org.retention_days}d
                      </td>
                      <td>
                        <span
                          className={`badge ${
                            org.require_biometric_consent ? "badge--completed" : "badge--neutral"
                          }`}
                        >
                          {org.require_biometric_consent ? "Required" : "Optional"}
                        </span>
                      </td>
                      <td className="mono" style={{ fontSize: "0.8rem" }}>
                        {org.exam_count ?? 0} exams • {org.attempt_count ?? 0} attempts
                      </td>
                      <td className="cell-right">
                        <button
                          type="button"
                          className="btn btn--secondary btn--sm"
                          onClick={() => handleEditOrg(org)}
                        >
                          <EditIcon size={13} />
                          <span>Edit</span>
                        </button>
                      </td>
                    </tr>
                  ))
                ) : (
                  <tr>
                    <td
                      colSpan={6}
                      style={{ textAlign: "center", padding: "1.5rem", color: "var(--text-muted)" }}
                    >
                      {loading ? "Loading organizations..." : "No organizations configured."}
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        </section>

        {/* BIOMETRIC PRIVACY RETENTION PURGE */}
        <section className="card" style={{ padding: "1rem" }} aria-label="Biometric retention purge">
          <div style={{ display: "flex", alignItems: "center", gap: "0.5rem", marginBottom: "0.35rem" }}>
            <ShieldCheckIcon size={17} />
            <h3 style={{ fontSize: "0.95rem", margin: 0 }}>
              Biometric Data &amp; Evidence Retention Purge
            </h3>
          </div>
          <p style={{ fontSize: "0.8rem", color: "var(--text-muted)", margin: "0 0 0.75rem" }}>
            Remove expired face embeddings and evidence snapshots from closed attempts
            (COMPLETED, FLAGGED, TERMINATED). Ongoing sessions are never modified.
          </p>

          <div
            style={{
              display: "grid",
              gridTemplateColumns: "repeat(auto-fit, minmax(180px, 1fr))",
              gap: "0.75rem",
              alignItems: "end",
              marginBottom: "0.75rem",
            }}
          >
            <div className="form-field" style={{ marginBlockEnd: 0 }}>
              <label htmlFor="purge-org-select" className="form-label">
                Organization Scope
              </label>
              <select
                id="purge-org-select"
                className="form-input"
                value={purgeOrgId}
                onChange={(e) => {
                  const val = e.target.value;
                  setPurgeOrgId(val);
                  const matched = orgs.find((o) => String(o.id) === val);
                  if (matched?.retention_days) {
                    setPurgeRetentionDays(matched.retention_days);
                  }
                }}
              >
                <option value="">All Organizations</option>
                {orgs.map((o) => (
                  <option key={o.id} value={String(o.id)}>
                    {o.name} ({o.slug})
                  </option>
                ))}
              </select>
            </div>

            <div className="form-field" style={{ marginBlockEnd: 0 }}>
              <label htmlFor="purge-days-input" className="form-label">
                Retention Window (days)
              </label>
              <input
                id="purge-days-input"
                type="number"
                min={1}
                max={3650}
                className="form-input mono"
                value={purgeRetentionDays}
                onChange={(e) => setPurgeRetentionDays(e.target.value)}
              />
            </div>

            <div style={{ display: "flex", gap: "0.5rem", flexWrap: "wrap" }}>
              <button
                type="button"
                className="btn btn--secondary"
                onClick={() => handleRunPurge({ dryRun: true })}
                disabled={purging}
              >
                {purging ? "Running..." : "Dry-Run Preview"}
              </button>
              <button
                type="button"
                className="btn btn--danger"
                onClick={() => handleRunPurge({ dryRun: false })}
                disabled={purging}
              >
                <TrashIcon size={14} />
                <span>{purging ? "Purging..." : "Execute Privacy Purge"}</span>
              </button>
            </div>
          </div>

          {purgeResult && (
            <div
              className={`alert ${purgeResult.dry_run ? "alert--info" : "alert--warning"}`}
              role="region"
              aria-label="Retention purge summary"
              style={{ marginBottom: 0, fontSize: "0.82rem" }}
            >
              <div>
                <strong>
                  {purgeResult.dry_run ? "Dry-Run Summary" : "Live Purge Executed"}
                </strong>{" "}
                (older than <span className="mono">{purgeResult.retention_days}</span> days):{" "}
                <span className="mono">{purgeResult.expired_attempts}</span> expired attempts •{" "}
                <span className="mono">{purgeResult.purged_embeddings}</span> embeddings •{" "}
                <span className="mono">{purgeResult.purged_snapshots}</span> snapshots
              </div>
            </div>
          )}
        </section>
        </>
        )}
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
