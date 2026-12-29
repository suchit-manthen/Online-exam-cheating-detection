import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import AppHeader from "../components/AppHeader";
import ConfirmDialog from "../components/ConfirmDialog";
import ExamImportModal from "../components/ExamImportModal";
import LtiPlatformsModal from "../components/LtiPlatformsModal";
import OrgGovernanceModal from "../components/OrgGovernanceModal";
import PartnerIntegrationsModal from "../components/PartnerIntegrationsModal";
import {
  AlertTriangleIcon,
  ArchiveIcon,
  CheckCircleIcon,
  ChevronLeftIcon,
  ChevronRightIcon,
  EditIcon,
  FlagIcon,
  PlusIcon,
  RefreshIcon,
  SearchIcon,
  TrashIcon,
} from "../components/Icons";
import StatusBadge from "../components/StatusBadge";
import { API_BASE, apiRequest } from "../config/api";
import { authHeaders, clearAuth } from "../utils/auth";

const FILTER_OPTIONS = ["ALL", "ONGOING", "FLAGGED", "TERMINATED", "COMPLETED"];
const PAGE_SIZE = 25;
const MIN_OPTIONS = 2;
const MAX_OPTIONS = 6;
const EXAM_ID_PATTERN = /^[a-z0-9][a-z0-9_-]{1,63}$/;

let questionUidCounter = 1;
function nextQuestionUid() {
  questionUidCounter += 1;
  return `q_${questionUidCounter}`;
}

function createBlankQuestion() {
  return {
    uid: nextQuestionUid(),
    question: "",
    question_type: "mcq_single",
    points: 1,
    options: ["", "", "", ""],
    correct_index: 0,
    correct_indices: [0],
    expected_keywords: "",
    case_sensitive: false,
    rubric: "",
    max_length: 2000,
    instructions: "",
    allowed_extensions: ".pdf, .txt, .py, .zip",
    max_file_mb: 5,
    language: "python",
    starter_code: "",
    test_cases: [],
  };
}

function createDefaultExamForm() {
  return {
    exam_id: "",
    title: "",
    description: "",
    duration_minutes: 30,
    pool_size: "",
    shuffle_options: false,
    questions: [createBlankQuestion()],
  };
}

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
  const numericScore = Number(score || 0);
  const pct = numericScore === 0 ? 0 : Math.min(100, Math.max(8, Math.round((numericScore / 30) * 100)));
  let color = "var(--text-secondary)";
  let barColor = "#cbd5e1";
  if (numericScore >= 30) {
    color = "var(--danger)";
    barColor = "var(--danger)";
  } else if (numericScore >= 10) {
    color = "var(--warning)";
    barColor = "var(--warning)";
  }

  return (
    <div className="risk-meter">
      <div className="risk-track" aria-hidden="true">
        <div className="risk-fill" style={{ width: `${pct}%`, backgroundColor: barColor }} />
      </div>
      <span className="mono" style={{ fontSize: "0.8125rem", fontWeight: 600, color }}>
        {numericScore} pts
      </span>
    </div>
  );
}

