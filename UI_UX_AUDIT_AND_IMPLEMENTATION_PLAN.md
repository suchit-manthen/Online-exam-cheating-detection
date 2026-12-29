# SecureExam — Complete UI/UX Audit & Redesign Implementation Plan

**Audit Date:** December 29, 2026  
**Audited Live Deployment:** `https://secureexam-psi.vercel.app` (backed by `https://secureexam-api-xi1y.onrender.com` + Neon PostgreSQL 16)  
**Viewports Tested in Live Chromium Browser:** Desktop (`1440×900`), Laptop (`1280×800`), and Mobile (`390×844`)  
**Scope:** All 8 application routes (`/`, `/login`, `/face-verify`, `/exam`, `/admin`, `/admin/attempt/:id`, `/report/:token`, `/lti/callback`), all 4 Admin feature modals (`ExamImportModal`, `PartnerIntegrationsModal`, `LtiPlatformsModal`, `OrgGovernanceModal`), `ConfirmDialog`, and the Evidence Snapshot Lightbox.

> **Important Environment & Baseline Note for Future Coding Agents:**  
> 1. All browser observations below were executed directly against the live production site (`https://secureexam-psi.vercel.app`). Local dev (`http://localhost:5173`) returned `ERR_CONNECTION_REFUSED` during inspection.  
> 2. The local Git working tree currently contains uncommitted frontend edits (primarily on `frontend/src/pages/Landing.jsx`, `frontend/src/pages/Landing.css`, and `frontend/src/App.jsx`) from an earlier targeted pass that have **not yet been pushed to Vercel**. Where an issue observed on the live site is already partially addressed locally, this plan notes both the **Live Observed State** and **Remaining Gap** so the next agent can reconcile cleanly without regressions.  
> 3. **Verified Inspection Limitation on `/exam`:** During live browser testing on `/face-verify`, both `"No webcam? Continue with Demo Camera"` and `"Resume Active Session"` completed their backend API calls (`201`/`200`) but froze before navigating to `/exam` because `enterExamSession` awaits `document.documentElement.requestFullscreen()` with **no timeout fallback** (`FaceVerify.jsx:199–205`, `utils/fullscreen.js:35–53`). Navigating directly to `/exam` redirected back to `/face-verify` because `sessionStorage` had not yet been populated. Consequently, `/exam` findings combine **verified live blockers** with **source-verified stylesheet/DOM audit** (`Exam.jsx`, `CodeEditor.jsx`, `ConfirmDialog.jsx`, `index.css`) and are explicitly marked for live visual re-verification in Phase 0.

---

## 1. Executive Summary of Current Design Quality

SecureExam has **strong underlying engineering substance**—real multi-format assessments, sandboxed code execution, false-positive-filtered computer vision, LTI 1.3, HMAC-SHA256 audit seals, and real webcam demo videos. However, **its current UI undercuts that engineering credibility**.

To an experienced product designer or technical recruiter, the website currently reads as **"an AI-generated landing page bolted onto an AI-generated CRUD admin template"**:

1. **A jarring visual identity split between `/` and the rest of the product:** The Landing Page (`/`) establishes an architectural aesthetic with `Space Grotesk` display type, a dark charcoal shield emblem (`#0b1120`), a `40px` drafting grid, corner-bracket optical reticles, and a Light/Dark theme toggle. The instant a visitor clicks into `/login`, `/face-verify`, `/admin`, `/report/:token`, or `/lti/callback`, **every element of that identity disappears**—replaced by a generic royal-blue square icon (`#1d4ed8`), `Inter`-only headings, light-only surfaces, and chunky dashed-oval camera overlays.
2. **"Card Soup" and "Badge Inflation":** Across `/face-verify`, `/admin`, and `/admin/attempt/:id`, containers nest 3 to 4 bordered rounded boxes deep, while non-interactive labels (`Selected Assessment`), raw database `snake_case` enums (`mcq_single`, `exercise_upload`), and minor counters (`42 frames`) wear the exact same rounded pill styling as critical alerts (`Terminated`, `PHONE DETECTED`).
3. **Flat single-route feature dumping on `/admin`:** Instead of a proper enterprise workspace with sidebar or sub-route navigation, `/admin` stacks Proctoring KPIs above *both* session monitoring and exam authoring, places 6 peer buttons in a flat action bar (where `Refresh` is styled as the loudest primary blue CTA), and crams four entire B2B subsystems (Bulk Import, Partner API/SDK, LTI 1.3, Multi-Tenant Orgs & GDPR Purge) into scrolling modal popups.
4. **Critical flow & layout bugs verified in the browser:**
   - **P0 Functional/UX Blocker:** `await enterFullscreen()` without a timeout hangs check-in and `"Resume Active Session"` on `/face-verify` whenever `requestFullscreen()` fails to settle after async API calls.
   - **P0 Dead-End Error Screen:** `/report/invalid-token` renders zero interactive links or buttons (`InteractiveNodes: 0`), trapping visitors.
   - **P1 Responsive & CSS Defects:** Live mobile `/` header clips `"Launch Demo →"` (`"Launch D"`) off-screen; `/admin` at `1280×800` breaks emails mid-character (`student@example.c` / `om`) due to global `overflow-wrap: anywhere`; active dark filter tabs on `/admin` render a stray `2.5px` white bottom-border line inside the dark pill (`index.css:1203`); `/report/:token`'s log table renders ~180px narrower than the 5-card KPI grid above it; and 3-column forms inside `760px` modals truncate URLs and slice `<pre>` code blocks behind sticky footers.

---

## 2. Overall Website-Wide Design Problems

### 2.1 Visual Identity & Brand Coherence
- **Two incompatible logos:** `Landing.jsx` uses a custom `32×32` dark obsidian rounded square (`#0b1120`) with a light shield stroke and `#60a5fa` check (`Emblem`) plus `AI PROCTORING ENGINE`. `AppHeader.jsx`, `Login.jsx`, and `LtiCallback.jsx` use a `#1d4ed8` blue rounded square (`.brand-mark`) with a uniform white `ShieldCheckIcon` and no subtitle.
- **Unlinked brand headers:** On `/login`, `/report/:token`, and `/lti/callback`, the `SecureExam` brand mark is `pointerEvents: "none"` or non-navigable—breaking the universal web convention that clicking the product logo returns home (`/`).
- **Split-screen SaaS cliché on `/login`:** The centered 2-column white-form + dark-navy-3-feature-bullets card (`auth-shell`) is one of the most recognizable LLM-generated auth templates on the web.

### 2.2 Information Architecture & Navigation
- **No workspace shell in `/admin`:** Operational monitoring (`Sessions`), content authoring (`Exam Management`), developer integrations (`Partner API & SDK`, `LMS / LTI 1.3`), and compliance (`Organizations & Privacy`) are flattened onto a single route via tabs and 4 oversized modals.
- **Pinned KPI mismatch:** The 5 Proctoring KPI cards (`TOTAL SESSIONS`, `ACTIVE NOW`, `FLAGGED FOR REVIEW`, `TERMINATED`, `AVERAGE SCORE`) remain pinned at the top of `/admin` even when the administrator switches to the `Exam Management` tab to author questions.
- **Inverted investigation hierarchy on `/admin/attempt/:id`:** On flagged sessions with 8 questions, `Assessment Responses & Grading` stacks thousands of pixels of question cards *above* the `Chronological Integrity Log`, forcing a proctor investigating a cheating flag to scroll past the entire exam before seeing a single webcam snapshot.

