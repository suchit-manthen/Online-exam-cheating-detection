import { useCallback, useEffect, useRef, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { apiRequest } from "../config/api";
import { setAuth } from "../utils/auth";
import "./Landing.css";

export const THEME_STORAGE_KEY = "secureexam_landing_theme";
const GITHUB_URL = "https://github.com/suchit-manthen/Online-exam-cheating-detection";

const NAV_LINKS = [
  { id: "telemetry", label: "Live Telemetry" },
  { id: "capabilities", label: "Capabilities" },
  { id: "platforms", label: "For Platforms" },
  { id: "architecture", label: "Architecture" },
];

/* Base geometry of the face-mesh wireframe (SVG viewBox 0 0 260 200). */
const IRIS_L = { x: 107, y: 86 };
const IRIS_R = { x: 153, y: 86 };

const SCENARIOS = {
  reading: {
    label: "Normal Reading",
    tone: "ok",
    badge: "CLEAN · 0 / 30 PTS",
    yaw: "+0.03 (CENTER)",
    iris: "0.50 (ON-SCREEN)",
    dwell: "0.0s / 3.0s",
    tier: "NONE",
    verdict: "Normal reading across screen options — gaze suppressed while the candidate interacts with the UI.",
    status: "Move cursor to test tracking",
    flag: "UI_ACTIVE: true",
    pose: { tx: 0, ty: 0, ix: -2, iy: 0 },
  },
  scratch: {
    label: "Head Scratch (2.5s)",
    tone: "ok",
    badge: "FILTERED · 0 / 30 PTS",
    yaw: "OCCLUDED",
    iris: "OCCLUDED",
    dwell: "2.5s / 4.0s",
    tier: "IGNORED (BRIEF)",
    verdict: "Hand-over-face lasted 2.5s (< 4.0s NO_FACE dwell). Zero penalty logged; quiet identity re-check queued.",
    status: "Brief occlusion filtered cleanly",
    flag: "UI_ACTIVE: false",
    pose: { tx: 0, ty: 2, ix: 0, iy: 0 },
  },
  lookaway: {
    label: "Look Away (4s)",
    tone: "warn",
    badge: "SOFT LOG · +2 PTS",
    yaw: "+0.22 (LOOKING_LEFT)",
    iris: "0.18 (OFF-SCREEN)",
    dwell: "4.1s / 3.0s ✓",
    tier: "SOFT (REVIEW ONLY)",
    verdict: "Sustained look-away > 3.0s. Snapshot captured for admin review — soft signals never auto-terminate.",
    status: "Snapshot saved · 1 in 5m window",
    flag: "UI_ACTIVE: false",
    pose: { tx: 14, ty: 2, ix: 6, iy: 0 },
  },
  phone: {
    label: "Phone on Screen",
    tone: "err",
    badge: "HARD BREACH · +5 PTS",
    yaw: "+0.06 (DOWN)",
    iris: "0.52 (DOWN)",
    dwell: "2/2 FRAMES ✓",
    tier: "HARD VIOLATION",
    verdict: "YOLO11 detected a cell phone (conf 0.91). Snapshot saved + HMAC-signed webhook dispatched to the partner LMS.",
    status: "PHONE_DETECTED · Evidence stored",
    flag: "WEBHOOK: FIRED",
    pose: { tx: 2, ty: 6, ix: 3, iy: 2.5 },
  },
};

const CODE_TABS = {
  sdk: {
    label: "JS SDK",
    file: "partner-exam.html",
    code: `<!-- Drop into any external exam platform -->
<script src="https://api.secureexam.app/sdk/secureexam-proctor.js"></script>
<script>
  const proctor = await SecureExamProctor.start({
    apiBaseUrl: "https://api.secureexam.app",
    sessionToken: partnerSession.session_token,
    attemptId: partnerSession.attempt_id,
    onWarning: (evt) => showBanner(evt.confirmed_event),
    onTerminated: (res) => lockExam(res.termination_reason),
  });
</script>`,
  },
  webhook: {
    label: "Webhooks",
    file: "POST /webhooks/secureexam",
    code: `POST https://partner-lms.com/webhooks/secureexam
X-SecureExam-Event: session.flagged
X-SecureExam-Signature: t=1798532901,v1=8d94f3a1c2e7b...

{
  "attempt_id": 409,
  "external_session_id": "exam_run_9821",
  "status": "FLAGGED",
  "cheating_score": 18,
  "report_url": "/report/eyJhbGciOiJIUzI1NiJ9..."
}`,
  },
  lti: {
    label: "LTI 1.3",
    file: "lti-advantage.http",
    code: `// 1. Register Tool JWKS in Canvas / Moodle / Blackboard
GET  /lti/jwks     -> RFC 7517 RS256 public key set
POST /lti/login    -> OIDC state + single-use nonce
POST /lti/launch   -> RS256 verify + SSO student session

// 2. Assignment & Grade Services passback
POST <lineitem>/scores   (OAuth2 client_credentials JWT)
-> { "scoreGiven": 38, "scoreMaximum": 40, "comment": "COMPLETED" }`,
  },
};

const LEDGER = [
  { k: "3 CV Models", v: "MediaPipe · YOLO11 · DeepFace" },
  { k: "5 Question Types", v: "MCQ · Multi · Essay · Code · File" },
  { k: "4 Import Formats", v: "CSV · JSON · QTI · Moodle XML" },
  { k: "145 Tests Green", v: "106 Pytest + 39 Vitest" },
  { k: "B2B Protocols", v: "JS SDK · HMAC · LTI 1.3 · GDPR" },
];

const PIPELINE = [
  { n: "01", tag: "CLIENT", title: "React 19 / JS SDK", sub: "Edge heartbeat + lockdown" },
  { n: "02", tag: "API GATEWAY", title: "Flask + PyJWT", sub: "RBAC · LTI 1.3 · rate limits" },
  { n: "03", tag: "AI & SANDBOX", title: "CV + Code Runner", sub: "MediaPipe · YOLO11 · DeepFace" },
  { n: "04", tag: "AUDIT & DATA", title: "Postgres 16 + Redis", sub: "S3 · webhooks · HMAC seals" },
];

const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));

