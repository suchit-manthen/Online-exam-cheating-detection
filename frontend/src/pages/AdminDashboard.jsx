import { useCallback, useEffect, useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import AppHeader from "../components/AppHeader";
import {
  AlertTriangleIcon,
  CheckCircleIcon,
  FlagIcon,
  RefreshIcon,
  SearchIcon,
} from "../components/Icons";
import StatusBadge from "../components/StatusBadge";
import { apiRequest } from "../config/api";

const FILTER_OPTIONS = ["ALL", "ONGOING", "FLAGGED", "TERMINATED", "COMPLETED"];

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

function RiskMeter({ score = 0 }) {
  const pct = Math.min(100, Math.max(6, Math.round((score / 15) * 100)));
  let color = "var(--success)";
  if (score >= 15) color = "var(--danger)";
  else if (score >= 8) color = "#d97706";
  else if (score >= 5) color = "#ca8a04";

  return (
    <div className="risk-meter">
      <div className="risk-track" aria-hidden="true">
        <div className="risk-fill" style={{ width: `${pct}%`, backgroundColor: color }} />
      </div>
      <span className="mono" style={{ fontSize: "0.8125rem", fontWeight: 600, color }}>
        {score} pts
      </span>
    </div>
  );
}

export default function AdminDashboard() {
  const navigate = useNavigate();

  const [attempts, setAttempts] = useState([]);
  const [filter, setFilter] = useState("ALL");
  const [searchTerm, setSearchTerm] = useState("");
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [flagging, setFlagging] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [lastUpdated, setLastUpdated] = useState(null);

  useEffect(() => {
    document.title = "Admin Dashboard | SecureExam";
  }, []);

  const fetchAttempts = useCallback(
    async ({ silent = false } = {}) => {
      if (!silent) setRefreshing(true);
      try {
        setError("");
        const data = await apiRequest("/admin/attempts", {
          onUnauthorized: () => navigate("/", { replace: true }),
        });
        setAttempts(Array.isArray(data) ? data : []);
        setLastUpdated(new Date());
      } catch (err) {
        if (err.status === 403) {
          navigate("/", { replace: true });
          return;
        }
        setError(err.message || "Failed to load exam attempts.");
      } finally {
        setLoading(false);
        setRefreshing(false);
      }
    },
    [navigate]
  );

  useEffect(() => {
    fetchAttempts({ silent: true });
    const interval = setInterval(() => fetchAttempts({ silent: true }), 10000);
    return () => clearInterval(interval);
  }, [fetchAttempts]);

  const handleFlagAbandoned = async () => {
    setFlagging(true);
    setError("");
    setNotice("");
    try {
      const res = await apiRequest("/admin/attempts/flag-abandoned", {
        method: "POST",
        onUnauthorized: () => navigate("/", { replace: true }),
      });
      const count = res?.flagged ?? 0;
      setNotice(
        count > 0
          ? `Flagged ${count} abandoned exam session${count === 1 ? "" : "s"}.`
          : "No abandoned ongoing sessions found."
      );
      await fetchAttempts({ silent: true });
    } catch (err) {
      setError(err.message || "Failed to check abandoned sessions.");
    } finally {
      setFlagging(false);
    }
  };

  const counts = useMemo(() => {
    const map = { ALL: attempts.length, ONGOING: 0, FLAGGED: 0, TERMINATED: 0, COMPLETED: 0 };
    for (const a of attempts) {
      if (map[a.status] !== undefined) map[a.status] += 1;
    }
    return map;
  }, [attempts]);

  const avgScore = useMemo(() => {
    const graded = attempts.filter((a) => a.submission && a.submission.total_questions > 0);
    if (graded.length === 0) return null;
    const sum = graded.reduce((acc, a) => acc + a.submission.percentage, 0);
    return Math.round((sum / graded.length) * 10) / 10;
  }, [attempts]);

  const filteredAttempts = useMemo(() => {
    const query = searchTerm.trim().toLowerCase();
    return attempts.filter((a) => {
      const matchesStatus = filter === "ALL" || a.status === filter;
      const userId = String(a.user_id || "").toLowerCase();
      const examId = String(a.exam_id || "").toLowerCase();
      const matchesSearch = !query || userId.includes(query) || examId.includes(query) || String(a.id).includes(query);
      return matchesStatus && matchesSearch;
    });
  }, [attempts, filter, searchTerm]);

  return (
    <div className="page-shell">
      <a href="#admin-main" className="skip-link visually-hidden">
        Skip to main content
      </a>
      <AppHeader sectionLabel="Admin Console" brandTo="/admin" />

      <main id="admin-main" className="container" tabIndex={-1}>
        <div className="page-title-row">
          <div>
            <h1 className="page-title">Proctoring Overview</h1>
            <p className="page-subtitle">
              Audit active and completed exam sessions, academic scores, and integrity events.
              {lastUpdated && (
                <span>
                  {" "}
                  • Updated {lastUpdated.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" })}
                </span>
              )}
            </p>
          </div>

          <div className="header-actions">
            <button
              type="button"
              className="btn btn--secondary btn--sm"
              onClick={handleFlagAbandoned}
              disabled={flagging}
            >
              <FlagIcon size={14} />
              <span>{flagging ? "Scanning..." : "Flag Abandoned"}</span>
            </button>
            <button
              type="button"
              className="btn btn--primary btn--sm"
              onClick={() => fetchAttempts()}
              disabled={refreshing}
            >
              <RefreshIcon size={15} />
              <span>{refreshing ? "Refreshing..." : "Refresh"}</span>
            </button>
          </div>
        </div>

        {/* KPI SUMMARY STRIP */}
        <section className="kpi-grid" aria-label="Session statistics">
          <div className="card kpi-card">
            <p className="kpi-label">Total Sessions</p>
            <p className="kpi-value mono">{counts.ALL}</p>
            <span className="kpi-meta">{counts.COMPLETED} completed normally</span>
          </div>
          <div className="card kpi-card">
            <p className="kpi-label">Active Now</p>
            <p className="kpi-value mono" style={{ color: "var(--info)" }}>
              {counts.ONGOING}
            </p>
            <span className="kpi-meta">Live heartbeat monitored</span>
          </div>
          <div className="card kpi-card">
            <p className="kpi-label">Flagged for Review</p>
            <p className="kpi-value mono" style={{ color: "var(--warning)" }}>
              {counts.FLAGGED}
            </p>
            <span className="kpi-meta">Elevated risk or abandoned</span>
          </div>
          <div className="card kpi-card">
            <p className="kpi-label">Terminated</p>
            <p className="kpi-value mono" style={{ color: "var(--danger)" }}>
              {counts.TERMINATED}
            </p>
            <span className="kpi-meta">Auto-stopped on breach</span>
          </div>
          <div className="card kpi-card">
            <p className="kpi-label">Average Score</p>
            <p className="kpi-value mono">{avgScore !== null ? `${avgScore}%` : "—"}</p>
            <span className="kpi-meta">Across graded submissions</span>
          </div>
        </section>

        {notice && (
          <div className="alert alert--success" role="status" style={{ marginBottom: "1rem" }}>
            <CheckCircleIcon size={18} />
            <span>{notice}</span>
          </div>
        )}

        {error && (
          <div className="alert alert--error" role="alert" style={{ marginBottom: "1rem" }}>
            <AlertTriangleIcon size={18} />
            <span>{error}</span>
          </div>
        )}

        {/* FILTER & SEARCH TOOLBAR */}
        <div className="toolbar">
          <div className="filter-tabs" role="group" aria-label="Filter sessions by status">
            {FILTER_OPTIONS.map((opt) => (
              <button
                key={opt}
                type="button"
                className={`filter-tab ${filter === opt ? "filter-tab--active" : ""}`}
                aria-pressed={filter === opt}
                onClick={() => setFilter(opt)}
              >
                <span>{opt === "ALL" ? "All" : opt.charAt(0) + opt.slice(1).toLowerCase()}</span>
                <span className="filter-count mono">{counts[opt]}</span>
              </button>
            ))}
          </div>

          <search className="toolbar-right">
            <div className="search-box">
              <span className="search-box-icon">
                <SearchIcon size={15} />
              </span>
              <label htmlFor="attempt-search" className="visually-hidden">
                Search by student email, exam ID, or session ID
              </label>
              <input
                id="attempt-search"
                type="search"
                className="search-input"
                placeholder="Search student, exam, or #ID..."
                value={searchTerm}
                onChange={(e) => setSearchTerm(e.target.value)}
                autoCorrect="off"
                spellCheck={false}
              />
            </div>
          </search>
        </div>

        {/* RESPONSIVE ATTEMPTS TABLE */}
        <div className="table-wrapper" tabIndex={0} role="region" aria-labelledby="attempts-table-caption">
          <table className="data-table data-table--responsive">
            <caption id="attempts-table-caption">
              Exam sessions ({filteredAttempts.length} shown)
            </caption>
            <thead>
              <tr>
                <th scope="col">Student</th>
                <th scope="col">Exam</th>
                <th scope="col">Score</th>
                <th scope="col">Started</th>
                <th scope="col">Status</th>
                <th scope="col">Risk Score</th>
                <th scope="col">Summary</th>
                <th scope="col" className="cell-right">
                  Action
                </th>
              </tr>
            </thead>
            <tbody>
              {loading ? (
                <tr>
                  <td colSpan={8} className="cell-empty" style={{ textAlign: "center", padding: "2.5rem", color: "var(--text-muted)" }}>
                    Loading exam sessions...
                  </td>
                </tr>
              ) : filteredAttempts.length > 0 ? (
                filteredAttempts.map((a) => (
                  <tr key={a.id}>
                    <th scope="row">
                      <div style={{ display: "flex", flexDirection: "column" }}>
                        <span>{a.user_id || "Unknown"}</span>
                        <span className="mono" style={{ fontSize: "0.75rem", color: "var(--text-muted)", fontWeight: 500 }}>
                          Session #{a.id}
                        </span>
                      </div>
                    </th>
                    <td data-label="Exam">
                      <span className="mono" style={{ fontSize: "0.8125rem" }}>
                        {a.exam_id}
                      </span>
                    </td>
                    <td data-label="Score">
                      {a.submission ? (
                        <span className="mono" style={{ fontWeight: 600 }}>
                          {a.submission.score}/{a.submission.total_questions}{" "}
                          <span style={{ color: "var(--text-muted)", fontWeight: 500 }}>
                            ({a.submission.percentage}%)
                          </span>
                        </span>
                      ) : (
                        <span style={{ color: "var(--text-muted)" }}>—</span>
                      )}
                    </td>
                    <td data-label="Started" style={{ whiteSpace: "nowrap" }}>
                      {formatDateTime(a.started_at)}
                    </td>
                    <td data-label="Status">
                      <StatusBadge status={a.status} />
                    </td>
                    <td data-label="Risk Score">
                      <RiskMeter score={a.cheating_score} />
                    </td>
                    <td data-label="Summary" style={{ maxWidth: 300 }}>
                      <div style={{ fontSize: "0.8125rem", color: "var(--text-secondary)" }}>
                        {a.flag_reason || "—"}
                      </div>
                      {a.event_count > 0 && (
                        <div style={{ fontSize: "0.75rem", color: "var(--text-muted)", marginTop: 2 }}>
                          {a.event_count} event{a.event_count === 1 ? "" : "s"} logged
                        </div>
                      )}
                    </td>
                    <td data-label="Action" className="cell-right">
                      <button
                        type="button"
                        className="btn btn--secondary btn--sm"
                        onClick={() => navigate(`/admin/attempt/${a.id}`)}
                      >
                        Inspect
                      </button>
                    </td>
                  </tr>
                ))
              ) : (
                <tr>
                  <td colSpan={8} className="cell-empty" style={{ textAlign: "center", padding: "2.5rem", color: "var(--text-muted)" }}>
                    {attempts.length === 0
                      ? "No exam sessions have been recorded yet."
                      : "No sessions match your current filter or search query."}
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </main>
    </div>
  );
}