### 2.3 Typography & Copy Hygiene
- **Vanishing display voice:** `Space Grotesk` is loaded globally in `frontend/index.html` (`weights 600, 700`), yet `index.css` never defines `--font-display`. Every authenticated page and public report falls back to `Inter`, erasing typographic continuity.
- **Ad-hoc micro-size proliferation:** Inline `style={{ fontSize: ... }}` declarations scatter 13+ distinct text sizes across the app (`9.5px`, `10px`, `10.5px`, `11px`, `11.5px`, `0.72rem` [`11.52px`], `0.75rem` [`12px`], `0.76rem`, `0.78rem`, `0.8rem`, `0.8125rem` [`13px`], `0.84rem`, `0.875rem` [`14px`], `0.9rem`, `0.9375rem` [`15px`], `0.95rem`, `1.05rem`), creating subtle visual unevenness.
- **Mid-word character breaking in tables:** `.data-table tbody td { overflow-wrap: anywhere; }` (`index.css:1312`) causes emails (`student@example.c` / `om`) and exam slugs (`fullstack_showcas` / `e_1`) to fracture mid-word at `1280×800`.
- **Database enum & markdown leakage:** `/admin/attempt/:id` displays raw DB identifiers (`mcq_single`, `mcq_multi`, `short_answer`, `exercise_upload`) in pill badges and renders literal markdown backticks (`\`POST /api/attempt/1/event\``) unformatted in question prompts.
- **Stale / contradictory micro-copy:**
  - `/admin` Exam Builder subtitle reads *"Author a complete multi-question **multiple-choice** exam with 2–6 options per item"* even while authoring Coding, Essay, or File Upload questions.
  - `/face-verify` subtitle tells active-session candidates to *"switch assessments underneath"* even when `Choose Your Assessment` is hidden.
  - `/face-verify` mixes `"45 minutes"` in `Selected Assessment` with `"45 min"` in `Choose Your Assessment` directly below it.
  - `/lti/callback` labels its button `"Return to Sign In"` while linking to `/` instead of `/login`.

### 2.4 Color System & Semantic Signal Discipline
- **Theme discontinuity:** Landing (`/`) supports Light and Dark Precision themes (persisted in `localStorage`), whereas `/login`, `/face-verify`, `/exam`, `/admin`, and `/report/:token` are strictly hardcoded to light mode. A visitor browsing `/` in Dark Mode hits an abrupt `#f6f8fb` white flash on every navigation action.
- **Misleading green risk progression:** In `/report/:token` and `/admin/attempt/:id`, cumulative risk points (`2 pts`, `4 pts`, `7 pts`, `11 pts`, `16 pts`) render in **emerald green** (`var(--success)`) right up until `18 pts`, visually communicating that accumulating cheating penalties is "good/healthy." Neutral slate should be used for `< 10 pts`, amber for `10–29 pts`, and crimson for `≥ 30 pts`.
- **Misused primary CTA color:** On `/admin`, `Refresh` uses `.btn--primary` (`#1d4ed8` solid fill), out-shouting meaningful actions like creating exams or reviewing flagged sessions.
- **Low-contrast muted slate reuse:** `#64748b` (`--text-muted` / `--st-dim`) was reused across dark `#0b1120` surfaces (`3.7:1–4.0:1`) and tinted `#f1f5f9` light wells (`4.1:1–4.3:1`), failing WCAG AA `4.5:1`.

### 2.5 Component, Border & Inline-Style Sprawl ("AI-Template Signatures")
- **Nested Rounded Containers ("Card Soup"):** Bento cards on `/` wrap bordered `.lp-artifact` sub-cards; `/admin` wraps `[Exam Builder Card] → [Question Card] → [Test Case Card]`; `/face-verify` wraps 5 separate bordered white cards in a single viewport with equal visual weight.
- **Pill Badge Overload:** Over 15 distinct pill variants compete across screens, including non-interactive card headers (`Selected Assessment`) styled identically to status badges.
- **449 Inline `style={{...}}` Props Across JSX:** Rather than composable CSS classes, nearly 450 inline style objects govern layout, colors, and typography across `AdminDashboard.jsx`, `AttemptDetails.jsx`, `Exam.jsx`, `FaceVerify.jsx`, and the 4 modals.
- **Unstyled Native Browser Controls:** Raw `<input type="file">` (`Choose File | No file chosen`) sits inside styled cards in `ExamImportModal` and `Exam.jsx`.
- **Modal Architecture Abuse:** Native `<dialog>` (`width: min(440px, ...)` overridden via inline `style={{ width: "min(860px, ...)" }}`) lacks a top-right `×` close button, uses cramped 3-column input grids that clip placeholder URLs, and suffers sticky-footer overlap over dark `<pre>` blocks.

---

## 3. Detailed Page-by-Page Audit

### 3.1 Landing Page (`/`)
- **Priority Level:** **High**
- **What Currently Works Well:**
  - Strong above-the-fold product thesis: real cropped H.264 webcam loops (`Normal Reading`, `Head Scratch (2.5s)`, `Look Away (4s)`, `Phone on Screen`) paired with live HUD reticles prove false-positive resistance immediately without requiring webcam permission.
  - Upfront zero-friction role CTAs (`Try Student Exam`, `Explore Admin Console`, `Inspect Sample Signed Audit Report`) plus `"No webcam at work? Demo Camera Mode included"` remove evaluation friction.
  - Consistent Always-Dark Graphite Console (`#0b1120`) for camera and code viewports.
- **What Looks Visually Weak or Unprofessional (Observed on Live Vercel Build):**
  - **Broken mobile header (`390×844`):** `Sign In` and all 4 nav links vanish with no menu button, and `"Launch Demo →"` overflows off the right edge (`x=300..428` in a `375px` viewport, clipping to `"Launch D"`).
  - **Bento grid dead space & template feel:** Equal-height grid rows leave ~`110px` of empty white void inside `Sandboxed Code Auto-Grader` and ~`220px` of empty void inside `Tamper-Evident Audit Seal`. Eyebrow kickers (`ENGINEERED FOR REAL-WORLD EXAMS`), nested light-on-light boxes, and mixed card-header tags (green pills on Cards 1 & 3 vs raw monospace text on Cards 2 & 4) look LLM-templated.
  - **Telemetry stage truncation & clutter:** In `Look Away (4s)`, `HEAD YAW` truncates to `+0.22 (LOOKING_LEF...`. Tiny `9.5px–10.5px` low-contrast labels (`3.7:1`) and an infinite pulsing green dot on a pre-recorded MP4 loop hurt legibility and honesty.
  - **Mobile architecture overflow:** The `720px` SVG pipeline clips nodes `03–04` behind horizontal scroll on mobile, and its subtitle clips at `"...at sca"`.
  - **Misleading API health & cold-start freeze:** Live build hardcodes `"API Online · MediaPipe + YOLO11"` even though Render Free runs MediaPipe + liveness only, shows `"Demo Preview Ready"` in calm blue when offline, and freezes buttons for 20–30s during Render cold starts with no explanation or cancel option. *(Note: Local uncommitted `Landing.jsx`/`Landing.css` drafts address several of these; verify & refine visual proportioning—especially Bento dead space and `HEAD YAW` truncation—before shipping.)*
- **What to Remove, Simplify, Redesign, or Retain:**
  - **Retain:** Hero 2-column split, 4 real webcam demo scenarios, B2B code preview tabs, 1-click demo entry.
  - **Remove:** Uppercase eyebrow kickers above `h2` headings; decorative infinite pulse on simulated demo dot; inline `<code>` pills breaking hero paragraph rhythm.
  - **Simplify:** Navbar down to Brand, 4 section links (collapsible into a clean mobile drawer with `Sign In`), single-button theme toggle, `Sign In`, and `Launch Demo`.
  - **Redesign:** Rebalance Bento grid heights (or convert from rigid 7:5 equal-height bento cards into an asymmetric editorial feature layout with zero vertical dead space); shorten `HEAD YAW` readout string (`+0.22 · LEFT`) so it never truncates; replace fixed `720px` SVG with responsive semantic `<ol>` pipeline cards.

---