const prefersReducedMotion = () =>
  typeof window !== "undefined" &&
  typeof window.matchMedia === "function" &&
  window.matchMedia("(prefers-reduced-motion: reduce)").matches;

const readStoredTheme = () => {
  try {
    return localStorage.getItem(THEME_STORAGE_KEY) === "dark" ? "dark" : "light";
  } catch {
    return "light";
  }
};

const friendlyError = (err, fallback) => {
  if (err?.status === 0) {
    return "The demo backend is offline. Start the API server and try again.";
  }
  return err?.message || fallback;
};

/* -------------------------------------------------------------------------- */
/* Telemetry stage                                                            */
/* -------------------------------------------------------------------------- */

function TelemetryStage() {
  const [scenario, setScenario] = useState("reading");
  const s = SCENARIOS[scenario];

  const viewportRef = useRef(null);
  const meshRef = useRef(null);
  const irisLRef = useRef(null);
  const irisRRef = useRef(null);
  const yawRef = useRef(null);
  const irisReadoutRef = useRef(null);
  const scenarioRef = useRef(scenario);
  const anim = useRef({
    cur: { ...SCENARIOS.reading.pose },
    tgt: { ...SCENARIOS.reading.pose },
    raf: 0,
  });

  const applyPose = useCallback((p) => {
    meshRef.current?.setAttribute("transform", `translate(${p.tx.toFixed(2)} ${p.ty.toFixed(2)})`);
    if (irisLRef.current) {
      irisLRef.current.setAttribute("cx", (IRIS_L.x + p.ix).toFixed(2));
      irisLRef.current.setAttribute("cy", (IRIS_L.y + p.iy).toFixed(2));
    }
    if (irisRRef.current) {
      irisRRef.current.setAttribute("cx", (IRIS_R.x + p.ix).toFixed(2));
      irisRRef.current.setAttribute("cy", (IRIS_R.y + p.iy).toFixed(2));
    }
  }, []);

  const kick = useCallback(() => {
    const a = anim.current;
    if (prefersReducedMotion() || typeof window.requestAnimationFrame !== "function") {
      a.cur = { ...a.tgt };
      applyPose(a.cur);
      return;
    }
    if (a.raf) return;
    const step = () => {
      let settled = true;
      for (const key of ["tx", "ty", "ix", "iy"]) {
        const d = a.tgt[key] - a.cur[key];
        if (Math.abs(d) > 0.02) settled = false;
        a.cur[key] += d * 0.16;
      }
      if (settled) {
        a.cur = { ...a.tgt };
        applyPose(a.cur);
        a.raf = 0;
        return;
      }
      applyPose(a.cur);
      a.raf = window.requestAnimationFrame(step);
    };
    a.raf = window.requestAnimationFrame(step);
  }, [applyPose]);

  useEffect(() => {
    scenarioRef.current = scenario;
    anim.current.tgt = { ...SCENARIOS[scenario].pose };
    kick();
  }, [scenario, kick]);

  useEffect(() => {
    const a = anim.current;
    return () => {
      if (a.raf && typeof window.cancelAnimationFrame === "function") {
        window.cancelAnimationFrame(a.raf);
      }
      a.raf = 0;
    };
  }, []);

  const handlePointerMove = (e) => {
    if (scenarioRef.current !== "reading" || !viewportRef.current) return;
    const rect = viewportRef.current.getBoundingClientRect();
    if (!rect.width || !rect.height) return;
    const nx = clamp(((e.clientX - rect.left) / rect.width) * 2 - 1, -1, 1);
    const ny = clamp(((e.clientY - rect.top) / rect.height) * 2 - 1, -1, 1);
    anim.current.tgt = { tx: nx * 9, ty: ny * 5, ix: nx * 5, iy: ny * 2.5 };
    kick();

    const yaw = nx * 0.11;
    if (yawRef.current) {
      const dir = Math.abs(yaw) < 0.05 ? "CENTER" : yaw > 0 ? "RIGHT" : "LEFT";
      yawRef.current.textContent = `${yaw >= 0 ? "+" : ""}${yaw.toFixed(2)} (${dir})`;
    }
    if (irisReadoutRef.current) {
      irisReadoutRef.current.textContent = `${(0.5 + nx * 0.16).toFixed(2)} (ON-SCREEN)`;
    }
  };

  const handlePointerLeave = () => {
    if (scenarioRef.current !== "reading") return;
    anim.current.tgt = { ...SCENARIOS.reading.pose };
    kick();
    if (yawRef.current) yawRef.current.textContent = SCENARIOS.reading.yaw;
    if (irisReadoutRef.current) irisReadoutRef.current.textContent = SCENARIOS.reading.iris;
  };

  return (
    <div className="lp-stage" data-scenario={scenario} data-testid="telemetry-stage">
      <div className="lp-stage__bar">
        <div className="lp-stage__title">
          <span className="lp-live-dot" aria-hidden="true" />
          <span className="lp-stage__name">LIVE PROCTOR TELEMETRY</span>
          <span className="lp-stage__session">SESSION #409</span>
        </div>
        <span className={`lp-chip lp-chip--${s.tone}`} data-testid="stage-badge">
          {s.badge}
        </span>
      </div>

      <div
        className="lp-stage__viewport"
        ref={viewportRef}
        onPointerMove={handlePointerMove}
        onPointerLeave={handlePointerLeave}
      >
        <div className="lp-monitor">
          <div className="lp-monitor__scan" aria-hidden="true" />
          <span className="lp-monitor__corner lp-monitor__corner--tl">CAM 640×480</span>
          <span className="lp-monitor__corner lp-monitor__corner--tr">EMA LOCKED</span>
          <svg
            className="lp-monitor__svg"
            viewBox="0 0 260 200"
            role="img"
            aria-label="Interactive MediaPipe face-mesh telemetry wireframe"
          >
            <g className="lp-reticle">
              <line x1="130" y1="14" x2="130" y2="186" />
              <line x1="20" y1="100" x2="240" y2="100" />
              <path d="M24 30 V20 H34 M226 20 H236 V30 M236 170 V180 H226 M34 180 H24 V170" />
            </g>
            <g ref={meshRef} className="lp-mesh">
              <path
                className="lp-mesh__contour"
                d="M130,34 C162,34 182,58 182,96 C182,132 161,164 130,170 C99,164 78,132 78,96 C78,58 98,34 130,34 Z"
              />
              <polyline className="lp-mesh__wire" points="84,88 106,104 130,108 154,104 176,88" />
              <polyline className="lp-mesh__wire" points="92,132 130,142 168,132" />
              <polyline className="lp-mesh__wire" points="80,96 106,104 92,132 114,134" />
              <polyline className="lp-mesh__wire" points="180,96 154,104 168,132 146,134" />
              <polyline className="lp-mesh__wire" points="98,52 107,79 130,62 153,79 162,52" />
              <line className="lp-mesh__axis" x1="130" y1="42" x2="130" y2="164" />
              <polyline className="lp-mesh__nose" points="130,78 126,108 134,108" />
              <ellipse className="lp-mesh__eye" cx="107" cy="86" rx="14" ry="7" />
              <ellipse className="lp-mesh__eye" cx="153" cy="86" rx="14" ry="7" />
              <circle ref={irisLRef} className="lp-mesh__iris" cx={IRIS_L.x - 2} cy={IRIS_L.y} r="3.6" />
              <circle ref={irisRRef} className="lp-mesh__iris" cx={IRIS_R.x - 2} cy={IRIS_R.y} r="3.6" />
              <path className="lp-mesh__mouth" d="M114,134 Q130,141 146,134" />
              <circle className="lp-mesh__pt" cx="80" cy="96" r="2.2" />
              <circle className="lp-mesh__pt" cx="180" cy="96" r="2.2" />
              <circle className="lp-mesh__pt" cx="130" cy="170" r="2.2" />
              <circle className="lp-mesh__pt" cx="130" cy="34" r="2.2" />
              <circle className="lp-mesh__pt lp-mesh__pt--nose" cx="130" cy="108" r="2.6" />
            </g>

            {scenario === "scratch" && (
              <g className="lp-overlay lp-overlay--hand" data-testid="hand-overlay">
                <rect x="86" y="54" width="88" height="92" rx="14" />
                <text x="130" y="96" textAnchor="middle" className="lp-overlay__title">
                  OCCLUDED 2.5s
                </text>
                <text x="130" y="114" textAnchor="middle" className="lp-overlay__sub">
                  {"< 4.0s DWELL"}
                </text>
              </g>
            )}

            {scenario === "phone" && (
              <g className="lp-overlay lp-overlay--phone" data-testid="phone-overlay">
                <rect className="lp-bbox" x="170" y="96" width="66" height="90" rx="6" />
                <rect className="lp-phone" x="184" y="108" width="38" height="66" rx="5" />
                <rect className="lp-phone__screen" x="188" y="115" width="30" height="48" rx="2" />
                <rect className="lp-bbox__tag" x="160" y="76" width="94" height="19" rx="3" />
                <text x="207" y="89" textAnchor="middle" className="lp-bbox__label">
                  [PHONE 0.91]
                </text>
              </g>
            )}
          </svg>
          <div className="lp-monitor__foot">
            <span>{s.status}</span>
            <span className={`lp-tone--${s.tone}`}>{s.flag}</span>
          </div>
        </div>

        <div className="lp-readouts">
          <dl className="lp-readouts__table">
            <div>
              <dt>HEAD YAW</dt>
              <dd ref={yawRef}>{s.yaw}</dd>
            </div>
            <div>
              <dt>IRIS RATIO</dt>
              <dd ref={irisReadoutRef}>{s.iris}</dd>
            </div>
            <div>
              <dt>DWELL TIMER</dt>
              <dd>{s.dwell}</dd>
            </div>
            <div>
              <dt>VIOLATION TIER</dt>
              <dd className={`lp-tone--${s.tone}`} data-testid="violation-tier">
                {s.tier}
              </dd>
            </div>
          </dl>
          <p className={`lp-verdict lp-verdict--${s.tone}`} aria-live="polite">
            {s.verdict}
          </p>
        </div>
      </div>

      <div className="lp-stage__scenarios" role="group" aria-label="Simulate proctoring scenario">
        <span className="lp-stage__simlabel">SIMULATE:</span>
        {Object.entries(SCENARIOS).map(([key, sc]) => (
          <button
            key={key}
            type="button"
            className="lp-scenario"
            aria-pressed={scenario === key}
            onClick={() => setScenario(key)}
          >
            {sc.label}
          </button>
        ))}
      </div>
    </div>
  );
}