export default function AdminDashboard() {
  const navigate = useNavigate();
  const builderRef = useRef(null);
  const sessionsTabRef = useRef(null);
  const examsTabRef = useRef(null);
  const activeTabRef = useRef("SESSIONS");
  const fetchSeqRef = useRef(0);
  const attemptsAbortRef = useRef(null);
  const lastSummaryFetchAtRef = useRef(0);

  const [activeTab, setActiveTab] = useState("SESSIONS");
  const [integrationsSubtab, setIntegrationsSubtab] = useState("PARTNERS");
  const [sidebarOpen, setSidebarOpen] = useState(false);

  useEffect(() => {
    activeTabRef.current = activeTab;
  }, [activeTab]);

  // Exam catalog & Multi-Question Exam Builder state
  const [exams, setExams] = useState([]);
  const [examForm, setExamForm] = useState(createDefaultExamForm);
  const [editingExamId, setEditingExamId] = useState(null);
  const [loadingExamId, setLoadingExamId] = useState(null);
  const [savingExam, setSavingExam] = useState(false);
  const [archiveTarget, setArchiveTarget] = useState(null);
  const [archivingExam, setArchivingExam] = useState(false);
  const [pendingForceUpdate, setPendingForceUpdate] = useState(null);
  const [importModalOpen, setImportModalOpen] = useState(false);
  const [partnerModalOpen, setPartnerModalOpen] = useState(false);
  const [ltiModalOpen, setLtiModalOpen] = useState(false);
  const [orgModalOpen, setOrgModalOpen] = useState(false);

  // Server-paginated attempts & global KPI state
  const [attempts, setAttempts] = useState([]);
  const [totalCount, setTotalCount] = useState(0);
  const [summaryAttempts, setSummaryAttempts] = useState([]);
  const [unfilteredTotal, setUnfilteredTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [filter, setFilter] = useState("ALL");
  const [pendingGradingOnly, setPendingGradingOnly] = useState(false);
  const [pendingGradingCount, setPendingGradingCount] = useState(0);
  const [searchTerm, setSearchTerm] = useState("");
  const [debouncedSearch, setDebouncedSearch] = useState("");

  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [flagging, setFlagging] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [lastUpdated, setLastUpdated] = useState(null);

  useEffect(() => {
    document.title = "Admin Dashboard | SecureExam";
  }, []);

  // Debounce search input before sending server-side query
  useEffect(() => {
    const trimmed = searchTerm.trim();
    const timer = setTimeout(() => {
      setDebouncedSearch((prev) => {
        if (prev !== trimmed) {
          setPage(1);
        }
        return trimmed;
      });
    }, 300);
    return () => clearTimeout(timer);
  }, [searchTerm]);

  const fetchAttempts = useCallback(
    async ({ silent = false, forceSummary = false } = {}) => {
      const reqSeq = fetchSeqRef.current + 1;
      fetchSeqRef.current = reqSeq;
      attemptsAbortRef.current?.abort();
      const controller = typeof AbortController !== "undefined" ? new AbortController() : null;
      attemptsAbortRef.current = controller;

      if (!silent) setRefreshing(true);
      try {
        setError("");
        const offset = (page - 1) * PAGE_SIZE;
        const params = new URLSearchParams({
          limit: String(PAGE_SIZE),
          offset: String(offset),
        });
        if (filter !== "ALL") {
          params.set("status", filter);
        }
        if (pendingGradingOnly) {
          params.set("grading_status", "pending_review");
        }
        if (debouncedSearch) {
          params.set("search", debouncedSearch);
        }

        const res = await fetch(`${API_BASE}/admin/attempts?${params.toString()}`, {
          headers: authHeaders(),
          ...(controller ? { signal: controller.signal } : {}),
        });

        if (reqSeq !== fetchSeqRef.current) return;

        if (res.status === 401 || res.status === 403) {
          if (res.status === 401) clearAuth();
          navigate("/", { replace: true });
          return;
        }

        let body = null;
        if (typeof res.json === "function") {
          try {
            body = await res.json();
          } catch {
            body = null;
          }
        }

        if (reqSeq !== fetchSeqRef.current) return;

        if (!res.ok) {
          const message =
            body?.error?.message ||
            (typeof body?.error === "string" ? body.error : null) ||
            `Failed to load exam attempts (${res.status})`;
          throw new Error(message);
        }

        const rows = Array.isArray(body)
          ? body
          : Array.isArray(body?.attempts)
          ? body.attempts
          : [];
        const rawHeader = res.headers?.get?.("X-Total-Count");
        const parsedTotal =
          rawHeader !== null &&
          rawHeader !== undefined &&
          rawHeader !== "" &&
          !Number.isNaN(Number(rawHeader))
            ? Number(rawHeader)
            : rows.length;

        if (parsedTotal > 0 && rows.length === 0 && page > 1) {
          setPage(Math.max(1, Math.ceil(parsedTotal / PAGE_SIZE)));
          return;
        }

        setAttempts(rows);
        setTotalCount(parsedTotal);

        const hasFullDatasetInSinglePage =
          filter === "ALL" &&
          !pendingGradingOnly &&
          !debouncedSearch &&
          page === 1 &&
          parsedTotal <= rows.length;

        if (hasFullDatasetInSinglePage) {
          setSummaryAttempts(rows);
          setUnfilteredTotal(parsedTotal);
          lastSummaryFetchAtRef.current = Date.now();
        } else {
          const shouldFetchSummary =
            forceSummary ||
            lastSummaryFetchAtRef.current === 0 ||
            Date.now() - lastSummaryFetchAtRef.current >= 30000;
          if (shouldFetchSummary) {
            const sumRes = await fetch(`${API_BASE}/admin/attempts?limit=500`, {
              headers: authHeaders(),
              ...(controller ? { signal: controller.signal } : {}),
            });
            if (reqSeq !== fetchSeqRef.current) return;
            if (sumRes.ok) {
              const sumData = await sumRes.json().catch(() => []);
              if (reqSeq !== fetchSeqRef.current) return;
              const sumRows = Array.isArray(sumData)
                ? sumData
                : Array.isArray(sumData?.attempts)
                ? sumData.attempts
                : [];
              const sumHeader = sumRes.headers?.get?.("X-Total-Count");
              const sumTotal =
                sumHeader !== null &&
                sumHeader !== undefined &&
                sumHeader !== "" &&
                !Number.isNaN(Number(sumHeader))
                  ? Number(sumHeader)
                  : sumRows.length;
              setSummaryAttempts(sumRows);
              setUnfilteredTotal(Math.max(sumRows.length, sumTotal));
              lastSummaryFetchAtRef.current = Date.now();
            }
          }
        }

        setLastUpdated(new Date());
      } catch (err) {
        if (err?.name === "AbortError" || reqSeq !== fetchSeqRef.current) return;
        setError(err.message || "Failed to load exam attempts.");
      } finally {
        if (reqSeq === fetchSeqRef.current) {
          setLoading(false);
          setRefreshing(false);
        }
      }
    },
    [page, filter, pendingGradingOnly, debouncedSearch, navigate]
  );

  const fetchPendingGrading = useCallback(async () => {
    try {
      const data = await apiRequest("/admin/grading/pending", {
        onUnauthorized: () => navigate("/", { replace: true }),
      });
      if (typeof data?.total === "number") {
        setPendingGradingCount(data.total);
      } else if (Array.isArray(data?.pending)) {
        setPendingGradingCount(data.pending.length);
      }
    } catch {
      // Non-critical badge count; ignore if unavailable
    }
  }, [navigate]);

  const fetchExams = useCallback(async () => {
    try {
      const data = await apiRequest("/admin/exams", {
        onUnauthorized: () => navigate("/", { replace: true }),
      });
      setExams(Array.isArray(data?.exams) ? data.exams : []);
    } catch (err) {
      if (err.status === 403) {
        navigate("/", { replace: true });
        return;
      }
      setError(err.message || "Failed to load exams.");
    }
  }, [navigate]);

  useEffect(() => {
    fetchAttempts({ silent: true });
    const interval = setInterval(() => {
      if (activeTabRef.current !== "SESSIONS" || document.hidden) return;
      fetchAttempts({ silent: true });
    }, 10000);
    return () => {
      clearInterval(interval);
      attemptsAbortRef.current?.abort();
    };
  }, [fetchAttempts]);

  useEffect(() => {
    fetchExams();
    fetchPendingGrading();
  }, [fetchExams, fetchPendingGrading]);

  // Question Builder helpers
  const handleResetBuilder = () => {
    setEditingExamId(null);
    setExamForm(createDefaultExamForm());
  };

  const handleAddQuestion = () => {
    setExamForm((prev) => ({
      ...prev,
      questions: [...prev.questions, createBlankQuestion()],
    }));
  };

  const handleRemoveQuestion = (uid) => {
    setExamForm((prev) => {
      if (prev.questions.length <= 1) return prev;
      return {
        ...prev,
        questions: prev.questions.filter((q) => q.uid !== uid),
      };
    });
  };

  const handleQuestionPromptChange = (uid, value) => {
    setExamForm((prev) => ({
      ...prev,
      questions: prev.questions.map((q) => (q.uid === uid ? { ...q, question: value } : q)),
    }));
  };

  const handleQuestionFieldChange = (uid, field, value) => {
    setExamForm((prev) => ({
      ...prev,
      questions: prev.questions.map((q) => (q.uid === uid ? { ...q, [field]: value } : q)),
    }));
  };

  const handleAddTestCase = (uid) => {
    setExamForm((prev) => ({
      ...prev,
      questions: prev.questions.map((q) => {
        if (q.uid !== uid) return q;
        const currentCases = Array.isArray(q.test_cases) ? q.test_cases : [];
        return {
          ...q,
          test_cases: [
            ...currentCases,
            { input: "", expected_output: "", is_hidden: false, weight: 1 },
          ],
        };
      }),
    }));
  };

  const handleRemoveTestCase = (uid, tcIdx) => {
    setExamForm((prev) => ({
      ...prev,
      questions: prev.questions.map((q) => {
        if (q.uid !== uid) return q;
        const currentCases = Array.isArray(q.test_cases) ? q.test_cases : [];
        return {
          ...q,
          test_cases: currentCases.filter((_, idx) => idx !== tcIdx),
        };
      }),
    }));
  };

  const handleTestCaseChange = (uid, tcIdx, field, value) => {
    setExamForm((prev) => ({
      ...prev,
      questions: prev.questions.map((q) => {
        if (q.uid !== uid) return q;
        const currentCases = Array.isArray(q.test_cases) ? q.test_cases : [];
        return {
          ...q,
          test_cases: currentCases.map((tc, idx) =>
            idx === tcIdx ? { ...tc, [field]: value } : tc
          ),
        };
      }),
    }));
  };

  const handleToggleCorrectIndex = (uid, optIdx) => {
    setExamForm((prev) => ({
      ...prev,
      questions: prev.questions.map((q) => {
        if (q.uid !== uid) return q;
        const current = Array.isArray(q.correct_indices) ? q.correct_indices : [];
        const exists = current.includes(optIdx);
        const next = exists
          ? current.filter((i) => i !== optIdx)
          : [...current, optIdx].sort((a, b) => a - b);
        return { ...q, correct_indices: next };
      }),
    }));
  };

  const handleOptionChange = (uid, optIdx, value) => {
    setExamForm((prev) => ({
      ...prev,
      questions: prev.questions.map((q) => {
        if (q.uid !== uid) return q;
        const nextOptions = [...q.options];
        nextOptions[optIdx] = value;
        return { ...q, options: nextOptions };
      }),
    }));
  };

  const handleCorrectIndexChange = (uid, nextCorrect) => {
    setExamForm((prev) => ({
      ...prev,
      questions: prev.questions.map((q) =>
        q.uid === uid ? { ...q, correct_index: Number(nextCorrect) } : q
      ),
    }));
  };

  const handleAddOption = (uid) => {
    setExamForm((prev) => ({
      ...prev,
      questions: prev.questions.map((q) => {
        if (q.uid !== uid || q.options.length >= MAX_OPTIONS) return q;
        return { ...q, options: [...q.options, ""] };
      }),
    }));
  };

  const handleRemoveOption = (uid, optIdx) => {
    setExamForm((prev) => ({
      ...prev,
      questions: prev.questions.map((q) => {
        if (q.uid !== uid || q.options.length <= MIN_OPTIONS) return q;
        const nextOptions = q.options.filter((_, idx) => idx !== optIdx);
        let nextCorrect = q.correct_index;
        if (q.correct_index === optIdx) nextCorrect = 0;
        else if (q.correct_index > optIdx) nextCorrect = q.correct_index - 1;
        const nextIndices = (Array.isArray(q.correct_indices) ? q.correct_indices : [])
          .filter((idx) => idx !== optIdx)
          .map((idx) => (idx > optIdx ? idx - 1 : idx));
        return {
          ...q,
          options: nextOptions,
          correct_index: nextCorrect,
          correct_indices: nextIndices.length > 0 ? nextIndices : [0],
        };
      }),
    }));
  };

  const handleEditExam = async (examItem) => {
    setLoadingExamId(examItem.exam_id);
    setError("");
    setNotice("");
    try {
      const res = await apiRequest(`/admin/exams/${encodeURIComponent(examItem.exam_id)}`, {
        onUnauthorized: () => navigate("/", { replace: true }),
      });
      const detail = res?.exam || res;
      if (!detail || !detail.exam_id) {
        throw new Error("Received invalid exam payload from server.");
      }

      const rawQuestions = Array.isArray(detail.questions) ? detail.questions : [];
      const mappedQuestions =
        rawQuestions.length > 0
          ? rawQuestions.map((q) => {
              const qType = q.question_type || "mcq_single";
              const meta = q.metadata || {};
              const rawOpts = Array.isArray(q.options) ? q.options.map((o) => String(o)) : [];
              const paddedOpts =
                rawOpts.length >= MIN_OPTIONS
                  ? rawOpts.slice(0, MAX_OPTIONS)
                  : [...rawOpts, ...Array(MIN_OPTIONS - rawOpts.length).fill("")];
              const safeCorrect = Math.max(
                0,
                Math.min(paddedOpts.length - 1, Number(q.correct_index) || 0)
              );
              const rawMulti = Array.isArray(meta.correct_indices) ? meta.correct_indices : [0];
              return {
                uid: nextQuestionUid(),
                question: String(q.question || q.prompt || ""),
                question_type: qType,
                points: Number(q.points ?? 1),
                options: paddedOpts,
                correct_index: safeCorrect,
                correct_indices: rawMulti,
                expected_keywords: Array.isArray(meta.expected_keywords)
                  ? meta.expected_keywords.join(", ")
                  : "",
                case_sensitive: Boolean(meta.case_sensitive),
                rubric: String(meta.rubric || ""),
                max_length: Number(meta.max_length || 2000),
                instructions: String(meta.instructions || ""),
                allowed_extensions: Array.isArray(meta.allowed_extensions)
                  ? meta.allowed_extensions.join(", ")
                  : ".pdf, .txt, .py, .zip",
                max_file_mb: Number(meta.max_file_mb || 5),
                language: String(meta.language || "python"),
                starter_code: String(meta.starter_code || ""),
                test_cases: Array.isArray(meta.test_cases) ? meta.test_cases : [],
              };
            })
          : [createBlankQuestion()];

      setEditingExamId(detail.exam_id);
      setExamForm({
        exam_id: detail.exam_id,
        title: String(detail.title || ""),
        description: String(detail.description || ""),
        duration_minutes: Math.max(1, Math.round((Number(detail.duration_seconds) || 1800) / 60)),
        pool_size: detail.pool_size !== null && detail.pool_size !== undefined ? String(detail.pool_size) : "",
        shuffle_options: Boolean(detail.shuffle_options),
        questions: mappedQuestions,
      });

      builderRef.current?.scrollIntoView?.({ behavior: "smooth", block: "start" });
    } catch (err) {
      setError(err.message || `Failed to load exam "${examItem.exam_id}" for editing.`);
    } finally {
      setLoadingExamId(null);
    }
  };

  const buildValidatedExamPayload = () => {
    const rawId = editingExamId || examForm.exam_id;
    const cleanedId = String(rawId || "")
      .trim()
      .toLowerCase()
      .replace(/\s+/g, "_");

    if (!EXAM_ID_PATTERN.test(cleanedId)) {
      throw new Error(
        "Exam ID must be 2–64 characters starting with a lowercase letter or digit (only a-z, 0-9, _ and - allowed)."
      );
    }

    if (!editingExamId && exams.some((ex) => ex.exam_id === cleanedId)) {
      throw new Error(
        `An exam with ID "${cleanedId}" already exists. Edit the existing exam or choose a unique Exam ID.`
      );
    }

    const cleanedTitle = examForm.title.trim();
    if (!cleanedTitle) {
      throw new Error("Exam title is required.");
    }

    const mins = Number(examForm.duration_minutes);
    if (!Number.isFinite(mins) || mins < 1 || mins > 240) {
      throw new Error("Duration must be between 1 and 240 minutes.");
    }

    let poolSize = null;
    if (String(examForm.pool_size || "").trim() !== "") {
      const parsedPool = Number(examForm.pool_size);
      if (!Number.isInteger(parsedPool) || parsedPool < 1) {
        throw new Error("Question pool size must be a positive whole number.");
      }
      poolSize = parsedPool;
    }

    if (!examForm.questions.length) {
      throw new Error("At least one question is required.");
    }

    const normalizedQuestions = examForm.questions.map((q, qIdx) => {
      const prompt = q.question.trim();
      if (!prompt) {
        throw new Error(`Question ${qIdx + 1}: question prompt is required.`);
      }

      const qType = q.question_type || "mcq_single";
      const pts = Number(q.points ?? 1);
      if (!Number.isInteger(pts) || pts < 1 || pts > 1000) {
        throw new Error(`Question ${qIdx + 1}: points must be a whole number between 1 and 1000.`);
      }

      if (qType === "mcq_single") {
        const indexedOpts = q.options
          .map((opt, idx) => ({ text: opt.trim(), idx }))
          .filter((item) => item.text.length > 0);

        if (indexedOpts.length < MIN_OPTIONS) {
          throw new Error(`Question ${qIdx + 1}: please provide at least 2 non-empty options.`);
        }

        const mappedCorrectIndex = indexedOpts.findIndex(
          (item) => item.idx === Number(q.correct_index)
        );
        if (mappedCorrectIndex === -1) {
          throw new Error(
            `Question ${qIdx + 1}: the option marked as the correct answer cannot be blank.`
          );
        }

        return {
          question: prompt,
          question_type: "mcq_single",
          points: pts,
          options: indexedOpts.map((item) => item.text),
          correct_index: mappedCorrectIndex,
        };
      }

      if (qType === "mcq_multi") {
        const indexedOpts = q.options
          .map((opt, idx) => ({ text: opt.trim(), idx }))
          .filter((item) => item.text.length > 0);

        if (indexedOpts.length < MIN_OPTIONS) {
          throw new Error(`Question ${qIdx + 1}: please provide at least 2 non-empty options.`);
        }

        const selectedIndices = Array.isArray(q.correct_indices) ? q.correct_indices : [];
        const mappedIndices = indexedOpts
          .map((item, newIdx) => (selectedIndices.includes(item.idx) ? newIdx : -1))
          .filter((i) => i !== -1);

        if (mappedIndices.length === 0) {
          throw new Error(
            `Question ${qIdx + 1}: select at least one non-blank option as correct.`
          );
        }

        return {
          question: prompt,
          question_type: "mcq_multi",
          points: pts,
          options: indexedOpts.map((item) => item.text),
          metadata: { correct_indices: mappedIndices },
        };
      }

      if (qType === "short_answer") {
        const keywords = String(q.expected_keywords || "")
          .split(",")
          .map((k) => k.trim())
          .filter(Boolean);
        return {
          question: prompt,
          question_type: "short_answer",
          points: pts,
          metadata: {
            expected_keywords: keywords,
            case_sensitive: Boolean(q.case_sensitive),
            rubric: String(q.rubric || "").trim(),
            max_length: Number(q.max_length || 2000),
          },
        };
      }

      if (qType === "exercise_upload") {
        const exts = String(q.allowed_extensions || "")
          .split(",")
          .map((e) => e.trim())
          .filter(Boolean);
        return {
          question: prompt,
          question_type: "exercise_upload",
          points: pts,
          metadata: {
            instructions: String(q.instructions || "").trim(),
            allowed_extensions: exts,
            max_file_mb: Number(q.max_file_mb || 5),
          },
        };
      }

      return {
        question: prompt,
        question_type: "coding",
        points: pts,
        metadata: {
          language: String(q.language || "python").trim() || "python",
          starter_code: String(q.starter_code || ""),
          test_cases: Array.isArray(q.test_cases) ? q.test_cases : [],
        },
      };
    });

    const payload = {
      exam_id: cleanedId,
      title: cleanedTitle,
      description: examForm.description.trim(),
      duration_seconds: Math.round(mins * 60),
      questions: normalizedQuestions,
    };
    if (poolSize !== null) {
      payload.pool_size = poolSize;
    }
    if (examForm.shuffle_options) {
      payload.shuffle_options = true;
    }
    return payload;
  };

  const persistExamPayload = async (payload, { isEdit, force = false }) => {
    setSavingExam(true);
    setError("");
    setNotice("");
    try {
      const endpoint = isEdit
        ? `/admin/exams/${encodeURIComponent(payload.exam_id)}`
        : "/admin/exams";
      const method = isEdit ? "PUT" : "POST";
      const body = isEdit
        ? { ...payload, is_active: true, ...(force ? { force: true } : {}) }
        : payload;

      const res = await apiRequest(endpoint, {
        method,
        body,
        onUnauthorized: () => navigate("/", { replace: true }),
      });

      const saved = res?.exam || res || payload;
      const actionVerb = isEdit ? "Updated" : "Created";
      setNotice(
        `${actionVerb} exam "${saved.title || payload.title}" (${saved.exam_id || payload.exam_id}) with ${payload.questions.length} question${payload.questions.length === 1 ? "" : "s"}.`
      );
      setPendingForceUpdate(null);
      handleResetBuilder();
      await fetchExams();
    } catch (err) {
      if (isEdit && !force && (err.status === 409 || err.code === "ONGOING_ATTEMPTS")) {
        setPendingForceUpdate({
          payload,
          message:
            err.message ||
            "Students currently have ongoing attempts on this exam. Force-updating will replace the active question set immediately.",
        });
        return;
      }
      setError(err.message || "Failed to save exam.");
    } finally {
      setSavingExam(false);
    }
  };

  const handleSaveExamForm = async (e) => {
    e.preventDefault();
    let payload;
    try {
      payload = buildValidatedExamPayload();
    } catch (validationErr) {
      setNotice("");
      setError(validationErr.message);
      return;
    }
    await persistExamPayload(payload, { isEdit: Boolean(editingExamId), force: false });
  };

  const handleConfirmForceUpdate = async () => {
    if (!pendingForceUpdate) return;
    await persistExamPayload(pendingForceUpdate.payload, { isEdit: true, force: true });
  };

  const handleConfirmArchive = async () => {
    if (!archiveTarget) return;
    setArchivingExam(true);
    setError("");
    setNotice("");
    try {
      await apiRequest(`/admin/exams/${encodeURIComponent(archiveTarget.exam_id)}`, {
        method: "DELETE",
        onUnauthorized: () => navigate("/", { replace: true }),
      });
      setNotice(`Archived exam "${archiveTarget.title}" (${archiveTarget.exam_id}).`);
      if (editingExamId === archiveTarget.exam_id) {
        handleResetBuilder();
      }
      setArchiveTarget(null);
      await fetchExams();
    } catch (err) {
      setError(err.message || "Failed to archive exam.");
      setArchiveTarget(null);
    } finally {
      setArchivingExam(false);
    }
  };

  const handleExportCsv = async () => {
    try {
      setError("");
      const params = new URLSearchParams();
      if (filter !== "ALL") {
        params.set("status", filter);
      }
      if (debouncedSearch) {
        params.set("search", debouncedSearch);
      }
      const query = params.toString();
      const res = await fetch(`${API_BASE}/admin/attempts/export${query ? `?${query}` : ""}`, {
        headers: authHeaders(),
      });
      if (res.status === 401 || res.status === 403) {
        if (res.status === 401) clearAuth();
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
      setTimeout(() => URL.revokeObjectURL(url), 1000);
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
      await fetchAttempts({ silent: true, forceSummary: true });
    } catch (err) {
      setError(err.message || "Failed to check abandoned sessions.");
    } finally {
      setFlagging(false);
    }
  };

  const handleFilterChange = (nextFilter) => {
    setFilter(nextFilter);
    setPage(1);
  };

  const handleTabKeyDown = (e) => {
    if (e.key === "ArrowRight" || e.key === "ArrowLeft") {
      e.preventDefault();
      if (activeTab === "SESSIONS") {
        setActiveTab("EXAMS");
        examsTabRef.current?.focus();
      } else {
        setActiveTab("SESSIONS");
        sessionsTabRef.current?.focus();
      }
    }
  };

  const counts = useMemo(() => {
    const map = {
      ALL: Math.max(summaryAttempts.length, unfilteredTotal),
      ONGOING: 0,
      FLAGGED: 0,
      TERMINATED: 0,
      COMPLETED: 0,
    };
    for (const a of summaryAttempts) {
      if (map[a.status] !== undefined) map[a.status] += 1;
    }
    return map;
  }, [summaryAttempts, unfilteredTotal]);

  const avgScore = useMemo(() => {
    const graded = summaryAttempts.filter((a) => a.submission && a.submission.total_questions > 0);
    if (graded.length === 0) return null;
    const sum = graded.reduce((acc, a) => acc + a.submission.percentage, 0);
    return Math.round((sum / graded.length) * 10) / 10;
  }, [summaryAttempts]);

  const totalPages = Math.max(1, Math.ceil(totalCount / PAGE_SIZE));
  const showingStart = totalCount === 0 || attempts.length === 0 ? 0 : (page - 1) * PAGE_SIZE + 1;
  const showingEnd =
    totalCount === 0 || attempts.length === 0
      ? 0
      : Math.min(totalCount, (page - 1) * PAGE_SIZE + attempts.length);

  return (
    <div className="page-shell">
      <a href="#admin-main" className="skip-link visually-hidden">
        Skip to main content
      </a>
      <AppHeader
        sectionLabel="Admin Console"
        brandTo="/admin"
        leftSlot={
          <button
            type="button"
            className="btn btn--secondary btn--sm admin-mobile-toggle"
            aria-expanded={sidebarOpen}
            aria-controls="admin-sidebar-nav"
            onClick={() => setSidebarOpen((v) => !v)}
          >
            {sidebarOpen ? "Close" : "Menu"}
          </button>
        }
      />

      <div className="admin-layout">
        <aside
          id="admin-sidebar-nav"
          className={`admin-sidebar ${sidebarOpen ? "admin-sidebar--open" : ""}`}
          aria-label="Admin workspace navigation"
        >
          <p className="admin-sidebar__section">Monitoring</p>
          <div role="tablist" aria-label="Admin console sections" onKeyDown={handleTabKeyDown} style={{ display: "grid", gap: "0.25rem" }}>
            <button
              ref={sessionsTabRef}
              id="admin-tab-sessions"
              type="button"
              role="tab"
              aria-selected={activeTab === "SESSIONS"}
              tabIndex={activeTab === "SESSIONS" ? 0 : -1}
              className={`admin-nav-btn ${activeTab === "SESSIONS" ? "admin-nav-btn--active" : ""}`}
              onClick={() => {
                setActiveTab("SESSIONS");
                setSidebarOpen(false);
              }}
            >
              <span>Sessions</span>
              <span className="admin-nav-count mono">{counts.ALL}</span>
            </button>

            <button
              ref={examsTabRef}
              id="admin-tab-exams"
              type="button"
              role="tab"
              aria-selected={activeTab === "EXAMS"}
              tabIndex={activeTab === "EXAMS" ? 0 : -1}
              className={`admin-nav-btn ${activeTab === "EXAMS" ? "admin-nav-btn--active" : ""}`}
              onClick={() => {
                setActiveTab("EXAMS");
                setSidebarOpen(false);
              }}
            >
              <span>Exam Management</span>
              <span className="admin-nav-count mono">{exams.length}</span>
            </button>
          </div>

          <p className="admin-sidebar__section" style={{ marginTop: "0.5rem" }}>
            Platform &amp; Compliance
          </p>
          <button
            type="button"
            className={`admin-nav-btn ${activeTab === "INTEGRATIONS" ? "admin-nav-btn--active" : ""}`}
            onClick={() => {
              setActiveTab("INTEGRATIONS");
              setSidebarOpen(false);
            }}
          >
            <span>Integrations</span>
            <span className="admin-nav-count mono">SDK / LTI</span>
          </button>
          <button
            type="button"
            className={`admin-nav-btn ${activeTab === "GOVERNANCE" ? "admin-nav-btn--active" : ""}`}
            onClick={() => {
              setActiveTab("GOVERNANCE");
              setSidebarOpen(false);
            }}
          >
            <span>Organizations &amp; Privacy</span>
          </button>
        </aside>

        <main id="admin-main" className="admin-content" tabIndex={-1}>
        <div className="page-title-row">
          <div>
            <h1 className="page-title">
              {activeTab === "EXAMS"
                ? "Assessments & Exam Builder"
                : activeTab === "INTEGRATIONS"
                ? "Partner API, SDK & LMS Integrations"
                : activeTab === "GOVERNANCE"
                ? "Organizations & Privacy Governance"
                : "Proctoring Overview"}
            </h1>
            <p className="page-subtitle">
              {activeTab === "EXAMS"
                ? "Publish, bulk-import, edit, and archive multi-format assessments."
                : activeTab === "INTEGRATIONS"
                ? "Manage external B2B partner API keys, webhooks, JS SDK embeds, and LTI 1.3 Advantage tools."
                : activeTab === "GOVERNANCE"
                ? "Configure tenant branding, proctoring sensitivity profiles, and GDPR retention policies."
                : "Audit active and completed exam sessions, academic scores, and integrity events."}
              {activeTab === "SESSIONS" && lastUpdated && (
                <span>
                  {" "}
                  • Updated{" "}
                  {lastUpdated.toLocaleTimeString([], {
                    hour: "2-digit",
                    minute: "2-digit",
                    second: "2-digit",
                  })}
                </span>
              )}
            </p>
          </div>

          {activeTab === "SESSIONS" && (
            <div className="header-actions" style={{ flexWrap: "wrap" }}>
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
                className="btn btn--secondary btn--sm"
                onClick={handleExportCsv}
              >
                Export CSV
              </button>
              <button
                type="button"
                className="btn btn--secondary btn--sm"
                onClick={() => {
                  fetchAttempts({ forceSummary: true });
                  fetchExams();
                  fetchPendingGrading();
                }}
                disabled={refreshing}
              >
                <RefreshIcon size={15} />
                <span>{refreshing ? "Refreshing..." : "Refresh"}</span>
              </button>
            </div>
          )}
        </div>

        {/* KPI SUMMARY STRIP — shown exclusively in Sessions monitoring view */}
        {activeTab === "SESSIONS" && (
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
        )}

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

        {activeTab === "INTEGRATIONS" ? (
          <div style={{ display: "grid", gap: "1rem" }}>
            <div className="audit-subtabs" role="tablist" aria-label="Integration types">
              <button
                type="button"
                role="tab"
                aria-selected={integrationsSubtab === "PARTNERS"}
                className={`audit-subtab ${integrationsSubtab === "PARTNERS" ? "audit-subtab--active" : ""}`}
                onClick={() => setIntegrationsSubtab("PARTNERS")}
              >
                Partner API &amp; SDK
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={integrationsSubtab === "LTI"}
                className={`audit-subtab ${integrationsSubtab === "LTI" ? "audit-subtab--active" : ""}`}
                onClick={() => setIntegrationsSubtab("LTI")}
              >
                LMS / LTI 1.3
              </button>
            </div>
            {integrationsSubtab === "PARTNERS" ? (
              <PartnerIntegrationsModal
                open
                inline
                onUnauthorized={() => navigate("/", { replace: true })}
              />
            ) : (
              <LtiPlatformsModal
                open
                inline
                exams={exams}
                onUnauthorized={() => navigate("/", { replace: true })}
              />
            )}
          </div>
        ) : activeTab === "GOVERNANCE" ? (
          <OrgGovernanceModal
            open
            inline
            onUnauthorized={() => navigate("/", { replace: true })}
          />
        ) : activeTab === "EXAMS" ? (
          <div role="tabpanel" aria-labelledby="admin-tab-exams" style={{ display: "grid", gap: "1.25rem" }}>
            {/* CONFIGURED EXAMS TABLE */}
            <section className="card" style={{ padding: "1.25rem" }}>
              <div
                style={{
                  display: "flex",
                  alignItems: "center",
                  justifyContent: "space-between",
                  gap: "0.75rem",
                  flexWrap: "wrap",
                  marginBottom: "0.875rem",
                }}
              >
                <div>
                  <h2 style={{ fontSize: "1.0625rem", margin: 0 }}>Configured Exams</h2>
                  <p style={{ fontSize: "0.8125rem", color: "var(--text-muted)", margin: "0.2rem 0 0" }}>
                    Manage active and archived assessments available to students during check-in.
                  </p>
                </div>
                <div style={{ display: "flex", alignItems: "center", gap: "0.5rem", flexWrap: "wrap" }}>
                  <button
                    type="button"
                    className="btn btn--secondary btn--sm"
                    onClick={() => setImportModalOpen(true)}
                  >
                    <PlusIcon size={14} />
                    <span>Import Questions</span>
                  </button>
                  {editingExamId && (
                    <button
                      type="button"
                      className="btn btn--secondary btn--sm"
                      onClick={handleResetBuilder}
                    >
                      <PlusIcon size={14} />
                      <span>New Exam</span>
                    </button>
                  )}
                </div>
              </div>

              <div className="table-wrapper" tabIndex={0} role="region" aria-labelledby="exams-table-caption">
                <table className="data-table data-table--responsive">
                  <caption id="exams-table-caption">
                    Configured assessment catalog ({exams.length} total)
                  </caption>
                  <thead>
                    <tr>
                      <th scope="col" style={{ width: "16%" }}>Exam ID</th>
                      <th scope="col" style={{ width: "44%" }}>Title</th>
                      <th scope="col">Duration</th>
                      <th scope="col">Questions</th>
                      <th scope="col">Status</th>
                      <th scope="col" className="cell-right">
                        Actions
                      </th>
                    </tr>
                  </thead>
                  <tbody>
                    {exams.length > 0 ? (
                      exams.map((ex) => {
                        const isActive = ex.is_active !== false;
                        const isEditingThis = editingExamId === ex.exam_id;
                        const isLoadingThis = loadingExamId === ex.exam_id;
                        return (
                          <tr key={ex.exam_id}>
                            <th scope="row" className="mono">
                              <span className="cell-truncate" title={ex.exam_id}>{ex.exam_id}</span>
                            </th>
                            <td data-label="Title">
                              <div className="cell-stack" style={{ maxWidth: 420 }}>
                                <span style={{ fontWeight: 600, color: "var(--text-primary)" }}>
                                  {ex.title}
                                </span>
                                {ex.description && (
                                  <span className="cell-wrap" style={{ fontSize: "0.78rem", color: "var(--text-muted)" }}>
                                    {ex.description}
                                  </span>
                                )}
                              </div>
                            </td>
                            <td data-label="Duration" className="mono">
                              {Math.max(1, Math.round((ex.duration_seconds || 0) / 60))} min
                            </td>
                            <td data-label="Questions" className="mono">
                              {ex.question_count}
                            </td>
                            <td data-label="Status">
                              <StatusBadge status={isActive ? "ACTIVE" : "ARCHIVED"} />
                            </td>
                            <td data-label="Actions" className="cell-right">
                              <div className="cell-actions">
                                <button
                                  type="button"
                                  className={`btn ${isEditingThis ? "btn--primary" : "btn--secondary"} btn--sm`}
                                  onClick={() => handleEditExam(ex)}
                                  disabled={isLoadingThis}
                                  aria-label={`Edit ${ex.title}`}
                                >
                                  <EditIcon size={14} />
                                  <span>{isLoadingThis ? "Loading..." : isEditingThis ? "Editing" : "Edit"}</span>
                                </button>
                                {isActive && (
                                  <button
                                    type="button"
                                    className="btn btn--danger-outline btn--sm"
                                    onClick={() => setArchiveTarget(ex)}
                                    aria-label={`Archive ${ex.title}`}
                                  >
                                    <ArchiveIcon size={14} />
                                    <span>Archive</span>
                                  </button>
                                )}
                              </div>
                            </td>
                          </tr>
                        );
                      })
                    ) : (
                      <tr>
                        <td
                          colSpan={6}
                          className="cell-empty"
                          style={{ textAlign: "center", padding: "1.75rem", color: "var(--text-muted)" }}
                        >
                          No exams configured yet. Use the builder below to publish your first exam.
                        </td>
                      </tr>
                    )}
                  </tbody>
                </table>
              </div>
            </section>

            {/* MULTI-QUESTION EXAM BUILDER */}
            <section ref={builderRef} className="card" style={{ padding: "1.25rem" }}>
              <div className="exam-builder-header">
                <div>
                  <h2 style={{ fontSize: "1.0625rem", margin: 0 }}>
                    {editingExamId ? `Edit Exam: ${editingExamId}` : "Multi-Question Exam Builder"}
                  </h2>
                  <p style={{ fontSize: "0.8125rem", color: "var(--text-muted)", margin: "0.2rem 0 0" }}>
                    {editingExamId
                      ? "Modify assessment metadata or question items. Saving an archived exam automatically reactivates it."
                      : "Author multi-format assessments combining MCQ, multi-select, written responses, sandboxed coding, and file exercises."}
                  </p>
                </div>

                <div style={{ display: "flex", alignItems: "center", gap: "0.5rem", flexWrap: "wrap" }}>
                  <span className="badge badge--ongoing mono">
                    {examForm.questions.length} Question{examForm.questions.length === 1 ? "" : "s"}
                  </span>
                  {editingExamId && (
                    <button
                      type="button"
                      className="btn btn--secondary btn--sm"
                      onClick={handleResetBuilder}
                      disabled={savingExam}
                    >
                      Cancel Edit
                    </button>
                  )}
                </div>
              </div>

              <form onSubmit={handleSaveExamForm} style={{ display: "grid", gap: "1rem" }}>
                <div className="exam-meta-grid">
                  <div className="form-field" style={{ marginBlockEnd: 0 }}>
                    <label htmlFor="builder-exam-id" className="form-label">
                      Exam ID
                    </label>
                    <input
                      id="builder-exam-id"
                      className="form-input mono"
                      placeholder="e.g. cs_midterm_2027"
                      value={examForm.exam_id}
                      onChange={(e) =>
                        setExamForm((prev) => ({ ...prev, exam_id: e.target.value }))
                      }
                      disabled={Boolean(editingExamId)}
                      required
                    />
                    <span className="form-hint">
                      {editingExamId
                        ? "Exam ID cannot be changed while editing."
                        : "Lowercase letters, digits, underscores, or hyphens (2–64 chars)."}
                    </span>
                  </div>

                  <div className="form-field" style={{ marginBlockEnd: 0 }}>
                    <label htmlFor="builder-exam-title" className="form-label">
                      Exam Title
                    </label>
                    <input
                      id="builder-exam-title"
                      className="form-input"
                      placeholder="e.g. Distributed Systems Midterm"
                      value={examForm.title}
                      onChange={(e) =>
                        setExamForm((prev) => ({ ...prev, title: e.target.value }))
                      }
                      required
                    />
                  </div>

                  <div className="form-field" style={{ marginBlockEnd: 0 }}>
                    <label htmlFor="builder-exam-duration" className="form-label">
                      Duration (minutes)
                    </label>
                    <input
                      id="builder-exam-duration"
                      type="number"
                      min={1}
                      max={240}
                      className="form-input mono"
                      value={examForm.duration_minutes}
                      onChange={(e) =>
                        setExamForm((prev) => ({ ...prev, duration_minutes: e.target.value }))
                      }
                      required
                    />
                  </div>
                </div>

                <div className="form-field" style={{ marginBlockEnd: 0 }}>
                  <label htmlFor="builder-exam-description" className="form-label">
                    Short Description (optional)
                  </label>
                  <input
                    id="builder-exam-description"
                    className="form-input"
                    placeholder="Topics covered and student instructions..."
                    value={examForm.description}
                    onChange={(e) =>
                      setExamForm((prev) => ({ ...prev, description: e.target.value }))
                    }
                  />
                </div>

                <div className="exam-meta-grid">
                  <div className="form-field" style={{ marginBlockEnd: 0 }}>
                    <label htmlFor="builder-exam-pool-size" className="form-label">
                      Question Pool Size (optional)
                    </label>
                    <input
                      id="builder-exam-pool-size"
                      type="number"
                      min={1}
                      className="form-input mono"
                      placeholder="All questions"
                      value={examForm.pool_size}
                      onChange={(e) =>
                        setExamForm((prev) => ({ ...prev, pool_size: e.target.value }))
                      }
                    />
                    <span className="form-hint">
                      When set &lt; total questions, each attempt draws a deterministic subset.
                    </span>
                  </div>

                  <div className="form-field" style={{ marginBlockEnd: 0, display: "flex", alignItems: "center" }}>
                    <label style={{ display: "inline-flex", alignItems: "center", gap: "0.5rem", fontSize: "0.875rem", cursor: "pointer" }}>
                      <input
                        id="builder-exam-shuffle"
                        type="checkbox"
                        checked={Boolean(examForm.shuffle_options)}
                        onChange={(e) =>
                          setExamForm((prev) => ({ ...prev, shuffle_options: e.target.checked }))
                        }
                      />
                      <span>Shuffle MCQ options per attempt</span>
                    </label>
                  </div>
                </div>

                {/* DYNAMIC QUESTIONS LIST */}
                <div className="question-builder-list">
                  {examForm.questions.map((q, qIdx) => {
                    const qType = q.question_type || "mcq_single";
                    return (
                    <div key={q.uid} className="question-editor-card">
                      <div className="question-editor-header">
                        <h3 className="question-editor-title">
                          <span className="badge badge--neutral mono">Q{qIdx + 1}</span>
                          <span>Question {qIdx + 1}</span>
                        </h3>

                        <div style={{ display: "flex", alignItems: "center", gap: "0.5rem", flexWrap: "wrap" }}>
                          <select
                            className="form-select"
                            aria-label={`Question ${qIdx + 1} Type`}
                            value={qType}
                            onChange={(e) =>
                              handleQuestionFieldChange(q.uid, "question_type", e.target.value)
                            }
                          >
                            <option value="mcq_single">Single Choice (MCQ)</option>
                            <option value="mcq_multi">Multi-Select (MCQ)</option>
                            <option value="short_answer">Short Answer</option>
                            <option value="exercise_upload">Exercise Upload</option>
                            <option value="coding">Coding (Auto-Graded)</option>
                          </select>

                          <label style={{ display: "inline-flex", alignItems: "center", gap: "0.35rem", fontSize: "0.8125rem" }}>
                            <span>Pts:</span>
                            <input
                              type="number"
                              min={1}
                              max={1000}
                              className="form-input mono"
                              style={{ width: 72, paddingBlock: "0.3rem" }}
                              aria-label={`Question ${qIdx + 1} Points`}
                              value={q.points ?? 1}
                              onChange={(e) =>
                                handleQuestionFieldChange(q.uid, "points", Number(e.target.value))
                              }
                            />
                          </label>

                          {examForm.questions.length > 1 && (
                            <button
                              type="button"
                              className="btn btn--danger-outline btn--sm"
                              onClick={() => handleRemoveQuestion(q.uid)}
                              aria-label={`Remove Question ${qIdx + 1}`}
                            >
                              <TrashIcon size={14} />
                              <span>Remove Question</span>
                            </button>
                          )}
                        </div>
                      </div>

                      <div className="form-field" style={{ marginBlockEnd: 0 }}>
                        <label htmlFor={`prompt-${q.uid}`} className="form-label">
                          Question {qIdx + 1} Prompt
                        </label>
                        <input
                          id={`prompt-${q.uid}`}
                          className="form-input"
                          placeholder={`Enter prompt for Question ${qIdx + 1}...`}
                          value={q.question}
                          onChange={(e) => handleQuestionPromptChange(q.uid, e.target.value)}
                          required
                        />
                      </div>

                      {(qType === "mcq_single" || qType === "mcq_multi") && (
                        <>
                          <div className="option-editor-list" role="group" aria-label={`Question ${qIdx + 1} answer options`}>
                            <div
                              style={{
                                display: "flex",
                                alignItems: "center",
                                justifyContent: "space-between",
                                gap: "0.5rem",
                                flexWrap: "wrap",
                              }}
                            >
                              <span className="form-label">
                                {qType === "mcq_multi"
                                  ? "Answer Options (check all correct answers)"
                                  : "Answer Options (select the radio button next to the correct answer)"}
                              </span>
                              <span className="form-hint mono">
                                {qType === "mcq_multi"
                                  ? `Correct: ${(q.correct_indices || []).map((i) => String.fromCharCode(65 + i)).join(", ") || "None"}`
                                  : `Correct: Option ${String.fromCharCode(65 + q.correct_index)}`}
                              </span>
                            </div>

                            {q.options.map((opt, optIdx) => {
                              const letter = String.fromCharCode(65 + optIdx);
                              const isCorrect =
                                qType === "mcq_multi"
                                  ? Array.isArray(q.correct_indices) && q.correct_indices.includes(optIdx)
                                  : Number(q.correct_index) === optIdx;
                              return (
                                <div
                                  key={`${q.uid}-opt-${optIdx}`}
                                  className={`option-editor-row ${isCorrect ? "option-editor-row--correct" : ""}`}
                                >
                                  {qType === "mcq_multi" ? (
                                    <input
                                      type="checkbox"
                                      className="option-correct-radio"
                                      checked={isCorrect}
                                      onChange={() => handleToggleCorrectIndex(q.uid, optIdx)}
                                      aria-label={`Mark Option ${letter} as correct answer for Question ${qIdx + 1}`}
                                      title={`Mark Option ${letter} as correct`}
                                    />
                                  ) : (
                                    <input
                                      type="radio"
                                      name={`correct-${q.uid}`}
                                      className="option-correct-radio"
                                      checked={isCorrect}
                                      onChange={() => handleCorrectIndexChange(q.uid, optIdx)}
                                      aria-label={`Mark Option ${letter} as correct answer for Question ${qIdx + 1}`}
                                      title={`Mark Option ${letter} as correct`}
                                    />
                                  )}
                                  <span className="option-letter-badge mono" aria-hidden="true">
                                    {letter}
                                  </span>
                                  <input
                                    className="option-editor-input"
                                    placeholder={`Option ${letter}${isCorrect ? " (Correct Answer)" : ""}`}
                                    aria-label={`Question ${qIdx + 1} Option ${letter}`}
                                    value={opt}
                                    onChange={(e) => handleOptionChange(q.uid, optIdx, e.target.value)}
                                    required={optIdx < MIN_OPTIONS}
                                  />
                                  {q.options.length > MIN_OPTIONS && (
                                    <button
                                      type="button"
                                      className="btn btn--ghost btn--sm option-remove-btn"
                                      onClick={() => handleRemoveOption(q.uid, optIdx)}
                                      aria-label={`Remove Option ${letter} from Question ${qIdx + 1}`}
                                      title={`Remove Option ${letter}`}
                                    >
                                      <TrashIcon size={14} />
                                    </button>
                                  )}
                                </div>
                              );
                            })}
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
                            {q.options.length < MAX_OPTIONS ? (
                              <button
                                type="button"
                                className="btn btn--secondary btn--sm"
                                onClick={() => handleAddOption(q.uid)}
                              >
                                <PlusIcon size={14} />
                                <span>Add Option ({q.options.length}/{MAX_OPTIONS})</span>
                              </button>
                            ) : (
                              <span className="form-hint">Maximum of {MAX_OPTIONS} options reached.</span>
                            )}

                            {qType === "mcq_single" && (
                              <label
                                style={{
                                  display: "inline-flex",
                                  alignItems: "center",
                                  gap: "0.5rem",
                                  fontSize: "0.8125rem",
                                  color: "var(--text-secondary)",
                                }}
                              >
                                <span>Correct Option:</span>
                                <select
                                  className="form-select"
                                  aria-label={`Correct option for Question ${qIdx + 1}`}
                                  value={q.correct_index}
                                  onChange={(e) => handleCorrectIndexChange(q.uid, Number(e.target.value))}
                                >
                                  {q.options.map((_, idx) => (
                                    <option key={idx} value={idx}>
                                      Option {String.fromCharCode(65 + idx)}
                                    </option>
                                  ))}
                                </select>
                              </label>
                            )}
                          </div>
                        </>
                      )}

                      {qType === "short_answer" && (
                        <div style={{ display: "grid", gap: "0.75rem" }}>
                          <div className="form-field" style={{ marginBlockEnd: 0 }}>
                            <label htmlFor={`keywords-${q.uid}`} className="form-label">
                              Expected Keywords (comma-separated; leave blank for manual grading)
                            </label>
                            <input
                              id={`keywords-${q.uid}`}
                              className="form-input"
                              placeholder="e.g. idempotent, stateless, REST"
                              value={q.expected_keywords || ""}
                              onChange={(e) =>
                                handleQuestionFieldChange(q.uid, "expected_keywords", e.target.value)
                              }
                            />
                          </div>
                          <div className="form-field" style={{ marginBlockEnd: 0 }}>
                            <label htmlFor={`rubric-${q.uid}`} className="form-label">
                              Grading Rubric (optional)
                            </label>
                            <textarea
                              id={`rubric-${q.uid}`}
                              className="form-textarea"
                              rows={2}
                              placeholder="Criteria for awarding partial or full credit..."
                              value={q.rubric || ""}
                              onChange={(e) =>
                                handleQuestionFieldChange(q.uid, "rubric", e.target.value)
                              }
                            />
                          </div>
                          <div style={{ display: "flex", gap: "1rem", alignItems: "center", flexWrap: "wrap" }}>
                            <label style={{ display: "inline-flex", alignItems: "center", gap: "0.4rem", fontSize: "0.8125rem" }}>
                              <input
                                type="checkbox"
                                checked={Boolean(q.case_sensitive)}
                                onChange={(e) =>
                                  handleQuestionFieldChange(q.uid, "case_sensitive", e.target.checked)
                                }
                              />
                              <span>Case-sensitive keyword match</span>
                            </label>
                            <label style={{ display: "inline-flex", alignItems: "center", gap: "0.4rem", fontSize: "0.8125rem" }}>
                              <span>Max Length:</span>
                              <input
                                type="number"
                                min={50}
                                max={20000}
                                className="form-input mono"
                                style={{ width: 96, paddingBlock: "0.25rem" }}
                                value={q.max_length || 2000}
                                onChange={(e) =>
                                  handleQuestionFieldChange(q.uid, "max_length", Number(e.target.value))
                                }
                              />
                            </label>
                          </div>
                        </div>
                      )}

                      {qType === "exercise_upload" && (
                        <div style={{ display: "grid", gap: "0.75rem" }}>
                          <div className="form-field" style={{ marginBlockEnd: 0 }}>
                            <label htmlFor={`instructions-${q.uid}`} className="form-label">
                              Exercise Instructions
                            </label>
                            <textarea
                              id={`instructions-${q.uid}`}
                              className="form-textarea"
                              rows={2}
                              placeholder="Describe deliverables and upload requirements..."
                              value={q.instructions || ""}
                              onChange={(e) =>
                                handleQuestionFieldChange(q.uid, "instructions", e.target.value)
                              }
                            />
                          </div>
                          <div className="exam-meta-grid">
                            <div className="form-field" style={{ marginBlockEnd: 0 }}>
                              <label htmlFor={`exts-${q.uid}`} className="form-label">
                                Allowed Extensions
                              </label>
                              <input
                                id={`exts-${q.uid}`}
                                className="form-input mono"
                                placeholder=".pdf, .txt, .py, .zip"
                                value={q.allowed_extensions || ""}
                                onChange={(e) =>
                                  handleQuestionFieldChange(q.uid, "allowed_extensions", e.target.value)
                                }
                              />
                            </div>
                            <div className="form-field" style={{ marginBlockEnd: 0 }}>
                              <label htmlFor={`maxmb-${q.uid}`} className="form-label">
                                Max File Size (MB)
                              </label>
                              <input
                                id={`maxmb-${q.uid}`}
                                type="number"
                                step="0.5"
                                min={0.5}
                                max={10}
                                className="form-input mono"
                                value={q.max_file_mb ?? 5}
                                onChange={(e) =>
                                  handleQuestionFieldChange(q.uid, "max_file_mb", Number(e.target.value))
                                }
                              />
                            </div>
                          </div>
                        </div>
                      )}

                      {qType === "coding" && (
                        <div style={{ display: "grid", gap: "0.75rem" }}>
                          <div className="form-field" style={{ marginBlockEnd: 0 }}>
                            <label htmlFor={`lang-${q.uid}`} className="form-label">
                              Language
                            </label>
                            <select
                              id={`lang-${q.uid}`}
                              className="form-select mono"
                              value={q.language || "python"}
                              onChange={(e) =>
                                handleQuestionFieldChange(q.uid, "language", e.target.value)
                              }
                            >
                              <option value="python">python</option>
                              <option value="javascript">javascript</option>
                              <option value="java">java</option>
                              <option value="cpp">cpp</option>
                            </select>
                          </div>
                          <div className="form-field" style={{ marginBlockEnd: 0 }}>
                            <label htmlFor={`starter-${q.uid}`} className="form-label">
                              Starter Code (optional)
                            </label>
                            <textarea
                              id={`starter-${q.uid}`}
                              className="form-textarea mono"
                              rows={4}
                              placeholder={"def solve():\n    pass"}
                              value={q.starter_code || ""}
                              onChange={(e) =>
                                handleQuestionFieldChange(q.uid, "starter_code", e.target.value)
                              }
                            />
                          </div>

                          <div style={{ display: "grid", gap: "0.625rem" }}>
                            <div
                              style={{
                                display: "flex",
                                alignItems: "center",
                                justifyContent: "space-between",
                                gap: "0.5rem",
                                flexWrap: "wrap",
                              }}
                            >
                              <span className="form-label" style={{ margin: 0 }}>
                                Test Cases ({(q.test_cases || []).length})
                              </span>
                              <button
                                type="button"
                                className="btn btn--secondary btn--sm"
                                onClick={() => handleAddTestCase(q.uid)}
                              >
                                <PlusIcon size={14} />
                                <span>Add Test Case</span>
                              </button>
                            </div>

                            {(q.test_cases || []).length === 0 ? (
                              <span className="form-hint">
                                No test cases added yet. Questions without test cases will require manual grading.
                              </span>
                            ) : (
                              (q.test_cases || []).map((tc, tcIdx) => (
                                <div key={`${q.uid}-tc-${tcIdx}`} className="code-test-card">
                                  <div className="code-test-card-header">
                                    <span className="badge badge--neutral mono">
                                      Test Case #{tcIdx + 1}
                                    </span>
                                    <div style={{ display: "flex", alignItems: "center", gap: "0.75rem" }}>
                                      <label
                                        style={{
                                          display: "inline-flex",
                                          alignItems: "center",
                                          gap: "0.35rem",
                                          fontSize: "0.8125rem",
                                        }}
                                      >
                                        <input
                                          type="checkbox"
                                          checked={Boolean(tc.is_hidden)}
                                          aria-label={`Question ${qIdx + 1} Test Case ${tcIdx + 1} Hidden`}
                                          onChange={(e) =>
                                            handleTestCaseChange(
                                              q.uid,
                                              tcIdx,
                                              "is_hidden",
                                              e.target.checked
                                            )
                                          }
                                        />
                                        <span>Hidden</span>
                                      </label>
                                      <button
                                        type="button"
                                        className="btn btn--ghost btn--sm"
                                        onClick={() => handleRemoveTestCase(q.uid, tcIdx)}
                                        aria-label={`Remove Test Case ${tcIdx + 1} from Question ${qIdx + 1}`}
                                      >
                                        <TrashIcon size={14} />
                                      </button>
                                    </div>
                                  </div>

                                  <div className="code-io-grid">
                                    <div className="form-field" style={{ marginBlockEnd: 0 }}>
                                      <label
                                        htmlFor={`tc-in-${q.uid}-${tcIdx}`}
                                        className="form-label"
                                      >
                                        Input (stdin)
                                      </label>
                                      <textarea
                                        id={`tc-in-${q.uid}-${tcIdx}`}
                                        className="form-textarea mono"
                                        rows={2}
                                        aria-label={`Question ${qIdx + 1} Test Case ${tcIdx + 1} Input`}
                                        value={tc.input || ""}
                                        onChange={(e) =>
                                          handleTestCaseChange(q.uid, tcIdx, "input", e.target.value)
                                        }
                                      />
                                    </div>

                                    <div className="form-field" style={{ marginBlockEnd: 0 }}>
                                      <label
                                        htmlFor={`tc-out-${q.uid}-${tcIdx}`}
                                        className="form-label"
                                      >
                                        Expected Output (stdout)
                                      </label>
                                      <textarea
                                        id={`tc-out-${q.uid}-${tcIdx}`}
                                        className="form-textarea mono"
                                        rows={2}
                                        aria-label={`Question ${qIdx + 1} Test Case ${tcIdx + 1} Expected Output`}
                                        value={tc.expected_output || ""}
                                        onChange={(e) =>
                                          handleTestCaseChange(
                                            q.uid,
                                            tcIdx,
                                            "expected_output",
                                            e.target.value
                                          )
                                        }
                                      />
                                    </div>
                                  </div>
                                </div>
                              ))
                            )}
                          </div>
                        </div>
                      )}
                    </div>
                  );
                  })}
                </div>

                <div
                  style={{
                    display: "flex",
                    alignItems: "center",
                    justifyContent: "space-between",
                    gap: "0.75rem",
                    flexWrap: "wrap",
                    paddingTop: "0.5rem",
                    borderTop: "1px solid var(--border)",
                  }}
                >
                  <button
                    type="button"
                    className="btn btn--secondary"
                    onClick={handleAddQuestion}
                    disabled={savingExam}
                  >
                    <PlusIcon size={16} />
                    <span>Add Question</span>
                  </button>

                  <div style={{ display: "flex", alignItems: "center", gap: "0.625rem", flexWrap: "wrap" }}>
                    {editingExamId && (
                      <button
                        type="button"
                        className="btn btn--ghost"
                        onClick={handleResetBuilder}
                        disabled={savingExam}
                      >
                        Cancel
                      </button>
                    )}
                    <button type="submit" className="btn btn--primary" disabled={savingExam}>
                      {savingExam
                        ? "Saving Exam..."
                        : editingExamId
                        ? "Update Exam"
                        : "Save Exam"}
                    </button>
                  </div>
                </div>
              </form>
            </section>
          </div>
        ) : (
          <div role="tabpanel" aria-labelledby="admin-tab-sessions">
            {/* FILTER & SEARCH TOOLBAR */}
            <div className="toolbar">
              <div className="filter-tabs" role="group" aria-label="Filter sessions by status">
                {FILTER_OPTIONS.map((opt) => (
                  <button
                    key={opt}
                    type="button"
                    className={`filter-tab ${filter === opt ? "filter-tab--active" : ""}`}
                    aria-pressed={filter === opt}
                    onClick={() => handleFilterChange(opt)}
                  >
                    <span>{opt === "ALL" ? "All" : opt.charAt(0) + opt.slice(1).toLowerCase()}</span>
                    <span className="filter-count mono">{counts[opt]}</span>
                  </button>
                ))}
                <button
                  type="button"
                  className={`filter-tab ${pendingGradingOnly ? "filter-tab--active" : ""}`}
                  aria-pressed={pendingGradingOnly}
                  onClick={() => {
                    setPendingGradingOnly((prev) => !prev);
                    setPage(1);
                  }}
                >
                  <span>Pending Grading</span>
                  <span className="filter-count mono">{pendingGradingCount}</span>
                </button>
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
                  Exam sessions ({totalCount} matching)
                </caption>
                <thead>
                  <tr>
                    <th scope="col">Student</th>
                    <th scope="col">Exam</th>
                    <th scope="col">Score</th>
                    <th scope="col">Started</th>
                    <th scope="col">Status</th>
                    <th scope="col">Risk Score</th>
                    <th scope="col">Telemetry &amp; Summary</th>
                    <th scope="col" className="cell-right">
                      Action
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {loading ? (
                    <tr>
                      <td
                        colSpan={8}
                        className="cell-empty"
                        style={{ textAlign: "center", padding: "2.5rem", color: "var(--text-muted)" }}
                      >
                        Loading exam sessions...
                      </td>
                    </tr>
                  ) : attempts.length > 0 ? (
                    attempts.map((a) => {
                      const framesCount = Number(a.frames_analyzed ?? 0);
                      const isZeroTelemetryClosed = a.status !== "ONGOING" && framesCount === 0;
                      const isReviewed = Boolean(a.reviewed_by || a.reviewed_at);

                      return (
                        <tr key={a.id}>
                          <th scope="row">
                            <div style={{ display: "flex", flexDirection: "column", minWidth: 0 }}>
                              <span className="cell-truncate" title={a.user_id || "Unknown"}>
                                {a.user_id || "Unknown"}
                              </span>
                              <span
                                className="mono"
                                style={{
                                  fontSize: "0.75rem",
                                  color: "var(--text-muted)",
                                  fontWeight: 500,
                                }}
                              >
                                Session #{a.id}
                              </span>
                            </div>
                          </th>
                          <td data-label="Exam">
                            <span
                              className="mono cell-truncate"
                              style={{ fontSize: "0.8125rem", maxWidth: 165 }}
                              title={a.exam_id}
                            >
                              {a.exam_id}
                            </span>
                          </td>
                          <td data-label="Score">
                            {a.submission ? (
                              <div className="cell-stack">
                                <span className="mono" style={{ fontWeight: 600 }}>
                                  {a.submission.max_points !== undefined &&
                                  a.submission.max_points !== a.submission.total_questions
                                    ? `${a.submission.earned_points}/${a.submission.max_points} pts`
                                    : `${a.submission.score}/${a.submission.total_questions}`}{" "}
                                  <span style={{ color: "var(--text-muted)", fontWeight: 500 }}>
                                    ({a.submission.percentage}%)
                                  </span>
                                </span>
                                {a.submission.grading_status === "pending_review" && (
                                  <span className="badge badge--flagged">Pending Grading</span>
                                )}
                              </div>
                            ) : (
                              <span style={{ color: "var(--text-muted)" }}>—</span>
                            )}
                          </td>
                          <td data-label="Started" style={{ whiteSpace: "nowrap" }}>
                            {formatDateTime(a.started_at)}
                          </td>
                          <td data-label="Status">
                            <div className="session-meta-chips">
                              <StatusBadge status={a.status} />
                              {isReviewed && (
                                <span
                                  className="badge badge--reviewed"
                                  title={
                                    a.reviewed_by
                                      ? `Reviewed by ${a.reviewed_by}`
                                      : "Reviewed by proctor"
                                  }
                                >
                                  Reviewed
                                </span>
                              )}
                            </div>
                          </td>
                          <td data-label="Risk Score">
                            <RiskMeter score={a.cheating_score} />
                          </td>
                          <td data-label="Telemetry & Summary">
                            <div className="cell-stack">
                              <span className="cell-stack-text">{a.flag_reason || "—"}</span>
                              <div className="session-meta-chips">
                                <span
                                  className={`telemetry-pill mono ${
                                    isZeroTelemetryClosed ? "telemetry-pill--warn" : ""
                                  }`}
                                  title="Webcam frames analyzed by proctoring pipeline"
                                >
                                  {framesCount} frame{framesCount === 1 ? "" : "s"}
                                </span>
                                {a.event_count > 0 && (
                                  <span className="telemetry-pill mono">
                                    {a.event_count} event{a.event_count === 1 ? "" : "s"}
                                  </span>
                                )}
                                {a.liveness_verified && (
                                  <span
                                    className="telemetry-pill"
                                    style={{ color: "var(--success)" }}
                                  >
                                    Liveness OK
                                  </span>
                                )}
                              </div>
                            </div>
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
                      );
                    })
                  ) : (
                    <tr>
                      <td
                        colSpan={8}
                        className="cell-empty"
                        style={{ textAlign: "center", padding: "2.5rem", color: "var(--text-muted)" }}
                      >
                        {counts.ALL === 0 && filter === "ALL" && !debouncedSearch
                          ? "No exam sessions have been recorded yet."
                          : "No sessions match your current filter or search query."}
                      </td>
                    </tr>
                  )}
                </tbody>
              </table>
            </div>

            {/* SERVER-SIDE PAGINATION BAR */}
            <nav className="pagination-bar" aria-label="Exam sessions pagination">
              <span className="pagination-info">
                {totalCount > 0 ? (
                  <>
                    Showing <strong className="mono">{showingStart}</strong>–
                    <strong className="mono">{showingEnd}</strong> of{" "}
                    <strong className="mono">{totalCount}</strong> session
                    {totalCount === 1 ? "" : "s"}
                  </>
                ) : (
                  "Showing 0 of 0 sessions"
                )}
              </span>

              <div className="pagination-controls">
                <span className="pagination-info mono" style={{ marginInlineEnd: "0.25rem" }}>
                  Page {page} of {totalPages}
                </span>
                <button
                  type="button"
                  className="btn btn--secondary btn--sm"
                  onClick={() => setPage((p) => Math.max(1, p - 1))}
                  disabled={page <= 1 || loading}
                >
                  <ChevronLeftIcon size={15} />
                  <span>Previous</span>
                </button>
                <button
                  type="button"
                  className="btn btn--secondary btn--sm"
                  onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
                  disabled={page >= totalPages || loading}
                >
                  <span>Next</span>
                  <ChevronRightIcon size={15} />
                </button>
              </div>
            </nav>
          </div>
        )}
        </main>
      </div>

      {/* ARCHIVE EXAM CONFIRMATION DIALOG */}
      <ConfirmDialog
        open={Boolean(archiveTarget)}
        title="Archive this exam?"
        description={
          archiveTarget
            ? `Archiving "${archiveTarget.title}" (${archiveTarget.exam_id}) removes it from the active student check-in catalog. Historical attempts and grades remain intact, and you can reactivate it later by editing and saving it.`
            : ""
        }
        confirmLabel="Archive Exam"
        cancelLabel="Keep Active"
        confirmVariant="danger"
        busy={archivingExam}
        onConfirm={handleConfirmArchive}
        onCancel={() => {
          if (!archivingExam) setArchiveTarget(null);
        }}
      />

      {/* 409 ONGOING ATTEMPTS FORCE-UPDATE CONFIRMATION DIALOG */}
      <ConfirmDialog
        open={Boolean(pendingForceUpdate)}
        title="Active exam sessions in progress"
        description={
          pendingForceUpdate?.message ||
          "Students are currently taking this exam. Do you want to force-update the exam questions and metadata anyway?"
        }
        confirmLabel="Force Update Exam"
        cancelLabel="Cancel"
        confirmVariant="danger"
        busy={savingExam}
        onConfirm={handleConfirmForceUpdate}
        onCancel={() => {
          if (!savingExam) setPendingForceUpdate(null);
        }}
      />
      {/* BULK IMPORT QUESTIONS MODAL */}
      {importModalOpen && (
        <ExamImportModal
          open={importModalOpen}
          exams={exams}
          onClose={() => setImportModalOpen(false)}
          onUnauthorized={() => navigate("/", { replace: true })}
          onImported={async (result) => {
            setImportModalOpen(false);
            const count = result?.imported_count ?? result?.exam?.question_count ?? 0;
            const targetTitle = result?.exam?.title || result?.exam?.exam_id || "exam";
            const verb =
              result?.mode === "append"
                ? "Appended"
                : result?.mode === "replace"
                ? "Replaced questions in"
                : "Imported";
            setError("");
            setNotice(
              `${verb} "${targetTitle}" (${count} question${count === 1 ? "" : "s"} from ${result?.format_detected || "file"}).`
            );
            await fetchExams();
          }}
        />
      )}
      {/* PARTNER API & EMBEDDABLE SDK MODAL */}
      {partnerModalOpen && (
        <PartnerIntegrationsModal
          open={partnerModalOpen}
          onClose={() => setPartnerModalOpen(false)}
          onUnauthorized={() => navigate("/", { replace: true })}
        />
      )}
      {/* LMS / LTI 1.3 MODAL */}
      {ltiModalOpen && (
        <LtiPlatformsModal
          open={ltiModalOpen}
          exams={exams}
          onClose={() => setLtiModalOpen(false)}
          onUnauthorized={() => navigate("/", { replace: true })}
        />
      )}
      {/* ORGANIZATIONS & PRIVACY GOVERNANCE MODAL */}
      {orgModalOpen && (
        <OrgGovernanceModal
          open={orgModalOpen}
          onClose={() => setOrgModalOpen(false)}
          onUnauthorized={() => navigate("/", { replace: true })}
        />
      )}
    </div>
  );
}