### 3.2 Login & Registration Page (`/login`)
- **Priority Level:** **Medium**
- **What Currently Works Well:**
  - Clean `Student` / `Administrator` segmented control that dynamically adjusts placeholders and hides student self-registration in Admin mode.
  - Accessible `45.6px` input heights, password visibility toggle, clear blue `:focus-visible` ring, and specific inline validation alerts.
- **What Looks Visually Weak or Unprofessional:**
  - **Generic AI SaaS split-card template:** The rounded 2-column card (`auth-shell`) pairing a white form pane on the left with a dark `#0f172a` 3-icon marketing checklist on the right is boilerplate SaaS auth UI.
  - **Brand & typography break from `/`:** Uses the royal-blue `.brand-mark` square instead of the Landing emblem, drops `Space Grotesk` on `.auth-heading`, and has a non-clickable `SecureExam` logo (no link back to `/`) unless a separate back link is found.
  - **Awkward mobile stacking (`390×844`):** On phones, the dark marketing pane stacks *below* the login form as a heavy dark block at the bottom of the scroll.
- **What to Remove, Simplify, Redesign, or Retain:**
  - **Retain:** Role segmented control, password show/hide toggle, inline error handling, 1-click demo shortcut box.
  - **Remove:** The right-hand dark marketing bullet pane (`auth-info-pane`)—visitors coming from `/` just saw the product pitch; repeating 3 generic feature blurbs adds zero value.
  - **Redesign:** Convert `/login` into a crisp, focused, single-column architectural check-in card (`max-width: 440px`) set on the subtle drafting canvas with a clickable `← Back to SecureExam` brand header, `Space Grotesk` heading, and unified dark/light theme support.

---

### 3.3 Candidate Pre-Exam Identity Verification (`/face-verify`)
- **Priority Level:** **Critical (P0 Blocker + High Visual Clutter)**
- **What Currently Works Well:**
  - Placing the live camera viewport high in the left column prioritizes face alignment.
  - Explicit `Demo Camera Mode` fallback supports evaluators on work laptops without webcams.
  - Clear active-session detection (`Session #5`) when an ongoing attempt exists.
- **What Looks Visually Weak or Unprofessional (Verified in Live Browser — `final_step_94.png`):**
  - **[P0 Blocker] Check-in & Resume freeze on `enterFullscreen()`:** `enterExamSession` (`FaceVerify.jsx:199–205`) awaits `enterFullscreen()` after 3 sequential API awaits (`POST /start-exam`, `/consent`, `/capture-face`). When `requestFullscreen()` fails to resolve (expired user gesture, headless/embedded webview, or corporate browser policy), the UI hangs indefinitely on `"Completing Demo Camera check-in..."` and `"Resume Active Session"` does nothing on click.
  - **Harsh dashed-oval camera overlay:** `.camera-face-oval` draws a thick `2px dashed` white oval with a `38%` dark outer shadow cutout (`index.css:750`), creating a dated banking-KYC cutout that clashes with the Landing page's surgical corner-bracket reticle and collides with the `CONNECTING` pill on `390×844` mobile.
  - **Redundant 5-card clutter & below-the-fold switcher:** On `1440×900`, the right column's `Selected Assessment` card duplicates the exact title, description, duration, and question count of the `Choose Your Assessment` card directly beneath it—pushing the actual assessment switcher below the bottom fold!
  - **Surprise session creation on Demo Camera button:** Clicking `"No webcam? Continue with Demo Camera"` immediately fires `POST /start-exam` and locks the candidate into the default first exam (`ai_exam_1`) before they can scroll down to select `fullstack_showcase_1`.
  - **Header clipping at `~1265px` & cryptic mobile `"ST"` circle:** Narrower desktop viewports clip `"Sign out"` off the right edge; mobile hides `CANDIDATE CHECK-IN` and collapses the user identity to an unlabeled `"ST"` circle.
  - **Pre-checked GDPR consent & stale copy:** Biometric consent checkbox defaults to `checked={true}` (dark pattern); `"45 minutes"` vs `"45 min"` unit mismatch; active-session subtitle still tells candidates to *"switch assessments underneath"* when the switcher is hidden; checklist icons use 1 green check + 2 blue checks arbitrarily; initial cold-start flashes `"No assessment selected · 0 questions"`.
- **What to Remove, Simplify, Redesign, or Retain:**
  - **Retain:** Multi-frame liveness progress prompts, explicit biometric consent audit logging, Demo Camera capability.
  - **Remove:** The redundant `Selected Assessment` summary card in the right sidebar; duplicate loading text (`"Initializing secure exam session..."` shown simultaneously in banner + button).
  - **Redesign:**
    1. Wrap `enterFullscreen()` in a `700ms` timeout race so fullscreen refusal/hang **never** blocks `navigate("/exam")` (`/exam` already has its own fullscreen enforcement modal!).
    2. Move a compact **Assessment Selector** *above* or cleanly at the top of the right rail so candidates pick their exam *before* clicking Verify or Demo Camera.
    3. Make **Demo Camera** a clear mode toggle (`Use Demo Camera Feed` previewing the simulated feed in the viewport) rather than an immediate session-starting side button, or clearly label the selected exam inside the CTA (`Start "Full-Stack Practical" with Demo Camera`).
    4. Replace the dashed oval cutout with SecureExam's signature corner-bracket optical reticle, require explicit opt-in (`checked={false}` initially) or clear affirmative consent button language, and render skeleton placeholders while `/exams` loads.

---

### 3.4 Lockdown Exam Workspace (`/exam`)
- **Priority Level:** **Critical (Requires Live Re-Verification After Phase 0 Fix)**
- **Inspection Basis:** Live direct-URL redirect behavior verified in browser; workspace layout, question types, `CodeEditor.jsx`, `Webcam.jsx`, `ConfirmDialog.jsx`, and post-submission states audited from source (`Exam.jsx`, `index.css`).
- **What Currently Works Well (Architectural & UI Structure):**
  - Clean 2-column desktop split (`minmax(0, 1fr)` question workspace + `320px` sticky right rail with Question Navigator & live Proctor Camera).
  - Accessible radio/checkbox option cards (`min-height: 52px`, letter badges `A/B/C/D`, `:has(input:focus-visible)` outlines).
  - Functional `CodeEditor` with synced line-number gutter, `Tab` indentation support, sample I/O preview, and proportional hidden-test feedback.
  - Clear `ConfirmDialog` unanswered-question count warning before final submission.
- **Specific UI/UX Problems Identified:**
  - **Direct URL / refresh fragility when `sessionStorage` is empty:** Opening `/exam` directly without `location.state` or `sessionStorage[SESSION_KEY]` aborts active requests and bounces to `/face-verify` instead of hydrating the verified active session from `GET /attempts/active`.
  - **Mobile stacking buries navigation & crowds viewport (`≤ 960px`):** At `max-width: 960px`, `.exam-workspace` stacks the entire Question Card first, followed by the `Question Navigator` (`5`-column grid) and the `4:3` `Proctor Camera` card underneath. On a `390×844` phone during a coding or long-answer question, the candidate cannot see their webcam warning state while typing and must scroll past the entire editor + test cases to jump questions.
  - **Badge clutter in `.question-meta`:** `Question 3 / 8` (blue pill) + `Multi-Select` (grey pill) + `5 pts` (grey pill) + `Answered` (green pill) + `Flag for review` button crowd the top of every question card.
  - **Raw `<input type="file">` in `exercise_upload` (`Exam.jsx:1239`):** Uses a raw browser file input styled with `.form-input` padding, which renders unevenly across Windows Chrome/Edge/Safari compared to a clean dashed dropzone.
  - **`CodeEditor` nested box heaviness (`CodeEditor.jsx:153–258`):** `Sample Test Cases` wraps `.code-sample-preview` (bordered grey box) → `.code-test-card` (bordered white box) → `Sample #1` pill badge → two `.code-io-pre` (bordered grey `<pre>` boxes) = **4 nested bordered rectangles** just to show one `stdin`/`stdout` pair!
  - **Unrendered markdown / code formatting in prompts:** Technical question prompts containing backticks or code snippets render as raw plain text (`question-prompt`).