/* -------------------------------------------------------------------------- */
/* Integrations code tabs                                                     */
/* -------------------------------------------------------------------------- */

function IntegrationTabs() {
  const [tab, setTab] = useState("sdk");
  const [copied, setCopied] = useState(false);
  const timerRef = useRef(null);

  useEffect(() => () => clearTimeout(timerRef.current), []);

  const copy = async () => {
    try {
      await navigator.clipboard?.writeText(CODE_TABS[tab].code);
    } catch {
      // Clipboard can be unavailable (insecure context); still acknowledge
    }
    setCopied(true);
    clearTimeout(timerRef.current);
    timerRef.current = setTimeout(() => setCopied(false), 1800);
  };

  return (
    <div className="lp-code">
      <div className="lp-code__head">
        <div className="lp-tabs" role="tablist" aria-label="Integration examples">
          {Object.entries(CODE_TABS).map(([key, t]) => (
            <button
              key={key}
              type="button"
              role="tab"
              id={`lp-tab-${key}`}
              aria-selected={tab === key}
              aria-controls="lp-code-panel"
              className="lp-tab"
              onClick={() => {
                setTab(key);
                setCopied(false);
              }}
            >
              {t.label}
            </button>
          ))}
        </div>
        <button type="button" className="lp-copy" onClick={copy}>
          {copied ? "Copied ✓" : "Copy"}
        </button>
      </div>
      <div className="lp-code__window">
        <div className="lp-code__file">{CODE_TABS[tab].file}</div>
        <pre
          id="lp-code-panel"
          role="tabpanel"
          aria-labelledby={`lp-tab-${tab}`}
          className="lp-code__pre"
          data-testid="code-panel"
        >
          <code>{CODE_TABS[tab].code}</code>
        </pre>
      </div>
    </div>
  );
}

