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
import { API_BASE, apiRequest } from "../config/api";
import { authHeaders, clearAuth } from "../utils/auth";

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

  const [activeTab, setActiveTab] = useState("SESSIONS");
  const [exams, setExams] = useState([]);
  const [examForm, setExamForm] = useState({
    exam_id: "",
    title: "",
    description: "",
    duration_minutes: 30,
    question: "",
    options: ["", "", "", ""],
    correct_index: 0,
  });
  const [savingExam, setSavingExam] = useState(false);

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

  const fetchExams = useCallback(async () => {
    try {
      const data = await apiRequest("/admin/exams", {
        onUnauthorized: () => navigate("/", { replace: true }),
      });
      setExams(Array.isArray(data?.exams) ? data.exams : []);
    } catch (err) {
      setError(err.message || "Failed to load exams.");
    }
  }, [navigate]);

  useEffect(() => {
    fetchAttempts({ silent: true });
    fetchExams();
    const interval = setInterval(() => fetchAttempts({ silent: true }), 10000);
    return () => clearInterval(interval);
  }, [fetchAttempts, fetchExams]);

  const handleCreateExam = async (e) => {
    e.preventDefault();
    setSavingExam(true);
    setError("");
    setNotice("");
    try {
      const cleanedOpts = examForm.options.map((o) => o.trim()).filter(Boolean);
      const res = await apiRequest("/admin/exams", {
        method: "POST",
        body: {
          exam_id: examForm.exam_id,
          title: examForm.title,
          description: examForm.description,
          duration_seconds: Math.max(60, Number(examForm.duration_minutes || 30) * 60),
          questions: [
            {
              question: examForm.question,
              options: cleanedOpts,
              correct_index: Number(examForm.correct_index),
            },
          ],
        },
        onUnauthorized: () => navigate("/", { replace: true }),
      });
      setNotice(`Saved exam "${res.exam.title}" (${res.exam.exam_id}).`);
      setExamForm({
        exam_id: "",
        title: "",
        description: "",
        duration_minutes: 30,
        question: "",
        options: ["", "", "", ""],
        correct_index: 0,
      });
      await fetchExams();
    } catch (err) {
      setError(err.message || "Failed to save exam.");
    } finally {
      setSavingExam(false);
    }
  };

  const handleExportCsv = async () => {
    try {
      setError("");
      const res = await fetch(`${API_BASE}/admin/attempts/export`, {
        headers: authHeaders(),
      });
      if (res.status === 401 || res.status === 403) {
        clearAuth();
        navigate("/", { replace: true });
        return;
      }
      if (!res.ok) throw new Error(`Export failed (${res.status})`);
      const blob = await res.blob();
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = "exam_attempts.csv";
      a.click();
      URL.revokeObjectURL(url);
    } catch (err) {
      console.error("CSV export error:", err);
      setError("Failed to export CSV report.");
    }
  };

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
            <button
              type="button"
              className="btn btn--secondary btn--sm"
              onClick={handleExportCsv}
            >
              Export CSV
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

        {/* VIEW SWITCHER */}
        <div className="filter-tabs" role="tablist" aria-label="Admin console sections" style={{ marginBottom: "1.25rem" }}>
          <button
            type="button"
            role="tab"
            aria-selected={activeTab === "SESSIONS"}
            className={`filter-tab ${activeTab === "SESSIONS" ? "filter-tab--active" : ""}`}
            onClick={() => setActiveTab("SESSIONS")}
          >
            <span>Sessions</span>
            <span className="filter-count mono">{counts.ALL}</span>
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={activeTab === "EXAMS"}
            className={`filter-tab ${activeTab === "EXAMS" ? "filter-tab--active" : ""}`}
            onClick={() => setActiveTab("EXAMS")}
          >
            <span>Exam Management</span>
            <span className="filter-count mono">{exams.length}</span>
          </button>
        </div>

        {activeTab === "EXAMS" ? (
          <div style={{ display: "grid", gap: "1.25rem" }}>
            <section className="card" style={{ padding: "1.25rem" }}>
              <h2 style={{ fontSize: "1.0625rem", margin: "0 0 0.75rem" }}>Configured Exams</h2>
              <div className="table-wrapper">
                <table className="data-table">
                  <thead>
                    <tr>
                      <th scope="col">Exam ID</th>
                      <th scope="col">Title</th>
                      <th scope="col">Duration</th>
                      <th scope="col">Questions</th>
                    </tr>
                  </thead>
                  <tbody>
                    {exams.length > 0 ? (
                      exams.map((ex) => (
                        <tr key={ex.exam_id}>
                          <th scope="row" className="mono">{ex.exam_id}</th>
                          <td>{ex.title}</td>
                          <td className="mono">{Math.round((ex.duration_seconds || 0) / 60)} min</td>
                          <td className="mono">{ex.question_count}</td>
                        </tr>
                      ))
                    ) : (
                      <tr>
                        <td colSpan={4} style={{ textAlign: "center", padding: "1.5rem", color: "var(--text-muted)" }}>
                          No exams found.
                        </td>
                      </tr>
                    )}
                  </tbody>
                </table>
              </div>
            </section>

            <section className="card" style={{ padding: "1.25rem" }}>
              <h2 style={{ fontSize: "1.0625rem", margin: "0 0 0.75rem" }}>Create / Replace Exam</h2>
              <form onSubmit={handleCreateExam} style={{ display: "grid", gap: "0.75rem" }}>
                <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(200px, 1fr))", gap: "0.75rem" }}>
                  <input
                    className="search-input"
                    style={{ paddingInlineStart: "0.75rem" }}
                    placeholder="Exam ID (e.g. cs_midterm_1)"
                    value={examForm.exam_id}
                    onChange={(e) => setExamForm((prev) => ({ ...prev, exam_id: e.target.value }))}
                    required
                  />
                  <input
                    className="search-input"
                    style={{ paddingInlineStart: "0.75rem" }}
                    placeholder="Exam Title"
                    value={examForm.title}
                    onChange={(e) => setExamForm((prev) => ({ ...prev, title: e.target.value }))}
                    required
                  />
                  <input
                    type="number"
                    min={1}
                    max={240}
                    className="search-input"
                    style={{ paddingInlineStart: "0.75rem" }}
                    placeholder="Duration (minutes)"
                    value={examForm.duration_minutes}
                    onChange={(e) => setExamForm((prev) => ({ ...prev, duration_minutes: e.target.value }))}
                    required
                  />
                </div>
                <input
                  className="search-input"
                  style={{ paddingInlineStart: "0.75rem" }}
                  placeholder="Short description (optional)"
                  value={examForm.description}
                  onChange={(e) => setExamForm((prev) => ({ ...prev, description: e.target.value }))}
                />
                <input
                  className="search-input"
                  style={{ paddingInlineStart: "0.75rem" }}
                  placeholder="Question 1 prompt"
                  value={examForm.question}
                  onChange={(e) => setExamForm((prev) => ({ ...prev, question: e.target.value }))}
                  required
                />
                <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(180px, 1fr))", gap: "0.75rem" }}>
                  {examForm.options.map((opt, idx) => (
                    <input
                      key={idx}
                      className="search-input"
                      style={{ paddingInlineStart: "0.75rem" }}
                      placeholder={`Option ${String.fromCharCode(65 + idx)}`}
                      value={opt}
                      onChange={(e) => {
                        const next = [...examForm.options];
                        next[idx] = e.target.value;
                        setExamForm((prev) => ({ ...prev, options: next }));
                      }}
                      required={idx < 2}
                    />
                  ))}
                </div>
                <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: "0.75rem", flexWrap: "wrap" }}>
                  <label style={{ fontSize: "0.875rem", color: "var(--text-secondary)" }}>
                    Correct option index:{" "}
                    <select
                      value={examForm.correct_index}
                      onChange={(e) => setExamForm((prev) => ({ ...prev, correct_index: Number(e.target.value) }))}
                    >
                      <option value={0}>A (0)</option>
                      <option value={1}>B (1)</option>
                      <option value={2}>C (2)</option>
                      <option value={3}>D (3)</option>
                    </select>
                  </label>
                  <button type="submit" className="btn btn--primary btn--sm" disabled={savingExam}>
                    {savingExam ? "Saving..." : "Save Exam"}
                  </button>
                </div>
              </form>
            </section>
          </div>
        ) : (
          <>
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
          </>
        )}
      </main>
    </div>
  );
}