- **What to Remove, Simplify, Redesign, or Retain:**
  - **Retain:** Sticky exam header with `Timer` + `Finish Exam`, `52px` MCQ option cards, `ConfirmDialog` unanswered guard, `Tab`-aware `CodeEditor`.
  - **Simplify:** Replace the 4 pills in `.question-meta` with clean typographic metadata (`Question 3 of 8  ·  Multi-Select  ·  5 pts`) and a subtle status indicator; flatten `CodeEditor` test cases into a sleek tabbed `Test 1 | Test 2` dark/light console bar without 4-level box nesting.
  - **Redesign:** On mobile (`≤ 960px`), dock a compact sticky bottom bar (`Prev | Q 3/8 (Palette Drawer) | Next`) and collapse the live camera preview into a compact `56×42px` corner picture-in-picture badge in the sticky header so the question owns the screen. Replace raw `<input type="file">` with a tactile file dropzone.

---

### 3.5 Admin & Proctor Console (`/admin`)
- **Priority Level:** **Critical**
- **What Currently Works Well:**
  - Fast client/server filtering across `All`, `Ongoing`, `Flagged`, `Terminated`, `Completed`, and `Pending Grading`.
  - High-density desktop table at `1440×900` exposes risk score, frame telemetry, liveness status, and one-click `Inspect`.
  - Responsive `@container (width < 680px)` fallback prevents horizontal page overflow on mobile.
- **What Looks Visually Weak or Unprofessional (Verified in Live Browser):**
  - **Single-page + 4-modal IA overload:** Monitoring, Exam Bank, Multi-Question Builder, Bulk Import, Partner API/SDK, LTI 1.3, and Multi-Tenant GDPR Governance are all dumped onto `/admin`.
  - **Pinned KPI pollution:** All 5 Proctoring KPI cards stay visible when switching to `Exam Management`.
  - **Flat 6-button action bar with inverted CTA priority:** `Flag Abandoned`, `Refresh` (**solid primary blue!**), `Partner API & SDK`, `LMS / LTI 1.3`, `Organizations & Privacy`, and `Export CSV` sit side-by-side as peers; wraps into 3 awkward rows on mobile.
  - **CSS bug on active dark tabs (`index.css:1203`):** `.filter-tab[role="tab"][aria-selected="true"]::after` draws a `2.5px solid #ffffff` underline *inside* the bottom of the `#0f172a` dark active tab pill (`Sessions 5` / `Exam Management 2`).
  - **Truncated search input placeholder:** `.search-box` (~`230px`) clips its own placeholder to `"Search student, exam, or #"` at both `1440×900` and `1280×800`.
  - **Severe mid-word table breaking at `1280×800`:** `overflow-wrap: anywhere` breaks `student@example.com` into `student@example.c` / `om` and `fullstack_showcase_1` into `fullstack_showcas` / `e_1`. At `~850–1024px`, the `5` KPI cards snap into an uneven `3 + 2` grid and the `Inspect` column clips off-screen horizontally.
  - **Mobile vertical bloat (`390×844`):** Five full-width `110px`-tall KPI cards consume `~600px` vertically (pushing tabs to `y ≈ 1032px`), and each mobile session card stretches `450–550px` tall (`5` rows = `2,332px`) with 4-line telemetry text squeezed into a `170px` right column.
  - **Exam Management & Builder flaws:**
    - `Configured Exams` squeezes exam descriptions into 6+ narrow lines in `TITLE` while `EXAM ID` and `DURATION` sit wide open.
    - Exam Builder header falsely claims *"Author a complete multi-question **multiple-choice** exam with 2–6 options per item"* for all 6 question types.
    - 3-level nested bordered boxes (`Builder Card → Question Card → Test Case Card`) with no collapsible question outline.
- **Audit of the 4 Admin Modals (`1440×900` & `390×844`):**
  - **Systemic modal flaws:** Zero modals have a top-right `×` close button; 3-column form grids inside `~760px` dialogs narrow inputs to `~215px` and truncate URL placeholders (`https://canvas.instruc...`, `https://partner.example.cor`, `https://example.edu/logo.p...`); wide 5–6 column tables inside `PartnerIntegrationsModal`, `LtiPlatformsModal`, and `OrgGovernanceModal` overflow horizontally on `390×844` mobile.
  - **`ExamImportModal`:** No sticky footer (`Validate & Preview` / `Confirm Import` hidden below scroll fold on open); raw unstyled `<input type="file">`.
  - **`PartnerIntegrationsModal`:** Dark `#0f172a` SDK `<pre>` block at the bottom is physically sliced mid-code by the sticky white `Close` bar.
  - **`OrgGovernanceModal`:** `Dry-Run Preview` renders duplicate blue summary boxes (top + bottom, with the bottom box clipped by the sticky footer); on HTTP `403`, displays `"Admin role required"` yet leaves the entire create-org form enabled underneath; no active org switcher exists in `AppHeader`.
- **What to Remove, Simplify, Redesign, or Retain:**
  - **Redesign IA into a true Admin Workspace Shell:** Persistent left sidebar on desktop (collapsible drawer on mobile) with 4 clean views: **1. Sessions**, **2. Assessments & Builder** (with Bulk Import drawer), **3. Integrations** (Partner SDK/Webhooks + LTI 1.3 tabs), and **4. Organization & Privacy**. No more heavyweight B2B forms trapped inside `<dialog>` popups!
  - **Fix table, tabs, & KPIs:** Remove `::after` white line on `.filter-tab--active`; replace `overflow-wrap: anywhere` on email/ID columns with `white-space: nowrap; text-overflow: ellipsis` + tooltip; demote `Refresh` to an icon+label secondary button; widen search input to `280px+`; make mobile KPIs a compact `2×2` + `1` grid.

---

### 3.6 Session Audit & Proctor Review (`/admin/attempt/:id`)
- **Priority Level:** **High**
- **What Currently Works Well:**
  - **Best component in the product:** The `Proctor Review & Override` card (`Clear False Positive`, `Keep Flagged`, `Confirm Violation` semantic radio cards + audit justification + `Save Review Decision`) is intuitive, clear, and purposeful.
  - `Chronological Integrity Log` with inline webcam thumbnails + `View Snapshot` lightbox gives immediate visual proof.
  - Mobile `@container` table-to-card transformation produces zero horizontal overflow (`375px` clean fit).
- **What Looks Visually Weak or Unprofessional (Verified in Live Browser — `final_step_75.png`):**
  - **Wrong vertical priority for proctors:** On Session #2 (`Flagged` with 8 questions), all 8 `Assessment Responses & Grading` cards stack *above* the `Chronological Integrity Log`, burying the cheating snapshots thousands of pixels down the page.
  - **Broken file-upload grading UX:** Question 8 (`exercise_upload`) prints `"Attachment: notes.txt"` as **dead plain text**—the instructor cannot download or preview the student's submitted file!
  - **Raw DB enum badges & unrendered markdown:** Question headers show raw `mcq_single`, `mcq_multi`, `short_answer`, `coding`, `exercise_upload` pills, and Question 6 displays literal backticks (`\`POST /api/attempt/1/event\``) instead of `<code>`.
  - **KPI & Seal glitches:** `ACADEMIC SCORE` wraps `"17.67/33"` and `"pts"` onto two awkward lines; `StatusBadge` is duplicated in the header and right below in the review card; cumulative risk points `< 18 pts` (`7 pts`, `11 pts`, `16 pts` in `final_step_75.png`) render in reassuring **green**; a `403` error on seal verification flashes an alarming red `Seal Invalid` badge (confusing auth error with cryptographic tampering); button loading label `"Sealing..."` sounds like creating rather than verifying.
  - **Snapshot Lightbox gaps:** No `← Previous / Next →` keyboard or button navigation between violation snapshots, and no top-right `×` close button.
