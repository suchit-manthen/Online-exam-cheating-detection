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

const SCENARIOS = {
  reading: {
    label: "Normal Reading",
    video: "/demo/normal-reading.mp4",
    tone: "ok",
    badge: "CLEAN · 0 / 30 PTS",
    yaw: "+0.03 (CENTER)",
    iris: "0.50 (ON-SCREEN)",
    dwell: "0.0s / 3.0s",
    tier: "NONE",
    verdict: "Normal reading across screen options — gaze alerts stay suppressed while the candidate uses the exam UI.",
    status: "Demo feed · Posture baseline locked",
    flag: "ACTIVE UI: ON",
    activeWindow: null,
  },
  scratch: {
    label: "Head Scratch (2.5s)",
    video: "/demo/head-scratch.mp4",
    tone: "ok",
    badge: "FILTERED · 0 / 30 PTS",
    yaw: "OCCLUDED",
    iris: "OCCLUDED",
    dwell: "2.5s / 4.0s",
    tier: "IGNORED (BRIEF)",
    verdict: "Brief face occlusion lasted 2.5s (under the 4.0s dwell threshold). Zero penalty logged; quiet identity re-check queued.",
    status: "Brief occlusion filtered cleanly",
    flag: "ACTIVE UI: OFF",
    activeWindow: [1.0, 5.0],
  },
  lookaway: {
    label: "Look Away (4s)",
    video: "/demo/look-away.mp4",
    tone: "warn",
    badge: "SOFT LOG · +2 PTS",
    yaw: "+0.22 (LEFT)",
    iris: "0.18 (OFF-SCREEN)",
    dwell: "4.1s / 3.0s ✓",
    tier: "SOFT (REVIEW ONLY)",
    verdict: "Sustained look-away past 3.0s. Snapshot captured for human proctor review — soft signals never auto-terminate.",
    status: "Snapshot saved · 1 in 5m window",
    flag: "ACTIVE UI: OFF",
    activeWindow: [1.0, 6.4],
  },
  phone: {
    label: "Phone on Screen",
    video: "/demo/phone-detected.mp4",
    tone: "err",
    badge: "HARD BREACH · +5 PTS",
    yaw: "+0.06 (DOWN)",
    iris: "0.52 (DOWN)",
    dwell: "2/2 FRAMES ✓",
    tier: "HARD VIOLATION",
    verdict: "YOLO11 detected a cell phone (conf 0.91). Snapshot saved and HMAC-signed webhook dispatched to the partner LMS.",
    status: "Phone detected · Evidence stored",
    flag: "WEBHOOK: FIRED",
    activeWindow: [1.1, 5.1],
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

const TAB_KEYS = Object.keys(CODE_TABS);

const LEDGER = [
  { k: "3 CV Models", v: "MediaPipe · YOLO11 · DeepFace" },
  { k: "5 Question Types", v: "MCQ · Multi · Essay · Code · File" },
  { k: "4 Import Formats", v: "CSV · JSON · QTI · Moodle XML" },
  { k: "159 Tests Green", v: "112 Pytest + 47 Vitest" },
  { k: "B2B Protocols", v: "JS SDK · HMAC · LTI 1.3 · GDPR" },
];

const PIPELINE = [
  { n: "01", tag: "CLIENT", title: "React 19 / JS SDK", sub: "Edge heartbeat + lockdown" },
  { n: "02", tag: "API GATEWAY", title: "Flask + PyJWT", sub: "RBAC · LTI 1.3 · rate limits" },
  { n: "03", tag: "AI & SANDBOX", title: "CV + Code Runner", sub: "MediaPipe · YOLO11 · DeepFace" },
  { n: "04", tag: "AUDIT & DATA", title: "Postgres 16 + Redis", sub: "S3 · webhooks · HMAC seals" },
];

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

const hasPhoneDetector = (capabilities) => {
  const status = capabilities?.phone_detection;
  return status === "yolo11n" || status === "lazy_ready";
};

const friendlyError = (err, fallback) => {
  if (err?.status === 0) {
    return "Could not reach the demo server — the free-tier backend may be waking up or temporarily offline. Wait a few seconds and retry.";
  }
  return err?.message || fallback;
};

/* -------------------------------------------------------------------------- */
/* Telemetry stage (real cropped webcam demo videos + synced AI HUD)          */
/* -------------------------------------------------------------------------- */

function TelemetryStage({ health, healthLabel, onRetryHealth }) {
  const [scenario, setScenario] = useState("reading");
  const [videoTime, setVideoTime] = useState(0);
  const [hasLoopedBeforeWindow, setHasLoopedBeforeWindow] = useState(false);
  const [isPaused, setIsPaused] = useState(() => prefersReducedMotion());
  const videoRef = useRef(null);
  const s = SCENARIOS[scenario];

  const handleSelectScenario = (key) => {
    setScenario(key);
    setVideoTime(0);
    setHasLoopedBeforeWindow(false);
  };

  useEffect(() => {
    const vid = videoRef.current;
    if (!vid) return;
    vid.currentTime = 0;
    if (isPaused) {
      vid.pause?.();
      return;
    }
    const playPromise = vid.play?.();
    if (playPromise && typeof playPromise.catch === "function") {
      playPromise.catch(() => {
        // Autoplay may be suppressed in headless/test environments
      });
    }
  }, [scenario, isPaused]);

  const togglePlayback = () => {
    const vid = videoRef.current;
    setIsPaused((prev) => {
      const next = !prev;
      if (vid) {
        if (next) {
          vid.pause?.();
        } else {
          const p = vid.play?.();
          if (p && typeof p.catch === "function") p.catch(() => {});
        }
      }
      return next;
    });
  };

  const handleTimeUpdate = (e) => {
    const t = e.currentTarget.currentTime || 0;
    setVideoTime(t);
    if (s.activeWindow && t > 0.15 && t < s.activeWindow[0]) {
      setHasLoopedBeforeWindow(true);
    } else if (s.activeWindow && t >= s.activeWindow[0]) {
      setHasLoopedBeforeWindow(false);
    }
  };

  const inActiveWindow = (() => {
    if (!s.activeWindow) return false;
    const [start, end] = s.activeWindow;
    // Show target overlay when paused or before video progresses, and strictly in window during playback
    if (videoTime === 0 && !hasLoopedBeforeWindow) return true;
    return videoTime >= start && videoTime <= end;
  })();

  const showingBaseline = Boolean(s.activeWindow) && hasLoopedBeforeWindow && !inActiveWindow;
  const activeTone = showingBaseline ? "ok" : s.tone;
  const activeBadge = showingBaseline ? "MONITORING · 0 / 30 PTS" : s.badge;
  const activeYaw = showingBaseline ? "+0.02 (CENTER)" : s.yaw;
  const activeIris = showingBaseline ? "0.50 (ON-SCREEN)" : s.iris;
  const activeDwell = showingBaseline ? "0.0s / 3.0s" : s.dwell;
  const activeTier = showingBaseline ? "NONE" : s.tier;
  const activeStatus = showingBaseline ? "Demo feed · Tracking baseline" : s.status;

  const reticleTone =
    scenario === "phone" && inActiveWindow
      ? "err"
      : (scenario === "lookaway" || scenario === "scratch") && inActiveWindow
        ? "warn"
        : "ok";

  return (
    <div className="lp-stage" data-scenario={scenario} data-testid="telemetry-stage">
      <div className="lp-stage__bar">
        <div className="lp-stage__title">
          <span className="lp-live-dot" aria-hidden="true" />
          <span className="lp-stage__name">PROCTOR TELEMETRY SIMULATOR</span>
          <span className="lp-stage__session">SESSION #409</span>
        </div>
        <span className={`lp-chip lp-chip--${activeTone}`} data-testid="stage-badge">
          {activeBadge}
        </span>
      </div>

      <div className="lp-stage__viewport">
        <div className="lp-monitor">
          <video
            key={s.video}
            ref={videoRef}
            className="lp-monitor__video"
            src={s.video}
            poster="/demo/poster.jpg"
            autoPlay={!isPaused}
            muted
            loop
            playsInline
            preload="metadata"
            aria-label={`Demo webcam feed showing ${s.label.toLowerCase()} scenario`}
            onTimeUpdate={handleTimeUpdate}
          />

          <div className="lp-monitor__vignette" aria-hidden="true" />
          {!isPaused && <div className="lp-monitor__scan" aria-hidden="true" />}

          <span className="lp-monitor__corner lp-monitor__corner--tl">CAM 640×376</span>
          <div className="lp-monitor__tr">
            <span className="lp-monitor__corner lp-monitor__corner--tr">BASELINE LOCKED</span>
            <button
              type="button"
              className="lp-play-btn"
              onClick={togglePlayback}
              aria-pressed={isPaused}
              aria-label={isPaused ? "Play demo video" : "Pause demo video"}
            >
              {isPaused ? "Play" : "Pause"}
            </button>
          </div>

          <div
            className={`lp-face-reticle lp-face-reticle--${reticleTone}`}
            aria-hidden="true"
          >
            <span className="lp-face-reticle__c lp-face-reticle__c--tl" />
            <span className="lp-face-reticle__c lp-face-reticle__c--tr" />
            <span className="lp-face-reticle__c lp-face-reticle__c--bl" />
            <span className="lp-face-reticle__c lp-face-reticle__c--br" />
          </div>

          {scenario === "scratch" && (
            <div
              className={`lp-hud-pill lp-hud-pill--hand ${inActiveWindow ? "is-active" : ""}`}
              data-testid="hand-overlay"
            >
              <strong>OCCLUDED 2.5s</strong>
              <span>{"< 4.0s DWELL · FILTERED"}</span>
            </div>
          )}

          {scenario === "lookaway" && (
            <div
              className={`lp-hud-pill lp-hud-pill--yaw ${inActiveWindow ? "is-active" : ""}`}
              data-testid="lookaway-overlay"
            >
              <strong>LOOKING LEFT</strong>
              <span>DWELL 4.1s ✓ · SOFT LOG</span>
            </div>
          )}

          {scenario === "phone" && (
            <div
              className={`lp-phone-bbox ${inActiveWindow ? "is-active" : ""}`}
              data-testid="phone-overlay"
            >
              <span className="lp-phone-bbox__tag">[PHONE 0.91]</span>
            </div>
          )}

          <div className="lp-monitor__foot">
            <span>{activeStatus}</span>
            <span className={`lp-tone--${activeTone}`}>{s.flag}</span>
          </div>
        </div>

        <div className="lp-readouts">
          <dl className="lp-readouts__table">
            <div>
              <dt>HEAD YAW</dt>
              <dd>{activeYaw}</dd>
            </div>
            <div>
              <dt>IRIS RATIO</dt>
              <dd>{activeIris}</dd>
            </div>
            <div>
              <dt>DWELL TIMER</dt>
              <dd>{activeDwell}</dd>
            </div>
            <div>
              <dt>VIOLATION TIER</dt>
              <dd className={`lp-tone--${activeTone}`} data-testid="violation-tier">
                {activeTier}
              </dd>
            </div>
          </dl>
          <p className={`lp-verdict lp-verdict--${activeTone}`} aria-live="polite">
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
            onClick={() => handleSelectScenario(key)}
          >
            {sc.label}
          </button>
        ))}
      </div>

      <div className="lp-stage__api">
        {health === "offline" ? (
          <button
            type="button"
            className="lp-health lp-health--offline lp-health--btn"
            onClick={onRetryHealth}
            data-testid="health-pill"
          >
            <span className="lp-health__dot" aria-hidden="true" />
            {healthLabel}
          </button>
        ) : (
          <span className={`lp-health lp-health--${health}`} role="status" data-testid="health-pill">
            <span className="lp-health__dot" aria-hidden="true" />
            {healthLabel}
          </span>
        )}
      </div>
    </div>
  );
}