/* -------------------------------------------------------------------------- */
/* Page                                                                       */
/* -------------------------------------------------------------------------- */

function Emblem() {
  return (
    <svg className="lp-emblem" viewBox="0 0 32 32" aria-hidden="true">
      <rect x="0.5" y="0.5" width="31" height="31" rx="8" className="lp-emblem__bg" />
      <path d="M16 6.5 24 9.5v6.2c0 4.9-3.3 8.6-8 9.8-4.7-1.2-8-4.9-8-9.8V9.5l8-3Z" className="lp-emblem__shield" />
      <path d="m12.4 16.2 2.5 2.5 4.9-5.1" className="lp-emblem__check" />
    </svg>
  );
}

function ThemeToggle({ theme, onChange }) {
  return (
    <div className="lp-theme" role="group" aria-label="Color theme">
      <button type="button" className="lp-theme__btn" aria-pressed={theme === "light"} onClick={() => onChange("light")}>
        <svg viewBox="0 0 16 16" aria-hidden="true">
          <circle cx="8" cy="8" r="3" />
          <path d="M8 1.5v1.6M8 12.9v1.6M1.5 8h1.6M12.9 8h1.6M3.4 3.4l1.1 1.1M11.5 11.5l1.1 1.1M3.4 12.6l1.1-1.1M11.5 4.5l1.1-1.1" />
        </svg>
        Light
      </button>
      <button type="button" className="lp-theme__btn" aria-pressed={theme === "dark"} onClick={() => onChange("dark")}>
        <svg viewBox="0 0 16 16" aria-hidden="true">
          <path d="M13.5 9.6A5.6 5.6 0 0 1 6.4 2.5a5.6 5.6 0 1 0 7.1 7.1Z" />
        </svg>
        Dark
      </button>
    </div>
  );
}