- **What to Remove, Simplify, Redesign, or Retain:**
  - **Retain:** `Proctor Review & Override` 3-choice radio cards, HMAC-SHA256 certificate bar, annotated snapshot thumbnails.
  - **Redesign:** Introduce 2 clean sub-tabs (or side-by-side split on wide desktop) below the Proctor Review card: **`Integrity Timeline & Snapshots`** (default active when `Flagged` or `Terminated`) and **`Responses & Manual Grading (N pending)`**. Map all question enums to human labels, render inline backtick `<code>`, wire `"Attachment: notes.txt"` as a real download link (`data_uri` / blob download), color cumulative risk `< 10 pts` neutral slate (`10–17` amber, `18+` deep amber/crimson), and add `Prev / Next` navigation to the Snapshot Lightbox.

---

### 3.7 Public Signed Shared Audit Report (`/report/:token`)
- **Priority Level:** **High (P0 Dead-End on Invalid Token + Layout Alignment Bug)**
- **What Currently Works Well:**
  - Clean read-only institutional framing with one-click `Print / Save PDF` and dedicated `@media print` stylesheet (`index.css:2045`) that expands evidence images for PDF archival.
  - Graceful mobile card stacking with zero horizontal overflow.
- **What Looks Visually Weak or Unprofessional (Verified in Live Browser):**
  - **[P0 UX Dead-End] Invalid/expired token screen (`/report/invalid-token-123`):** Renders a centered error card with **zero links or buttons** (`InteractiveNodes: 0`, non-clickable logo), stranding the visitor completely.
  - **Desktop width misalignment bug (`1440×900`):** The `Chronological Integrity Log` table wrapper renders ~`180px` narrower on the right edge than the 5-card KPI grid and alert banner directly above it!
  - **KPI wrapping & color bugs:** `SESSION WINDOW` orphans `"PM"` onto a new line (`Dec 29, 2026, 03:13` / `PM`); climbing `CUMULATIVE RISK` scores (`2..16 pts`) render in bright green.
  - **Brand disconnect:** Drops Landing's emblem and `Space Grotesk` headings; non-clickable header logo; `SHARED AUDIT REPORT` tag vanishes completely on mobile.
- **What to Remove, Simplify, Redesign, or Retain:**
  - **Retain:** `@media print` PDF layout, 5-metric summary strip, read-only integrity timeline.
  - **Redesign:** Force `.table-wrapper` and `.data-table` to `width: 100%` matching `.kpi-grid`; format timestamps compactly (`Dec 29, 2026 · 3:13 PM`) with `white-space: nowrap` or clean 2-line date/time split; fix cumulative risk color ramp; make the header logo link to `/`; and add `"Return to SecureExam Home"` + `"Open Sample Demo Report"` recovery buttons on the invalid-token error card.

---

### 3.8 LTI 1.3 SSO Callback (`/lti/callback`)
- **Priority Level:** **Low**
- **What Currently Works Well:**
  - Fast client-side hash parsing, JWT expiration check, URL hash scrubbing (`history.replaceState`), and clean centered card layout on both desktop and mobile (`final_step_65.png`).
- **Specific UI/UX Problems Identified:**
  - **Mislabeled recovery destination (`LtiCallback.jsx:106`):** The primary CTA reads `"Return to Sign In"` (`<Link to="/">`), which actually sends the user to the public Landing Page (`/`) instead of `/login`!
  - **Brand disconnect:** Non-clickable `.brand-mark` blue square icon instead of the unified SecureExam emblem.
- **Recommended Improvements:**
  - Provide two explicit actions on LTI launch failure: primary `"Go to Sign In"` (`to="/login"`) and secondary `"SecureExam Home"` (`to="/"`), using the unified clickable brand header.

---

## 4. Desktop vs. Mobile Findings

| Surface / Dimension | Desktop (`1440×900`) & Laptop (`1280×800`) | Mobile (`390×844`) |
|---|---|---|
| **Global Navigation** | Landing packs 9 items in `64px` bar; `/face-verify` at `~1265px` clips `"Sign out"` off right edge. | Live Landing hides `Sign In` + all 4 links with no menu and clips `"Launch Demo →"` (`"Launch D"`). `AppHeader` drops role tags and shows cryptic `"ST"` / `"AD"` circles. |
| **Hero & Above-the-Fold** | Balanced 2-column hero on `/`; on `/face-verify`, duplicate `Selected Assessment` card pushes exam switcher below the `900px` fold. | Hero copy pushes Telemetry Stage below fold; `/face-verify` puts `"Verify Identity & Start Exam"` *above* selected exam details, rules, and consent! |
| **Data Tables (`/admin`, `/report`)** | At `1280×800`, `overflow-wrap: anywhere` breaks emails mid-word (`student@example.c` / `om`). On `/report/:token`, log table is ~`180px` narrower than KPI row above it. | `@container` converts main tables to cards (zero page overflow), **but** session cards stretch `450–550px` tall (`2,332px` for 5 rows!) and tables *inside* Admin Modals still overflow horizontally. |
| **KPI Summary Grids** | `5` columns at `1440px`/`1280px`; snaps to awkward `3 + 2` grid with empty 6th slot at `~850–1024px`. `17.67/33 pts` and `03:13 PM` wrap awkwardly. | Stacks `5` full-width `110px`-tall cards (`~600px` height), pushing `/admin` tabs & content completely off-screen (`y ≈ 1032px`). |
| **Diagrams & Code Blocks** | `720px` Architecture SVG fits desktop; B2B code `<pre>` shows horizontal scrollbar; Partner SDK `<pre>` sliced by modal sticky footer. | Live Architecture SVG clips nodes `03–04` and subtitle (`"...at sca"`); `solution.py` status bar wraps onto 2 cramped lines. |
| **Touch Targets & Controls** | Compact `28px–34px` pills/tabs acceptable for mouse pointers. | Live theme buttons (`28px`), scenario pills (`29px`), and code tabs (`28px`) fall well below `44×44px` touch target guidance; Demo Camera button text nearly touches borders. |

---

## 5. Component-Level Improvement Recommendations

1. **Unified Brand Emblem & `AppHeader` (`AppHeader.jsx`, `Landing.jsx`, `Login.jsx`, `LtiCallback.jsx`):**
   - Extract **one shared `<BrandLogo />` component** using the Landing page's signature dark architectural shield (`#0b1120` container, crisp shield outline, `#60a5fa` checkmark, `Space Grotesk` `"SecureExam"` wordmark).
   - Always link the logo appropriately (`/` on public/auth/report routes, `/admin` in admin workspace, disabled only during active `/exam` lockdown).
   - Add `min-width: 0; overflow: hidden; text-overflow: ellipsis` on user email pills, and on mobile show an interactive account menu chip (`ST ▾`) revealing the full signed-in email + role + Sign Out.

2. **Enterprise Admin Shell (`AdminShell` replacing flat `/admin` toolbar + 4 modals):**
   - Desktop: `240px` left navigation rail (`Sessions`, `Assessments`, `Integrations`, `Governance`) + clean content pane (`max-width: 1280px`).
   - Mobile: Sticky top bar with slide-over navigation drawer.
   - Eliminates all 4 feature-stuffed modals by giving *Bulk Import*, *Partner API & SDK*, *LTI 1.3 Platforms*, and *Organizations & Privacy* full, breathable page layouts with proper tables and single scroll containers.