/* -------------------------------------------------------------------------- */
/* Integrations code tabs (WAI-ARIA roving tabindex + honest copy feedback)   */
/* -------------------------------------------------------------------------- */

function IntegrationTabs() {
  const [tab, setTab] = useState("sdk");
  const [copyState, setCopyState] = useState("idle"); // idle | copied | failed
  const timerRef = useRef(null);
  const preRef = useRef(null);
  const tabRefs = useRef({});

  useEffect(() => () => clearTimeout(timerRef.current), []);

  const selectTab = (key, moveFocus = false) => {
    setTab(key);
    setCopyState("idle");
    if (moveFocus) {
      tabRefs.current[key]?.focus();
    }
  };

  const handleTabKeyDown = (e) => {
    const idx = TAB_KEYS.indexOf(tab);
    let nextIdx = idx;
    if (e.key === "ArrowRight") {
      nextIdx = (idx + 1) % TAB_KEYS.length;
    } else if (e.key === "ArrowLeft") {
      nextIdx = (idx - 1 + TAB_KEYS.length) % TAB_KEYS.length;
    } else if (e.key === "Home") {
      nextIdx = 0;
    } else if (e.key === "End") {
      nextIdx = TAB_KEYS.length - 1;
    } else {
      return;
    }
    e.preventDefault();
    selectTab(TAB_KEYS[nextIdx], true);
  };

  const copy = async () => {
    let ok = false;
    if (typeof navigator !== "undefined" && navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
      try {
        await navigator.clipboard.writeText(CODE_TABS[tab].code);
        ok = true;
      } catch {
        ok = false;
      }
    }

    if (!ok && preRef.current && typeof window !== "undefined" && window.getSelection) {
      try {
        const range = document.createRange();
        range.selectNodeContents(preRef.current);
        const sel = window.getSelection();
        sel?.removeAllRanges();
        sel?.addRange(range);
      } catch {
        // Selection fallback is best-effort
      }
    }

    setCopyState(ok ? "copied" : "failed");
    clearTimeout(timerRef.current);
    timerRef.current = setTimeout(() => setCopyState("idle"), 2600);
  };

  const copyLabel =
    copyState === "copied"
      ? "Copied ✓"
      : copyState === "failed"
        ? "Copy failed — select manually"
        : "Copy";

  return (
    <div className="lp-code">
      <div className="lp-code__head">
        <div
          className="lp-tabs"
          role="tablist"
          aria-label="Integration examples"
          onKeyDown={handleTabKeyDown}
        >
          {Object.entries(CODE_TABS).map(([key, t]) => (
            <button
              key={key}
              ref={(el) => {
                tabRefs.current[key] = el;
              }}
              type="button"
              role="tab"
              id={`lp-tab-${key}`}
              tabIndex={tab === key ? 0 : -1}
              aria-selected={tab === key}
              aria-controls="lp-code-panel"
              className="lp-tab"
              onClick={() => selectTab(key)}
            >
              {t.label}
            </button>
          ))}
        </div>
        <button type="button" className="lp-copy" onClick={copy}>
          {copyLabel}
        </button>
        <span className="visually-hidden" aria-live="polite">
          {copyState === "copied"
            ? "Code snippet copied to clipboard."
            : copyState === "failed"
              ? "Automatic copy failed; code text has been selected for manual copy."
              : ""}
        </span>
      </div>
      <div className="lp-code__window">
        <div className="lp-code__file">{CODE_TABS[tab].file}</div>
        <pre
          ref={preRef}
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
/* Brand & Theme Toggle                                                       */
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

function ThemeToggle({ theme, onToggle }) {
  const isDark = theme === "dark";
  return (
    <button
      type="button"
      className="lp-theme-btn"
      onClick={onToggle}
      aria-label={isDark ? "Switch to light theme" : "Switch to dark theme"}
      aria-pressed={isDark}
    >
      {isDark ? (
        <svg viewBox="0 0 16 16" aria-hidden="true">
          <circle cx="8" cy="8" r="3" />
          <path d="M8 1.5v1.6M8 12.9v1.6M1.5 8h1.6M12.9 8h1.6M3.4 3.4l1.1 1.1M11.5 11.5l1.1 1.1M3.4 12.6l1.1-1.1M11.5 4.5l1.1-1.1" />
        </svg>
      ) : (
        <svg viewBox="0 0 16 16" aria-hidden="true">
          <path d="M13.5 9.6A5.6 5.6 0 0 1 6.4 2.5a5.6 5.6 0 1 0 7.1 7.1Z" />
        </svg>
      )}
      <span>{isDark ? "Light" : "Dark"}</span>
    </button>
  );
}

export default function Landing() {
  const navigate = useNavigate();
  const [theme, setTheme] = useState(readStoredTheme);
  const [health, setHealth] = useState("checking");
  const [capabilities, setCapabilities] = useState(null);
  const [pending, setPending] = useState(null);
  const [slowWarmup, setSlowWarmup] = useState(false);
  const [error, setError] = useState("");
  const [lastAction, setLastAction] = useState(null);
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);

  const launchAbortRef = useRef(null);
  const warmupTimerRef = useRef(null);

  const toggleTheme = () => {
    setTheme((prev) => {
      const next = prev === "dark" ? "light" : "dark";
      try {
        localStorage.setItem(THEME_STORAGE_KEY, next);
      } catch {
        // Ignore storage errors (private mode)
      }
      return next;
    });
  };

  useEffect(() => {
    const body = document.body;
    const prev = body.style.backgroundColor;
    body.style.backgroundColor = theme === "dark" ? "#060911" : "#f8fafc";
    return () => {
      body.style.backgroundColor = prev;
    };
  }, [theme]);

  const checkHealth = useCallback((signal) => {
    setHealth("checking");
    apiRequest("/health", { auth: false, signal })
      .then((res) => {
        setCapabilities(res?.capabilities || null);
        setHealth("online");
      })
      .catch((err) => {
        if (err?.name !== "AbortError") {
          setCapabilities(null);
          setHealth("offline");
        }
      });
  }, []);

  useEffect(() => {
    const controller = typeof AbortController !== "undefined" ? new AbortController() : null;
    checkHealth(controller?.signal);
    return () => {
      controller?.abort();
      clearTimeout(warmupTimerRef.current);
      launchAbortRef.current?.abort();
    };
  }, [checkHealth]);

  const cancelPending = () => {
    launchAbortRef.current?.abort();
    launchAbortRef.current = null;
    clearTimeout(warmupTimerRef.current);
    setPending(null);
    setSlowWarmup(false);
  };

  const startPending = (kind, retryFn) => {
    setError("");
    setPending(kind);
    setSlowWarmup(false);
    setLastAction(() => retryFn);
    const controller = typeof AbortController !== "undefined" ? new AbortController() : null;
    launchAbortRef.current = controller;
    clearTimeout(warmupTimerRef.current);
    warmupTimerRef.current = setTimeout(() => setSlowWarmup(true), 3500);
    return controller;
  };

  const finishPending = () => {
    clearTimeout(warmupTimerRef.current);
    launchAbortRef.current = null;
    setSlowWarmup(false);
  };

  const launchDemo = async (role) => {
    if (pending) return;
    setMobileMenuOpen(false);
    const controller = startPending(role, () => launchDemo(role));
    try {
      const res = await apiRequest("/auth/demo-login", {
        method: "POST",
        body: { role },
        auth: false,
        signal: controller?.signal,
      });
      const token = res?.token || res?.access_token;
      if (!token || !res?.user) throw new Error("Demo login returned an unexpected response.");
      finishPending();
      setAuth(token, res.user);
      navigate(role === "admin" ? "/admin" : "/face-verify");
    } catch (err) {
      finishPending();
      setPending(null);
      if (err?.name !== "AbortError") {
        setError(friendlyError(err, "Unable to start the demo session."));
      }
    }
  };

  const openReport = async () => {
    if (pending) return;
    const controller = startPending("report", () => openReport());
    try {
      const res = await apiRequest("/public/demo-report-token", {
        auth: false,
        signal: controller?.signal,
      });
      if (!res?.token) throw new Error("No sample report is available yet.");
      finishPending();
      navigate(`/report/${res.token}`);
    } catch (err) {
      finishPending();
      setPending(null);
      if (err?.name !== "AbortError") {
        setError(friendlyError(err, "Unable to open the sample report."));
      }
    }
  };

  const scrollTo = (e, id) => {
    setMobileMenuOpen(false);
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
      ? hasPhoneDetector(capabilities)
        ? "API Online · MediaPipe + YOLO11"
        : "API Online · MediaPipe + Liveness"
      : health === "offline"
        ? "API Waking / Offline · Retry"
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
            <ThemeToggle theme={theme} onToggle={toggleTheme} />
            <Link className="lp-btn lp-btn--ghost lp-btn--sm lp-nav__signin" to="/login">
              Sign In
            </Link>
            <button
              type="button"
              className="lp-btn lp-btn--primary lp-btn--sm"
              onClick={() => launchDemo("student")}
              disabled={Boolean(pending)}
              aria-busy={pending === "student"}
            >
              {pending === "student" ? "Starting…" : "Launch Demo →"}
            </button>
            <button
              type="button"
              className="lp-btn lp-btn--ghost lp-btn--sm lp-menu-toggle"
              aria-expanded={mobileMenuOpen}
              aria-controls="lp-mobile-menu"
              onClick={() => setMobileMenuOpen((v) => !v)}
            >
              {mobileMenuOpen ? "Close" : "Menu"}
            </button>
          </div>
        </div>

        {mobileMenuOpen && (
          <nav id="lp-mobile-menu" className="lp-mobile-menu" aria-label="Mobile navigation">
            <div className="lp-container lp-mobile-menu__inner">
              {NAV_LINKS.map((l) => (
                <a key={l.id} href={`#${l.id}`} onClick={(e) => scrollTo(e, l.id)}>
                  {l.label}
                </a>
              ))}
              <Link to="/login" onClick={() => setMobileMenuOpen(false)}>
                Sign In
              </Link>
            </div>
          </nav>
        )}
      </header>

      <main>
        {/* HERO */}
        <section id="telemetry" className="lp-hero lp-grid-bg">
          <div className="lp-container lp-hero__inner">
            <div className="lp-hero__copy">
              <div className="lp-eyebrow">
                <span>OPEN-SOURCE PLATFORM</span>
                <span className="lp-eyebrow__sep" aria-hidden="true" />
                <span className="lp-eyebrow__accent">159 AUTOMATED TESTS</span>
              </div>
              <h1 className="lp-hero__title">
                Exam proctoring that catches cheating — <span>without punishing normal students.</span>
              </h1>
              <p className="lp-hero__sub">
                Fair computer-vision monitoring with adaptive posture baselines and sustained-duration filters, paired
                with sandboxed coding exams and LTI 1.3 integration. Try both roles live — no account required.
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
                  {pending === "report" ? "Opening report…" : "Inspect Sample Signed Audit Report ↗"}
                </button>
                <span aria-hidden="true">·</span>
                <span>
                  No webcam at work? <strong>Demo Camera Mode</strong> included.
                </span>
              </div>
            </div>

            <div className="lp-hero__stage">
              <TelemetryStage
                health={health}
                healthLabel={healthLabel}
                onRetryHealth={() => checkHealth()}
              />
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
              <h2 className="lp-h2">Built for the hardest proctoring &amp; assessment edge cases.</h2>
            </div>

            <div className="lp-bento">
              <article className="lp-card lp-card--wide">
                <div className="lp-card__head">
                  <h3 className="lp-h3">False-Positive Defense Engine</h3>
                  <span className="lp-chip lp-chip--neutral">Soft vs Hard Split</span>
                </div>
                <p className="lp-card__body">
                  Natural posture drift adapts via a clamped posture baseline, brief head scratches are filtered by
                  sustained-duration dwell timers, and soft gaze or head signals only <strong>flag for human review</strong> —
                  never auto-terminate.
                </p>
                <div className="lp-artifact lp-artifact--flat lp-rules">
                  <div className="lp-rules__row">
                    <span>Soft signals · Looking away, off-screen gaze, brief face occlusion</span>
                    <span className="lp-chip lp-chip--warn">Snapshot + Flag Only</span>
                  </div>
                  <div className="lp-rules__row">
                    <span>Hard breaches · Phone detected, multiple faces, identity mismatch</span>
                    <span className="lp-chip lp-chip--err">Auto-Terminate + Webhook</span>
                  </div>
                  <div className="lp-rules__row">
                    <span>Rolling 5-minute soft window · 3-minute clean decay</span>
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
                      <span><i className="lp-ema__sw lp-ema__sw--base" />adaptive baseline</span>
                      <span><i className="lp-ema__sw lp-ema__sw--thresh" />dwell threshold</span>
                    </div>
                  </div>
                </div>
              </article>

              <article className="lp-card lp-card--narrow">
                <div className="lp-card__head">
                  <h3 className="lp-h3">Sandboxed Code Auto-Grader</h3>
                  <span className="lp-mono-muted">Python &amp; JavaScript</span>
                </div>
                <p className="lp-card__body">
                  Candidates run code against sample test cases live; submissions grade proportionally against hidden
                  tests inside an isolated runner with scrubbed secrets.
                </p>
                <div className="lp-artifact lp-artifact--dark lp-editor">
                  <div className="lp-editor__tabs">
                    <span className="lp-editor__file">solution.py</span>
                    <span>Judge0 · Piston · timeout 3.0s</span>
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
                  Every violation captures a timestamped snapshot, honors S3/R2 GDPR retention purges, and exports a
                  cryptographically verifiable JSON seal.
                </p>
                <dl className="lp-artifact lp-artifact--flat lp-seal">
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
                  Embed proctoring into an existing LMS or exam product with one script tag, HMAC-signed event webhooks,
                  and LTI 1.3 launches with automatic grade passback.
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
              <h2 className="lp-h2">Hybrid edge-to-cloud pipeline with fork-safe persistence.</h2>
              <span className="lp-mono-muted">Zero-dependency fallback locally · Redis + S3 at scale</span>
            </div>

            <ol className="lp-pipeline-list" aria-label="SecureExam system architecture pipeline">
              {PIPELINE.map((p, i) => (
                <li key={p.n} className="lp-pipeline-step">
                  <div className="lp-pipeline-card">
                    <span className="lp-pipeline-card__tag">
                      {p.n} · {p.tag}
                    </span>
                    <strong className="lp-pipeline-card__title">{p.title}</strong>
                    <span className="lp-pipeline-card__sub">{p.sub}</span>
                  </div>
                  {i < PIPELINE.length - 1 && (
                    <span className="lp-pipeline-arrow" aria-hidden="true">
                      <svg viewBox="0 0 24 24" fill="none">
                        <path d="M5 12h14m0 0-5-5m5 5-5 5" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
                      </svg>
                    </span>
                  )}
                </li>
              ))}
            </ol>
          </div>
        </section>

        {/* TOURS */}
        <section className="lp-section" aria-label="Guided tours">
          <div className="lp-container">
            <div className="lp-section__head">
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
                  aria-busy={pending === "student"}
                >
                  {pending === "student" ? "Starting student demo…" : "Start Student Demo →"}
                </button>
              </article>
              <article className="lp-card lp-tour">
                <div>
                  <span className="lp-chip lp-chip--neutral">PROCTOR &amp; ADMIN TOUR · ~2 MIN</span>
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
                  aria-busy={pending === "admin"}
                >
                  {pending === "admin" ? "Opening admin console…" : "Open Admin Console Demo →"}
                </button>
              </article>
            </div>
          </div>
        </section>
      </main>

      {/* IN-VIEWPORT WARM-UP / ERROR FEEDBACK BAR */}
      {slowWarmup && pending && (
        <div className="lp-toast lp-toast--info" role="status" aria-live="polite">
          <span>
            Waking up the free-tier demo server (~20–30s on first visit) — meanwhile, try the 4 telemetry scenarios.
          </span>
          <button type="button" className="lp-toast__btn" onClick={cancelPending}>
            Cancel
          </button>
        </div>
      )}

      {error && (
        <div className="lp-toast lp-toast--err" role="alert">
          <span className="lp-alert__icon" aria-hidden="true">
            !
          </span>
          <span>{error}</span>
          <div className="lp-toast__actions">
            {lastAction && (
              <button
                type="button"
                className="lp-toast__btn"
                onClick={() => lastAction()}
              >
                Retry
              </button>
            )}
            <button
              type="button"
              className="lp-toast__btn lp-toast__btn--ghost"
              onClick={() => setError("")}
            >
              Dismiss
            </button>
          </div>
        </div>
      )}

      <footer className="lp-footer">
        <div className="lp-container lp-footer__inner">
          <div>
            <strong>SecureExam</strong> · Flask · PostgreSQL 16 · Redis · React 19 · MediaPipe · YOLO11 · DeepFace
          </div>
          <div className="lp-footer__links">
            <Link className="lp-footer__link" to="/login">
              Sign In
            </Link>
            <a className="lp-footer__gh" href={GITHUB_URL} target="_blank" rel="noopener noreferrer">
              <svg viewBox="0 0 16 16" aria-hidden="true">
                <path d="M8 0C3.58 0 0 3.58 0 8a8 8 0 0 0 5.47 7.59c.4.07.55-.17.55-.38v-1.33c-2.23.48-2.7-1.07-2.7-1.07-.36-.92-.89-1.17-.89-1.17-.73-.5.05-.49.05-.49.81.06 1.23.83 1.23.83.72 1.23 1.88.87 2.34.67.07-.52.28-.87.51-1.07-1.78-.2-3.65-.89-3.65-3.95 0-.87.31-1.59.82-2.15-.08-.2-.36-1.02.08-2.12 0 0 .67-.21 2.2.82a7.6 7.6 0 0 1 4 0c1.53-1.04 2.2-.82 2.2-.82.44 1.1.16 1.92.08 2.12.51.56.82 1.27.82 2.15 0 3.07-1.87 3.75-3.66 3.95.29.25.54.73.54 1.48v2.2c0 .21.15.46.55.38A8 8 0 0 0 16 8c0-4.42-3.58-8-8-8Z" />
              </svg>
              github.com/suchit-manthen/Online-exam-cheating-detection
            </a>
          </div>
        </div>
      </footer>
    </div>
  );
}