export default function Landing() {
  const navigate = useNavigate();
  const [theme, setTheme] = useState(readStoredTheme);
  const [health, setHealth] = useState("checking");
  const [pending, setPending] = useState(null);
  const [error, setError] = useState("");

  const changeTheme = (next) => {
    setTheme(next);
    try {
      localStorage.setItem(THEME_STORAGE_KEY, next);
    } catch {
      // Ignore storage errors (private mode)
    }
  };

  // Keep the page chrome (overscroll area) in sync with the active theme.
  useEffect(() => {
    const body = document.body;
    const prev = body.style.backgroundColor;
    body.style.backgroundColor = theme === "dark" ? "#060911" : "#f8fafc";
    return () => {
      body.style.backgroundColor = prev;
    };
  }, [theme]);

  useEffect(() => {
    const controller = typeof AbortController !== "undefined" ? new AbortController() : null;
    apiRequest("/health", { auth: false, signal: controller?.signal })
      .then(() => setHealth("online"))
      .catch((err) => {
        if (err?.name !== "AbortError") setHealth("offline");
      });
    return () => controller?.abort();
  }, []);

  const launchDemo = async (role) => {
    if (pending) return;
    setError("");
    setPending(role);
    try {
      const res = await apiRequest("/auth/demo-login", { method: "POST", body: { role }, auth: false });
      const token = res?.token || res?.access_token;
      if (!token || !res?.user) throw new Error("Demo login returned an unexpected response.");
      setAuth(token, res.user);
      navigate(role === "admin" ? "/admin" : "/face-verify");
    } catch (err) {
      setError(friendlyError(err, "Unable to start the demo session."));
      setPending(null);
    }
  };

  const openReport = async () => {
    if (pending) return;
    setError("");
    setPending("report");
    try {
      const res = await apiRequest("/public/demo-report-token", { auth: false });
      if (!res?.token) throw new Error("No sample report is available yet.");
      navigate(`/report/${res.token}`);
    } catch (err) {
      setError(friendlyError(err, "Unable to open the sample report."));
      setPending(null);
    }
  };

  const scrollTo = (e, id) => {
    const el = document.getElementById(id);
    if (!el) return;
    e.preventDefault();
    if (typeof el.scrollIntoView === "function") {
      el.scrollIntoView({ behavior: prefersReducedMotion() ? "auto" : "smooth", block: "start" });
    }
    if (window.history?.replaceState) window.history.replaceState(null, "", `#${id}`);
  };

  const healthLabel =
    health === "online"
      ? "API Online · MediaPipe + YOLO11"
      : health === "offline"
        ? "Demo Preview Ready"
        : "Checking API…";

  return (
    <div className="lp" data-theme={theme} data-testid="landing-root">
      <a className="lp-skip" href="#telemetry">
        Skip to content
      </a>

      {/* NAVBAR */}
      <header className="lp-nav">
        <div className="lp-container lp-nav__inner">
          <a className="lp-brand" href="#telemetry" onClick={(e) => scrollTo(e, "telemetry")}>
            <Emblem />
            <span className="lp-brand__text">
              <span className="lp-brand__name">SecureExam</span>
              <span className="lp-brand__sub">AI PROCTORING ENGINE</span>
            </span>
          </a>

          <nav className="lp-nav__links" aria-label="Primary">
            {NAV_LINKS.map((l) => (
              <a key={l.id} href={`#${l.id}`} onClick={(e) => scrollTo(e, l.id)}>
                {l.label}
              </a>
            ))}
          </nav>

          <div className="lp-nav__actions">
            <span className={`lp-health lp-health--${health}`} role="status" data-testid="health-pill">
              <span className="lp-health__dot" aria-hidden="true" />
              {healthLabel}
            </span>
            <ThemeToggle theme={theme} onChange={changeTheme} />
            <Link className="lp-btn lp-btn--ghost lp-btn--sm" to="/login">
              Sign In
            </Link>
            <button
              type="button"
              className="lp-btn lp-btn--primary lp-btn--sm"
              onClick={() => launchDemo("student")}
              disabled={Boolean(pending)}
            >
              Launch Demo →
            </button>
          </div>
        </div>
      </header>

      <main>
        {/* HERO */}
        <section id="telemetry" className="lp-hero lp-grid-bg">
          <div className="lp-container lp-hero__inner">
            <div className="lp-hero__copy">
              <div className="lp-eyebrow">
                <span>OPEN-SOURCE PLATFORM</span>
                <span className="lp-eyebrow__sep" aria-hidden="true" />
                <span className="lp-eyebrow__accent">145 AUTOMATED TESTS</span>
              </div>
              <h1 className="lp-hero__title">
                Exam proctoring that catches cheating — <span>without punishing normal students.</span>
              </h1>
              <p className="lp-hero__sub">
                Real-time computer vision (<code>MediaPipe · YOLO11 · DeepFace</code>) with dwell timers and an
                adaptive baseline, sandboxed Python/JS coding exams, bulk QTI/CSV import, and plug-in SDK + LTI 1.3
                integration. Try both roles live — no account setup required.
              </p>

              <div className="lp-hero__ctas">
                <button
                  type="button"
                  className="lp-btn lp-btn--primary lp-btn--lg"
                  onClick={() => launchDemo("student")}
                  disabled={Boolean(pending)}
                  aria-busy={pending === "student"}
                >
                  {pending === "student" ? "Starting demo…" : "Try Student Exam (1-Click Demo)"}
                </button>
                <button
                  type="button"
                  className="lp-btn lp-btn--ghost lp-btn--lg"
                  onClick={() => launchDemo("admin")}
                  disabled={Boolean(pending)}
                  aria-busy={pending === "admin"}
                >
                  {pending === "admin" ? "Opening console…" : "Explore Admin Console"}
                </button>
              </div>

              <div className="lp-hero__meta">
                <button
                  type="button"
                  className="lp-link"
                  onClick={openReport}
                  disabled={Boolean(pending)}
                  aria-busy={pending === "report"}
                >
                  Inspect Sample Signed Audit Report ↗
                </button>
                <span aria-hidden="true">·</span>
                <span>
                  No webcam at work? <strong>Demo Camera Mode</strong> included.
                </span>
              </div>

              {error && (
                <div className="lp-alert" role="alert">
                  <span className="lp-alert__icon" aria-hidden="true">
                    !
                  </span>
                  <span>{error}</span>
                </div>
              )}
            </div>

            <div className="lp-hero__stage">
              <TelemetryStage />
            </div>
          </div>
        </section>

        {/* LEDGER */}
        <section className="lp-ledger" aria-label="Engineering ledger">
          <div className="lp-container lp-ledger__grid">
            {LEDGER.map((item) => (
              <div key={item.k} className="lp-ledger__item">
                <div className="lp-ledger__k">{item.k}</div>
                <div className="lp-ledger__v">{item.v}</div>
              </div>
            ))}
          </div>
        </section>

        {/* BENTO */}
        <section id="capabilities" className="lp-section">
          <div className="lp-container">
            <div className="lp-section__head">
              <div className="lp-kicker">Engineered for real-world exams</div>
              <h2 className="lp-h2">Built for the hardest proctoring &amp; assessment edge cases.</h2>
            </div>

            <div className="lp-bento">
              <article className="lp-card lp-card--wide">
                <div className="lp-card__head">
                  <h3 className="lp-h3">False-Positive Defense Engine</h3>
                  <span className="lp-chip lp-chip--ok">Soft vs Hard Split</span>
                </div>
                <p className="lp-card__body">
                  Posture drift adapts via a clamped EMA baseline, brief head scratches are filtered by wall-clock dwell
                  timers, and soft gaze/head events can only <strong>flag for human review</strong> — never
                  auto-terminate.
                </p>
                <div className="lp-artifact lp-rules">
                  <div className="lp-rules__row">
                    <span>Soft signals · LOOKING_*, GAZE_*, NO_FACE</span>
                    <span className="lp-chip lp-chip--warn">Snapshot + Flag Only</span>
                  </div>
                  <div className="lp-rules__row">
                    <span>Hard breaches · PHONE, 2+ FACES, FACE_MISMATCH</span>
                    <span className="lp-chip lp-chip--err">Auto-Terminate + Webhook</span>
                  </div>
                  <div className="lp-rules__row">
                    <span>Rolling 5m soft window · 3m clean decay</span>
                    <span className="lp-chip lp-chip--ok">Isolated Fidgets Ignored</span>
                  </div>
                  <div className="lp-ema" aria-hidden="true">
                    <svg viewBox="0 0 300 44" preserveAspectRatio="none">
                      <path className="lp-ema__raw" d="M0 26 L20 22 L40 28 L60 18 L80 27 L100 21 L120 30 L140 9 L160 25 L180 23 L200 27 L220 19 L240 26 L260 22 L280 25 L300 21" />
                      <path className="lp-ema__base" d="M0 25 C60 24 120 23 160 23 S260 23 300 23" />
                      <line className="lp-ema__thresh" x1="0" y1="8" x2="300" y2="8" />
                    </svg>
                    <div className="lp-ema__legend">
                      <span><i className="lp-ema__sw lp-ema__sw--raw" />raw yaw</span>
                      <span><i className="lp-ema__sw lp-ema__sw--base" />EMA baseline</span>
                      <span><i className="lp-ema__sw lp-ema__sw--thresh" />dwell threshold</span>
                    </div>
                  </div>
                </div>
              </article>

              <article className="lp-card lp-card--narrow">
                <div className="lp-card__head">
                  <h3 className="lp-h3">Sandboxed Code Auto-Grader</h3>
                  <span className="lp-mono-muted">Judge0 · Piston · python -I</span>
                </div>
                <p className="lp-card__body">
                  Candidates run Python &amp; JavaScript against sample cases live; submissions grade proportionally
                  against hidden tests with scrubbed env secrets.
                </p>
                <div className="lp-artifact lp-artifact--dark lp-editor">
                  <div className="lp-editor__tabs">
                    <span className="lp-editor__file">solution.py</span>
                    <span>timeout 3.0s · env scrubbed</span>
                  </div>
                  <pre className="lp-editor__code">
                    <code>
                      <span className="lp-ln">1</span>
                      a, b = <span className="lp-fn">map</span>(
                      <span className="lp-fn">int</span>, <span className="lp-fn">input</span>().split()){"\n"}
                      <span className="lp-ln">2</span>
                      <span className="lp-fn">print</span>(a + b)
                    </code>
                  </pre>
                  <div className="lp-editor__result">
                    <span className="lp-tone--ok">✓ 4/4 Tests · 2 Hidden · 34ms</span>
                    <span>10 / 10 pts</span>
                  </div>
                </div>
              </article>

              <article className="lp-card lp-card--narrow">
                <div className="lp-card__head">
                  <h3 className="lp-h3">Tamper-Evident Audit Seal</h3>
                  <span className="lp-chip lp-chip--accent">HMAC-SHA256</span>
                </div>
                <p className="lp-card__body">
                  Every violation captures a timestamped snapshot, honours S3/R2 GDPR retention purges, and exports a
                  cryptographically verifiable JSON seal.
                </p>
                <dl className="lp-artifact lp-seal">
                  <div>
                    <dt>SEAL</dt>
                    <dd>sha256:9f4a8e2c…71b3</dd>
                  </div>
                  <div>
                    <dt>RETENTION</dt>
                    <dd>30-day GDPR auto-purge</dd>
                  </div>
                  <div>
                    <dt>VERIFICATION</dt>
                    <dd className="lp-tone--ok lp-strong">VALID · UNMODIFIED ✓</dd>
                  </div>
                </dl>
              </article>

              <article id="platforms" className="lp-card lp-card--wide">
                <div className="lp-card__head">
                  <h3 className="lp-h3">Plug-In B2B Platform Integrations</h3>
                  <span className="lp-mono-muted">SDK · signed webhooks · LTI Advantage</span>
                </div>
                <p className="lp-card__body">
                  Embed proctoring into an existing LMS or exam product: one script tag, HMAC-signed event webhooks, and
                  LTI 1.3 launches with automatic grade passback.
                </p>
                <IntegrationTabs />
              </article>
            </div>
          </div>
        </section>

        {/* ARCHITECTURE */}
        <section id="architecture" className="lp-section lp-section--surface">
          <div className="lp-container">
            <div className="lp-section__head lp-section__head--split">
              <div>
                <div className="lp-kicker">System architecture</div>
                <h2 className="lp-h2">Hybrid edge-to-cloud pipeline with fork-safe persistence.</h2>
              </div>
              <span className="lp-mono-muted">Zero-dependency fallback locally · Redis + S3 at scale</span>
            </div>

            <div className="lp-pipeline">
              <svg viewBox="0 0 920 130" className="lp-pipeline__svg" role="img" aria-label="SecureExam system architecture pipeline">
                {[
                  [178, 232],
                  [408, 462],
                  [652, 706],
                ].map(([x1, x2]) => (
                  <g key={x1}>
                    <line className="lp-flow__track" x1={x1} y1="65" x2={x2} y2="65" />
                    <line className="lp-flow" x1={x1} y1="65" x2={x2} y2="65" />
                    <path className="lp-flow__head" d={`M${x2 - 6} 60 L${x2} 65 L${x2 - 6} 70`} />
                  </g>
                ))}
                {PIPELINE.map((p, i) => {
                  const xs = [8, 232, 462, 706];
                  const ws = [170, 176, 190, 206];
                  const x = xs[i];
                  return (
                    <g key={p.n}>
                      <rect className="lp-node" x={x} y="22" width={ws[i]} height="86" rx="10" />
                      <text className="lp-node__tag" x={x + 14} y="47">
                        {p.n} · {p.tag}
                      </text>
                      <text className="lp-node__title" x={x + 14} y="70">
                        {p.title}
                      </text>
                      <text className="lp-node__sub" x={x + 14} y="90">
                        {p.sub}
                      </text>
                    </g>
                  );
                })}
              </svg>
            </div>
          </div>
        </section>

        {/* TOURS */}
        <section className="lp-section" aria-label="Guided tours">
          <div className="lp-container">
            <div className="lp-section__head">
              <div className="lp-kicker">Guided tours</div>
              <h2 className="lp-h2">Two-minute walkthroughs, one click each.</h2>
            </div>
            <div className="lp-tours">
              <article className="lp-card lp-tour">
                <div>
                  <span className="lp-chip lp-chip--accent">CANDIDATE TOUR · ~2 MIN</span>
                  <h3 className="lp-h3 lp-tour__title">Take the multi-format exam</h3>
                  <ol className="lp-steps">
                    <li>Liveness + face verification (or Demo Camera Mode)</li>
                    <li>Answer MCQ, multi-select and long-answer questions</li>
                    <li>Run Python/JS sample tests in the sandbox</li>
                    <li>Submit under real-time lockdown monitoring</li>
                  </ol>
                </div>
                <button
                  type="button"
                  className="lp-btn lp-btn--primary lp-btn--block"
                  onClick={() => launchDemo("student")}
                  disabled={Boolean(pending)}
                >
                  Start Student Demo →
                </button>
              </article>
              <article className="lp-card lp-tour">
                <div>
                  <span className="lp-chip lp-chip--ok">PROCTOR &amp; ADMIN TOUR · ~2 MIN</span>
                  <h3 className="lp-h3 lp-tour__title">Inspect the admin console</h3>
                  <ol className="lp-steps">
                    <li>Review pre-seeded flagged sessions &amp; snapshots</li>
                    <li>Grade written responses from the queue</li>
                    <li>Bulk-import a CSV/QTI question bank</li>
                    <li>Issue partner SDK keys and verify HMAC seals</li>
                  </ol>
                </div>
                <button
                  type="button"
                  className="lp-btn lp-btn--ghost lp-btn--block"
                  onClick={() => launchDemo("admin")}
                  disabled={Boolean(pending)}
                >
                  Open Admin Console Demo →
                </button>
              </article>
            </div>
          </div>
        </section>
      </main>

      <footer className="lp-footer">
        <div className="lp-container lp-footer__inner">
          <div>
            <strong>SecureExam</strong> · Flask · PostgreSQL 16 · Redis · React 19 · MediaPipe · YOLO11 · DeepFace
          </div>
          <a className="lp-footer__gh" href={GITHUB_URL} target="_blank" rel="noopener noreferrer">
            <svg viewBox="0 0 16 16" aria-hidden="true">
              <path d="M8 0C3.58 0 0 3.58 0 8a8 8 0 0 0 5.47 7.59c.4.07.55-.17.55-.38v-1.33c-2.23.48-2.7-1.07-2.7-1.07-.36-.92-.89-1.17-.89-1.17-.73-.5.05-.49.05-.49.81.06 1.23.83 1.23.83.72 1.23 1.88.87 2.34.67.07-.52.28-.87.51-1.07-1.78-.2-3.65-.89-3.65-3.95 0-.87.31-1.59.82-2.15-.08-.2-.36-1.02.08-2.12 0 0 .67-.21 2.2.82a7.6 7.6 0 0 1 4 0c1.53-1.04 2.2-.82 2.2-.82.44 1.1.16 1.92.08 2.12.51.56.82 1.27.82 2.15 0 3.07-1.87 3.75-3.66 3.95.29.25.54.73.54 1.48v2.2c0 .21.15.46.55.38A8 8 0 0 0 16 8c0-4.42-3.58-8-8-8Z" />
            </svg>
            github.com/suchit-manthen/Online-exam-cheating-detection
          </a>
        </div>
      </footer>
    </div>
  );
}