3. **Buttons (`.btn`):**
   - Enforce strict visual hierarchy: **at most ONE solid `.btn--primary` (`#1d4ed8`) per view/section**. Demote utility actions (`Refresh`, `Export CSV`, `Flag Abandoned`) to `.btn--secondary` or `.btn--ghost`.
   - Standardize heights: `36px` (`sm`, desktop-only utility), `42px` (`md` default), `48px` (`lg` hero/auth), and enforce `min-height: 44px` across all interactive controls under `@media (pointer: coarse)`.

4. **Cards & Containers (Eliminating "Card Soup"):**
   - **Maximum 2 container levels:** Outer `.card` (`12px` radius, `1px solid var(--border)`, `--shadow-xs`) on `--bg-canvas` (`#f6f8fb`). Any grouping *inside* a card must use **top/bottom hairline dividers (`1px solid var(--border)`)** or a **borderless tonal well (`background: var(--bg-subtle); border: none; border-radius: 8px`)**—never bordered cards inside bordered cards inside bordered cards!

5. **Badges & Metadata Tags (Stopping "Badge Inflation"):**
   - Reserve pill badges (`border-radius: 999px`) **strictly for dynamic system/session statuses** (`Ongoing`, `Completed`, `Flagged`, `Terminated`, `API Online`, `Seal Verified`).
   - Convert static metadata (`42 frames`, `5 pts`, `Single Choice`, `Python`, `Selected Assessment`) into **plain monospace kickers or subtle square-cornered tags (`4px` radius, no border, muted text)** so true status alerts pop immediately.

6. **Data Tables (`.data-table`):**
   - Remove blanket `overflow-wrap: anywhere` from `.data-table tbody td`! Apply `white-space: nowrap` to `Started`, `Score`, `Status`, `Risk Score`, and `Action`; apply `max-width: 220px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap` (with `title` attribute) to `Student` emails and `Exam ID` slugs so they never fracture mid-character at `1280×800`.
   - Ensure `.table-wrapper` and `.data-table` explicitly set `width: 100%` so tables never render narrower than sibling `.kpi-grid` rows (`/report/:token` bug).
   - Redesign mobile `@container (width < 680px)` cards into a **compact 3-row summary card** (Row 1: Email + Status Pill; Row 2: Exam ID · Score · Risk Pts; Row 3: 1-line summary + `Inspect →` button), cutting mobile card height from `~500px` down to `~130px`.

7. **Camera Stage & Optical Reticle (`FaceVerify.jsx`, `Webcam.jsx`, `Landing.jsx`):**
   - Retire `.camera-face-oval` (`2px dashed` white oval + spotlight cutout). Replace it with the same **4-corner architectural tracking reticle** (`.face-reticle` with `16px` L-brackets that shift from `#60a5fa` idle → `#fbbf24` liveness capturing → `#34d399` verified) used on the Landing Telemetry Stage!

8. **File Upload Dropzone & Modals (`ConfirmDialog`, Lightbox):**
   - Create a reusable `<FileDropzone />` component (dashed `1.5px` slate border, upload icon, file-type & MB constraints, drag-over cobalt state, selected file chip + Remove button) to replace raw `<input type="file">` in `Exam.jsx` and Bulk Import.
   - Add an accessible top-right `×` icon button to every `<dialog>` (`ConfirmDialog` & `SnapshotLightbox`), and add `← Prev` / `Next →` keyboard + button navigation to `SnapshotLightbox`.

---

## 6. Proposed Design Direction & Visual Identity

### Aesthetic North Star: **"The Calibrated Optical Instrument"**
SecureExam should feel like a piece of Swiss-engineered academic & forensic software—think **Linear's structural discipline + Stripe Docs' typographic clarity + an optical camera viewfinder**:

- **Distinctive, Not Template-Driven:** Most EdTech tools look either like playful pastel school apps or generic Tailwind SaaS templates. SecureExam owns a natural visual tension that no generic SaaS shares: **calm, high-legibility paper surfaces for human reading and grading** juxtaposed against **an always-dark `#0b1120` optical instrument housing whenever a camera, computer-vision reticle, or code execution sandbox appears**.
- **Consistent Without Making Every Page Identical:**
  - **Landing (`/`) — *Editorial & Demonstrative*:** Wide architectural grid, expressive `Space Grotesk` display headlines, interactive Telemetry Simulator, asymmetric feature narrative (no empty bento boxes).
  - **Auth & Check-In (`/login`, `/face-verify`) — *Calm & Focused*:** Single-focus centered check-in flow, zero marketing noise, signature corner-bracket camera reticle, unmistakable step sequence (`1. Select Assessment → 2. Consent & Liveness → 3. Enter Lockdown`).
  - **Exam Workspace (`/exam`) — *Zero-Distraction Paper*:** Chrome recedes completely; warm-cool neutral canvas, generous `68ch` reading measure, crisp monospace timer and code runner, unobtrusive corner proctor indicator.
  - **Admin & Audit (`/admin/*`, `/report/:token`) — *High-Density Forensic Ledger*:** Left workspace rail, crisp hairlines, tabular numerals, instant evidence inspection without scrolling past 8 essay cards.

---

## 7. Proposed Design System & Reusable Component Improvements

### 7.1 Unified Typography Scale (`index.css` & `Landing.css`)
Expose `--font-display` globally in `index.css` so every route speaks the same typographic language:
- `--font-display`: `"Space Grotesk", "Inter", system-ui, sans-serif` — Page titles (`.page-title`), brand wordmark, hero/section headings, and KPI numerals (`font-weight: 600–700`, `letter-spacing: -0.025em`).
- `--font-sans`: `"Inter", system-ui, -apple-system, sans-serif` — Body copy, exam questions, form inputs, table cells, and buttons.
- `--font-mono`: `"JetBrains Mono", ui-monospace, monospace` (`font-variant-numeric: tabular-nums`) — Strictly for timers, risk scores, timestamps, exam IDs, SHA-256 seals, and code editors.

| Role | Token / Class | Size | Weight | Line Height | Usage |
|---|---|---|---|---|---|
| Hero Display | `--text-display` | `clamp(2.25rem, 4.4vw, 3.375rem)` | `700` | `1.05` | Landing H1 only |
| Page Title | `--text-h1` | `1.5rem` (`24px`) | `700` | `1.2` | `/face-verify`, `/admin/*`, `/report`, `/login` H1 |
| Section Heading | `--text-h2` | `1.125rem` (`18px`) | `600` | `1.3` | Major section & card titles |
| Question / Lead | `--text-lead` | `1.0625rem` (`17px`) | `600` | `1.5` | Exam question prompts |
| Body Default | `--text-body` | `0.9375rem` (`15px`) | `400` | `1.55` | Standard prose & form inputs |
| UI Control / Table | `--text-ui` | `0.84375rem` (`13.5px`) | `500–600` | `1.4` | Buttons, nav links, table cells, labels |
| Telemetry / Micro | `--text-micro` | `0.75rem` (`12px` **hard floor**) | `600` | `1.35` | Monospace chips, table headers, timestamps (**nothing `< 12px`**) |

### 7.2 Unified Color System & Optional App-Wide Theme Support
Consolidate `--lp-*` and `:root` variables into a single canonical token sheet in `index.css` (supporting `[data-theme="dark"]` on `:root` or cleanly scoping dark mode with smooth transition):
- **Light Surfaces:** `--bg-canvas: #f6f8fb`, `--bg-surface: #ffffff`, `--bg-subtle: #f1f5f9`, `--border: #e2e8f0`, `--border-strong: #cbd5e1`.
- **Light Text (WCAG AA Verified):** `--text-primary: #0b1120` (`18.8:1`), `--text-secondary: #334155` (`10.3:1`), `--text-muted: #475569` (`7.1:1` on white, `6.4:1` on `#f1f5f9` — replaces `#64748b` on light surfaces!).
- **Always-Dark Optical & Code Surfaces:** `--console-bg: #0b1120`, `--console-panel: #111827`, `--console-border: #1e293b`, `--console-ink: #f1f5f9`, `--console-muted: #94a3b8` (`7.0:1` on `#0b1120`).
- **Primary Action:** `--primary: #1d4ed8` (`#1e40af` hover; `#2563eb` in dark theme for `5.17:1` white-text contrast).
- **Risk & Integrity Ramp:**
  - `0–9 pts` (Low/Baseline): Neutral Slate (`#334155` text, `#cbd5e1` bar) — **never green for non-zero risk points!**
  - `10–17 pts` (Elevated Warning): Amber (`#b45309` text, `#d97706` bar)
  - `18–29 pts` (Flagged for Review): Deep Amber-Orange (`#9a3412` text, `#ea580c` bar)
  - `30+ pts` / Hard Breach: Crimson (`#b91c1c` text, `#dc2626` bar)

### 7.3 Spacing, Radius & Elevation Discipline
- **8px Spatial Grid (with 4px micro-step):** `4px`, `8px`, `12px`, `16px`, `24px`, `32px`, `48px`, `72px`.
- **Tighter, More Architectural Radii:** Shift down slightly from bubbly `16px–18px` cards to crisper technical radii: `--radius-xs: 4px` (tags), `--radius-sm: 6px` (compact buttons/code), `--radius-md: 8px` (inputs/buttons), `--radius-lg: 12px` (cards/tables/modals).
- **Border-First Depth:** `1px solid var(--border)` + subtle `--shadow-xs` (`0 1px 2px rgba(15,23,42,0.04)`) on cards; reserve `--shadow-lg` strictly for floating dialogs/popovers.

---

## 8. Prioritized Implementation Roadmap

### Phase 0 — Critical Blockers & Dead-Ends (`Critical` / Must Ship First)
| ID | Priority | Affected Files | Problem Addressed | Expected Result |
|---|---|---|---|---|
| **P0.1** | **Critical** | `utils/fullscreen.js`, `pages/FaceVerify.jsx`, `pages/Exam.jsx` | `await enterFullscreen()` hangs indefinitely when `requestFullscreen()` never settles after async API calls; direct `/exam` load bounces to `/face-verify` when `sessionStorage` is empty. | `enterFullscreen()` times out safely after `700ms` and **never** blocks routing to `/exam`; `/exam` hydrates verified active attempts from `GET /attempts/active` on direct load/refresh; live browser inspection of `/exam` is immediately unblocked. |
| **P0.2** | **Critical** | `pages/SharedReport.jsx`, `pages/LtiCallback.jsx` | `/report/invalid-token` has `0` interactive controls (user trapped); `/lti/callback` button says `"Return to Sign In"` but links to `/`. | Invalid report screen includes `"Return to SecureExam"` (`/`) and `"Try Sample Audit Report"` recovery actions; LTI error screen accurately links `"Go to Sign In"` → `/login` and `"Home"` → `/`. |
| **P0.3** | **Critical** | `pages/AttemptDetails.jsx` | Graders cannot download or inspect student file attachments (`"Attachment: notes.txt"` is dead text); `403` error on seal endpoint falsely flashes red `Seal Invalid`. | File attachments render as clickable download/preview buttons (`data_uri` download); `401/403`/network errors on seal check display neutral `"Verification Unavailable"` instead of `"Seal Invalid"`. |

### Phase 1 — Unified Design System, Brand Identity & Contrast (`High`)
| ID | Priority | Affected Files | Problem Addressed | Expected Result |
|---|---|---|---|---|
| **P1.1** | **High** | `index.css`, `components/BrandLogo.jsx` (new), `components/AppHeader.jsx`, `pages/Landing.jsx`, `pages/Login.jsx` | Split-personality visual schism between Landing (`Space Grotesk`, dark shield emblem) and App (`Inter`-only, bright-blue square icon, non-clickable logos). | Every route shares one crisp `<BrandLogo />`, `Space Grotesk` headings (`--font-display`), and clickable home/workspace navigation. |
| **P1.2** | **High** | `index.css`, `pages/Landing.css`, `pages/SharedReport.jsx`, `pages/AttemptDetails.jsx`, `pages/AdminDashboard.jsx` | `#64748b` fails WCAG AA contrast on dark panels (`3.7:1`) and tinted wells (`4.1:1`); `12px` floor violated; climbing risk scores (`2..16 pts`) render in green. | All text meets `≥ 4.5:1` contrast (`#475569` muted light, `#94a3b8` muted dark); `12px` minimum text floor enforced; risk scores `< 10 pts` render neutral slate instead of green. |
| **P1.3** | **High** | `index.css` | Active dark tab `.filter-tab[role="tab"][aria-selected="true"]::after` paints a white `2.5px` line inside `#0f172a` pill; `449` inline `style={{...}}` props cause token drift. | Stray white underline artifact removed; recurring inline styles extracted into semantic CSS utility/component classes. |

### Phase 2 — Admin Console Information Architecture Overhaul (`Critical` / `High`)
| ID | Priority | Affected Files | Problem Addressed | Expected Result |
|---|---|---|---|---|
| **P2.1** | **Critical** | `pages/AdminDashboard.jsx`, `App.jsx`, `components/AdminShell.jsx` (new) | Flat `/admin` route dumps KPIs above Exam Builder, puts 6 buttons in a flat strip (`Refresh` as primary blue), and traps 4 B2B subsystems inside cramped modals. | Dedicated Admin Workspace Shell with left sidebar (`/admin/sessions`, `/admin/exams`, `/admin/integrations`, `/admin/governance`), mobile nav drawer, and `Refresh` demoted to secondary button. |
| **P2.2** | **High** | `components/PartnerIntegrationsModal.jsx`, `LtiPlatformsModal.jsx`, `OrgGovernanceModal.jsx`, `ExamImportModal.jsx` | 3-column modal grids truncate URL inputs (`215px`), sticky footers slice dark SDK `<pre>` blocks, mobile modal tables overflow horizontally, duplicate Dry-Run alerts, raw `<input type="file">`. | Converted from cramped `<dialog>` modals into full-width sub-views/drawers with 2-column spacious URL inputs, responsive tables, styled `<FileDropzone />`, single alert feedback, and role-gated forms. |
| **P2.3** | **High** | `index.css`, `pages/AdminDashboard.jsx`, `pages/SharedReport.jsx` | `overflow-wrap: anywhere` breaks emails mid-word at `1280×800`; narrow search box truncates placeholder; `/report/:token` table is `180px` narrower than KPI grid; mobile KPIs & session cards consume `2,900px+` height. | Single-line truncated email/ID cells with tooltips; `280px` search input; `100%`-width report table aligned with KPIs; compact `2`-column mobile KPI grid and `50%` shorter mobile session cards. |

### Phase 3 — Candidate Check-In, Auth & Exam Flow Polish (`High`)
| ID | Priority | Affected Files | Problem Addressed | Expected Result |
|---|---|---|---|---|
| **P3.1** | **High** | `pages/FaceVerify.jsx`, `index.css` | 5-card clutter, duplicate `Selected Assessment` card pushing exam switcher below fold, dashed white spotlight oval, pre-checked GDPR consent, Demo Camera immediately locking default exam, header clipping `"Sign out"` at `1265px`. | Streamlined 2-step check-in: compact Assessment Selector above/beside camera (redundant card deleted), corner-bracket optical reticle, explicit opt-in consent, predictable Demo Camera toggle, skeleton loading state, and truncation-safe `AppHeader`. |
| **P3.2** | **High** | `pages/Exam.jsx`, `components/CodeEditor.jsx`, `index.css` | Mobile sidebar buries Question Navigator below long editors; 4-pill `.question-meta` clutter; 4-level nested boxes in `CodeEditor` sample tests; raw `<input type="file">`; unrendered inline backticks. | Sticky mobile bottom question bar + compact header camera indicator; clean typographic question metadata; flattened tabbed `CodeEditor` test runner; `<FileDropzone />`; inline `<code>` formatting. |
| **P3.3** | **Medium** | `pages/Login.jsx`, `index.css` | Generic 2-column AI-SaaS split auth card with redundant dark marketing pane stacking awkwardly on mobile. | Focused, single-column architectural sign-in card (`440px`) with unified `<BrandLogo to="/" />` and zero boilerplate filler. |

### Phase 4 — Proctor Audit Page & Landing Page Editorial Refinement (`Medium`)
| ID | Priority | Affected Files | Problem Addressed | Expected Result |
|---|---|---|---|---|
| **P4.1** | **High** | `pages/AttemptDetails.jsx`, `index.css` | 8 grading cards bury Integrity Log & snapshots thousands of pixels down; raw DB enum pills (`mcq_single`); `17.67/33 pts` wrap; Lightbox lacks `Prev/Next` and `×`. | Sub-tabs (`Integrity Timeline & Evidence` vs `Responses & Grading`), human-readable question type labels, inline `<code>` rendering, non-wrapping KPI scores, and `← Prev / Next →` + `×` in Snapshot Lightbox. |
| **P4.2** | **Medium** | `pages/Landing.jsx`, `pages/Landing.css` | Reconcile uncommitted local fixes with live visual findings: eliminate ~`110px–220px` Bento card vertical dead space, fix `+0.22 (LOOKING_LEF...` truncation in `HEAD YAW`, verify mobile header & `<ol>` architecture pipeline. | Zero horizontal overflow at `390×844`, honest free-tier `/health` badge & cold-start warm-up toast, balanced Bento card heights with zero empty voids, and untruncated telemetry values. |

---

## 9. Specific Changes to Implement (Actionable Blueprint for Coding Agent)

1. **`frontend/src/utils/fullscreen.js` & `FaceVerify.jsx` (`P0.1`):**
   - In `enterFullscreen()`, race `element.requestFullscreen()` against a `700ms` `setTimeout(() => resolve(false), 700)` so unsettled fullscreen promises never deadlock navigation.
   - In `Exam.jsx`, when `attemptId` is missing from both `location.state` and `sessionStorage`, call `GET /attempts/active` first: if a verified ongoing attempt exists, hydrate `attemptId`, `examId`, `expiresAt`, and `draftAnswers` in place instead of redirecting back to `/face-verify`.
2. **`frontend/src/index.css` Table & Tab Fixes (`P1.3`, `P2.3`):**
   - Delete `.filter-tab[role="tab"][aria-selected="true"]::after` (`lines 1203–1209`).
   - Change `.data-table tbody th, .data-table tbody td` (`line 1312`) from `overflow-wrap: anywhere` to `overflow-wrap: normal`, adding `.cell-truncate { max-width: 220px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }` on email and exam-slug cells and `.cell-wrap { overflow-wrap: break-word; }` only on prose summary cells.
   - On `.table-wrapper .data-table`, ensure `width: 100%; table-layout: auto;` and verify `/report/:token`'s `<section>` wrapper does not constrain inline-size narrower than `.kpi-grid`.
3. **`frontend/src/components/BrandLogo.jsx` & `AppHeader.jsx` (`P1.1`):**
   - Unify the shield emblem SVG across `Landing`, `AppHeader`, `Login`, `SharedReport`, and `LtiCallback`. Set `--font-display: "Space Grotesk", "Inter", system-ui, sans-serif` on `.brand-link`, `.page-title`, `.kpi-value`, and `.auth-heading`.
   - Ensure `.user-pill` has `min-width: 0; flex-shrink: 1;` while `.header-actions > .btn` has `flex-shrink: 0` so `"Sign out"` never clips at `1265px`.
4. **`frontend/src/pages/AdminDashboard.jsx` → Workspace Sub-Routes (`P2.1`, `P2.2`):**
   - Extract a persistent `<AdminShell activeSection="...">` with left navigation (`Sessions`, `Assessments`, `Integrations`, `Governance`).
   - Render the 5 Proctoring KPI cards **only** inside `Sessions`.
   - Render `ExamImport`, `PartnerIntegrations`, `LtiPlatforms`, and `OrgGovernance` as full workspace panels (converting 3-column cramped URL grids to 2-column grids and adding `@container` responsive mobile cards to their tables).
   - Update Exam Builder subtitle dynamically or state: *"Author multi-format assessments combining MCQ, written, sandboxed coding, and file-upload items."*
5. **`frontend/src/pages/AttemptDetails.jsx` (`P0.3`, `P4.1`):**
   - Map `question_type` via `QUESTION_TYPE_LABELS` (`mcq_single` → `"Single Choice"`, `mcq_multi` → `"Multi-Select"`, `short_answer` → `"Short Answer"`, `essay` → `"Essay"`, `coding` → `"Coding"`, `exercise_upload` → `"File Exercise"`).
   - Render `answer.data_uri` on `exercise_upload` items as `<a href={answer.data_uri} download={answer.file_name} className="btn btn--secondary btn--sm">Download {answer.file_name}</a>`.
   - Add segmented sub-tabs (`Integrity Log (${events.length})` | `Responses & Grading (${questions.length})`), defaulting to `Integrity Log` when `status` is `FLAGGED` or `TERMINATED`, and defaulting to `Responses & Grading` when `pending_review` is true on a `COMPLETED` session.
   - Add `Prev` / `Next` arrow buttons + `ArrowLeft` / `ArrowRight` key handlers + top-right `×` close button to `evidence-lightbox-dialog`.

---

## 10. Potential Risks, Dependencies, and Areas Requiring Further Consideration

1. **Mandatory Live Re-Inspection of `/exam` After `P0.1`:** Because `/exam` was blocked in the live headless browser by the `enterFullscreen()` hang, **as soon as `P0.1` is implemented**, the coding agent must open `/exam` in a real browser at `1440×900` and `390×844` and step through all 8 questions of `fullstack_showcase_1` (including running Python/JS code in `CodeEditor` and opening `ConfirmDialog`) to validate visual spacing before starting `P3.2`.
2. **Existing Vitest Test Suite Coupling (`49` Frontend Tests):** `AdminDashboard.test.jsx`, `AttemptDetails.test.jsx`, `FaceVerify.test.jsx`, `Exam.test.jsx`, `LtiCallback.test.jsx`, `OrgGovernanceModal.test.jsx`, `ExamImportModal.test.jsx`, and `SharedReport.test.jsx` assert on specific accessible roles, button labels, and route transitions. When migrating the 4 Admin Modals into `<AdminShell>` sub-routes (`P2.1`/`P2.2`), keep `<Routes>` aliases or update the component harness tests in lockstep so CI stays 100% green.
3. **Preserving Anti-Cheat Lockdown Listeners on `/exam`:** `Exam.jsx` attaches `fullscreenchange`, `visibilitychange`, `blur`, `copy`, `paste`, and `contextmenu` integrity listeners. Refactoring `/exam`'s layout or mobile navigation bar (`P3.2`) **must not** detach those listeners, trigger false `blur` events on internal button clicks, or alter server event payload schemas.
4. **Print / PDF Audit Integrity (`@media print`):** Both `/admin/attempt/:id` and `/report/:token` serve as printable institutional records. If `AttemptDetails.jsx` introduces tabs (`Integrity Log` vs `Responses & Grading` in `P4.1`), `@media print` **must render both sections expanded sequentially** so exported PDFs never omit either the violation log or the graded responses.
5. **Reconciling Uncommitted Local Workspace Files:** Before executing Phase 0, run `git diff` on `frontend/src/pages/Landing.jsx`, `Landing.css`, and `App.jsx` so the already-completed local improvements (route `React.lazy` splitting, `/health` capability honesty, cold-start toast, WAI-ARIA code tabs, and contrast tokens) are preserved and merged cleanly into Phase 1 and Phase 4.2.
