---
name: SecureExam
description: Authoritative, calibrated proctoring and multi-format assessment interface pairing crisp architectural paper surfaces with an always-dark optical telemetry stage.
colors:
  cobalt-seal: "#1d4ed8"
  cobalt-deep: "#1e40af"
  cobalt-mist: "#eff6ff"
  cobalt-border: "#bfdbfe"
  cobalt-signal: "#3b82f6"
  telemetry-cyan: "#38bdf8"
  vellum-paper: "#f6f8fb"
  architectural-canvas: "#f8fafc"
  ledger-white: "#ffffff"
  slate-wash: "#f1f5f9"
  slate-muted: "#e8eef6"
  hairline-slate: "#e2e8f0"
  rule-slate: "#cbd5e1"
  ink-obsidian: "#0f172a"
  ink-body: "#334155"
  ink-muted: "#64748b"
  graphite-console: "#0b1120"
  obsidian-canvas: "#060911"
  graphite-panel: "#111827"
  graphite-border: "#1e293b"
  emerald-verified: "#15803d"
  emerald-tint: "#f0fdf4"
  emerald-border: "#bbf7d0"
  amber-flag: "#b45309"
  amber-tint: "#fffbeb"
  amber-border: "#fde68a"
  crimson-breach: "#b91c1c"
  crimson-deep: "#991b1b"
  crimson-tint: "#fef2f2"
  crimson-border: "#fecaca"
typography:
  display:
    fontFamily: "Space Grotesk, Inter, system-ui, sans-serif"
    fontSize: "clamp(2.25rem, 4.6vw, 3.5rem)"
    fontWeight: 700
    lineHeight: 1.04
    letterSpacing: "-0.035em"
  headline:
    fontFamily: "Space Grotesk, Inter, system-ui, sans-serif"
    fontSize: "clamp(1.375rem, 1.15rem + 1vw, 1.75rem)"
    fontWeight: 700
    lineHeight: 1.2
    letterSpacing: "-0.025em"
  title:
    fontFamily: "Inter, system-ui, -apple-system, BlinkMacSystemFont, Segoe UI, sans-serif"
    fontSize: "1.05rem"
    fontWeight: 700
    lineHeight: 1.3
    letterSpacing: "-0.02em"
  body:
    fontFamily: "Inter, system-ui, -apple-system, BlinkMacSystemFont, Segoe UI, sans-serif"
    fontSize: "0.9375rem"
    fontWeight: 400
    lineHeight: 1.55
    letterSpacing: "0em"
  label:
    fontFamily: "Inter, system-ui, -apple-system, BlinkMacSystemFont, Segoe UI, sans-serif"
    fontSize: "0.8125rem"
    fontWeight: 600
    lineHeight: 1.25
    letterSpacing: "0.01em"
  telemetry:
    fontFamily: "JetBrains Mono, ui-monospace, SFMono-Regular, Menlo, Consolas, monospace"
    fontSize: "0.75rem"
    fontWeight: 600
    lineHeight: 1.4
    letterSpacing: "0.04em"
    fontFeature: "\"tnum\" 1"
rounded:
  sm: "6px"
  md: "10px"
  lg: "14px"
  xl: "18px"
  pill: "999px"
spacing:
  xs: "4px"
  sm: "8px"
  md: "16px"
  lg: "24px"
  xl: "32px"
  2xl: "56px"
components:
  button-primary:
    backgroundColor: "{colors.cobalt-seal}"
    textColor: "{colors.ledger-white}"
    typography: "{typography.label}"
    rounded: "{rounded.md}"
    padding: "8px 16px"
    height: "40px"
  button-primary-hover:
    backgroundColor: "{colors.cobalt-deep}"
  button-secondary:
    backgroundColor: "{colors.ledger-white}"
    textColor: "{colors.ink-obsidian}"
    typography: "{typography.label}"
    rounded: "{rounded.md}"
    padding: "8px 16px"
    height: "40px"
  button-secondary-hover:
    backgroundColor: "{colors.slate-wash}"
  button-danger:
    backgroundColor: "{colors.crimson-breach}"
    textColor: "{colors.ledger-white}"
    typography: "{typography.label}"
    rounded: "{rounded.md}"
    padding: "8px 16px"
    height: "40px"
  button-danger-hover:
    backgroundColor: "{colors.crimson-deep}"
  input-text:
    backgroundColor: "{colors.ledger-white}"
    textColor: "{colors.ink-obsidian}"
    typography: "{typography.body}"
    rounded: "{rounded.md}"
    padding: "10px 14px"
    height: "44px"
  chip-status:
    backgroundColor: "{colors.emerald-tint}"
    textColor: "{colors.emerald-verified}"
    typography: "{typography.telemetry}"
    rounded: "{rounded.pill}"
    padding: "3px 10px"
  card-surface:
    backgroundColor: "{colors.ledger-white}"
    textColor: "{colors.ink-obsidian}"
    rounded: "{rounded.lg}"
    padding: "24px"
  nav-header:
    backgroundColor: "{colors.ledger-white}"
    textColor: "{colors.ink-obsidian}"
    height: "64px"
    padding: "10px 28px"
  stage-telemetry:
    backgroundColor: "{colors.graphite-console}"
    textColor: "{colors.slate-wash}"
    typography: "{typography.telemetry}"
    rounded: "{rounded.lg}"
    padding: "16px"
---

# Design System: SecureExam

## Overview
**Creative North Star: "The Precision Instrument"**

SecureExam is designed like a calibrated scientific instrument set on an architectural drafting table. The workspace surfaces use crisp, high-legibility light paper tones anchored by hairline structural borders and a faint 40px drafting grid on the landing surface, keeping candidate exam sessions calm and admin audit tables scannable over long periods. In deliberate contrast, every optical and machine-learning surface—the live webcam telemetry stage, the identity verification viewport, and code inspection windows—lives inside an always-dark graphite instrument housing so face reticles, bounding boxes, and tabular telemetry readouts achieve immediate optical contrast.

The aesthetic rejects generic AI-startup tropes: there are no neon purple-pink gradients, no blurry floating background blobs, no glassmorphic gimmicks over dense tables, and no fabricated social-proof badges. Every visual element earns its pixel budget by signaling system state, evidence provenance, or actionable hierarchy.

**Key Characteristics:**
- **Dual-Surface Contrast:** Calm architectural paper (`#f6f8fb` / `#ffffff`) for reading, authoring, and auditing paired with an always-dark Graphite Console (`#0b1120`) for live computer-vision telemetry and code.
- **Border-First Precision:** Structure is defined by 1px hairline slate rules (`#e2e8f0`) and subtle tonal paper shifts rather than heavy drop shadows.
- **Monospace Telemetry Discipline:** All risk points, dwell timers, timestamps, head-yaw readings, and cryptographic integrity seals use tabular-numeral JetBrains Mono so numbers align vertically and never jitter during live updates.
- **Honest Signal Color:** Saturated semantic hues appear strictly as functional integrity states—verified, flagged, or breached—never as decorative wallpaper.

## Colors
SecureExam pairs an authoritative institutional cobalt primary with cool architectural neutrals, an always-dark graphite instrument chassis, and three calibrated semantic status triads.

### Primary
- **Cobalt Seal** (`#1d4ed8`): Primary action fills, active navigation indicators, focus outlines, and interactive links across light workspaces.
- **Cobalt Deep** (`#1e40af`): Hover and pressed fill state for primary actions on light surfaces.
- **Cobalt Mist** (`#eff6ff`): Soft informational callout fills, active tab highlights, and ongoing-session badge backgrounds.
- **Cobalt Border** (`#bfdbfe`): Hairline framing for informational alerts and Cobalt Mist status pills.
- **Cobalt Signal** (`#3b82f6`): Primary accent for Dark Precision mode on the landing page, preserving accessible contrast against dark canvases.
- **Telemetry Cyan** (`#38bdf8`): Optical landmark points and secondary vector accents inside the dark telemetry instrument stage.

### Neutral
- **Vellum Paper** (`#f6f8fb`): Primary application canvas behind workspace cards, exam shells, and admin tables.
- **Architectural Canvas** (`#f8fafc`): Landing page light canvas, paired with a subtle 40px drafting grid (`rgba(15, 23, 42, 0.055)`).
- **Ledger White** (`#ffffff`): Elevated cards, sticky headers, form inputs, modals, and data tables.
- **Slate Wash** (`#f1f5f9`): Subtle secondary wells, segmented-control tracks, table headers, and ghost-button hover fills.
- **Slate Muted** (`#e8eef6`): Dense muted containers and subtle secondary dividers inside assessment workspaces.
- **Hairline Slate** (`#e2e8f0`): Default 1px structural border for cards, headers, tables, and section dividers.
- **Rule Slate** (`#cbd5e1`): Stronger 1px border for interactive controls, secondary buttons, and form inputs at rest.
- **Ink Obsidian** (`#0f172a`): Primary text, headings, and dark identity-pane surfaces in the application workspace.
- **Ink Body** (`#334155`): Secondary body copy, form labels, and table cell descriptions.
- **Ink Muted** (`#64748b`): Metadata captions, hints, placeholders, and de-emphasized display sub-phrases.
- **Graphite Console** (`#0b1120`): Always-dark instrument stage background and high-contrast landing headline ink.
- **Obsidian Canvas** (`#060911`): Deep dark-mode page canvas for the landing page's Dark Precision theme.
- **Graphite Panel** (`#111827`): Elevated interior readout cards inside the always-dark telemetry stage.
- **Graphite Border** (`#1e293b`): 1px structural framing inside dark instrument panels and Dark Precision cards.

### Semantic
- **Emerald Verified** (`#15803d`), **Emerald Tint** (`#f0fdf4`), **Emerald Border** (`#bbf7d0`): Clean sessions, passed liveness checks, verified integrity seals, and online API health pills.
- **Amber Flag** (`#b45309`), **Amber Tint** (`#fffbeb`), **Amber Border** (`#fde68a`): Soft behavioral signals, dwell-filtered warnings, and sessions flagged for human proctor review.
- **Crimson Breach** (`#b91c1c`), **Crimson Deep** (`#991b1b`), **Crimson Tint** (`#fef2f2`), **Crimson Border** (`#fecaca`): Hard violations (such as phone detection), terminated sessions, destructive actions, and form validation errors.

### Named Rules
**The Always-Dark Instrument Rule.** Any viewport rendering live webcam frames, computer-vision reticles, bounding boxes, or code windows must sit on Graphite Console (`#0b1120`) regardless of whether the surrounding page is in Light Architectural or Dark Precision mode. Verify that no light-mode toggle bleeds white backgrounds into `.lp-stage` or `.lp-code__window`.

**The Signal-Only Semantics Rule.** Emerald Verified (`#15803d`), Amber Flag (`#b45309`), and Crimson Breach (`#b91c1c`) are reserved exclusively for real integrity states, API health, and destructive confirmations—never for decorative gradients, marketing callouts, or neutral category tags.

## Typography
**Display Font:** Space Grotesk (`"Space Grotesk", "Inter", system-ui, sans-serif`) — geometric, taut, and engineered for high-impact headlines and brand marks on the landing surface.
**Body / UI Font:** Inter (`"Inter", system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif`) — neutral, legible at dense table and exam-question sizes with clear weight separation.
**Telemetry / Mono Font:** JetBrains Mono (`"JetBrains Mono", ui-monospace, SFMono-Regular, Menlo, Consolas, monospace`) — crisp monospace with tabular numerals (`font-variant-numeric: tabular-nums`) for risk scores, timestamps, dwell timers, and code snippets.

### Hierarchy
- **Display** (700, `clamp(2.25rem, 4.6vw, 3.5rem)`, line-height `1.04`, tracking `-0.035em`): Landing hero headline (`Space Grotesk`), with balanced wrapping and muted secondary clause contrast.
- **Headline** (700, `clamp(1.375rem, 1.15rem + 1vw, 1.75rem)`, line-height `1.2`, tracking `-0.025em`): Page titles, authentication headings, and landing section headers.
- **Title** (700, `1.05rem`, line-height `1.3`, tracking `-0.02em`): Brand wordmark, card titles, modal headings, and assessment section labels.
- **Body** (400, `0.9375rem`, line-height `1.55`, measure `≤ 540px` in hero prose): Exam questions, candidate instructions, and general UI copy.
- **Label** (600, `0.8125rem`, line-height `1.25`, tracking `0.01em`): Form field labels, buttons, segmented controls, and table column headers.
- **Telemetry** (600, `0.75rem`, line-height `1.4`, tracking `0.04em`, tabular numerals): Monospace status chips, risk point counters (`0 / 30 PTS`), dwell timers (`0.0s / 3.0s`), timestamps, and eyebrow tags.

### Named Rules
**The Tabular Telemetry Rule.** Every numeric readout that updates live or aligns in an audit table (risk points, dwell seconds, head yaw, timestamps, and exam scores) must use JetBrains Mono with `tabular-nums` so digits never shift horizontally during state transitions.

## Layout
SecureExam uses generous horizontal breathing room on wide screens paired with disciplined container caps so tables never clip and reading lines stay comfortable.

- **Containers:** Primary workspace containers cap at `1400px` (`.container`) with fluid horizontal padding (`clamp(1rem, 2.2vw, 1.75rem)`); narrow focused workspaces cap at `1120px` (`.container--narrow`); the landing page container caps at `1380px` (`.lp-container`, `padding: 0 clamp(16px, 2.2vw, 28px)`).
- **Sticky Navigation:** Top bars lock to `64px` minimum height with single-line, `white-space: nowrap` links and `scroll-margin-top: 76px` on anchored sections.
- **Grid & Composition:** The landing hero pairs copy and the live telemetry stage in a `1fr : 1.08fr` two-column grid with a `56px` gap; dual-role demo tours split `1fr : 1fr` (`20px` gap); the authentication shell splits `1.05fr : 0.95fr` inside a `980px` card.
- **Spacing Rhythm:** Built on a 4px base (`4px`, `8px`, `16px`, `24px`, `32px`, `56px`), with generous section padding (`72px–80px` desktop, `48px–64px` mobile) and compact `8px–14px` control clusters.
- **Breakpoints:**
  - `1080px`: Collapse inline landing navigation links to keep the top bar single-line.
  - `960px`: Stack hero grid, capability bento cards, and exam split layouts to single column; compress ledger to 3 columns.
  - `820px`–`860px`: Stack authentication shell and verification panels.
  - `720px`: Hide secondary navbar health pill and ghost button; stack tour cards and 2-column ledger.
  - `640px`: Compact header brand tag and user pill to avatar-only on mobile workspaces.
  - `480px`: Full-width hero CTAs, tighter `16px` gutters, and hidden session sub-labels.

## Elevation & Depth
Elevation is **border-first with calibrated lift**: flat 1px structural borders (`#e2e8f0`) and subtle tonal paper shifts (`#f6f8fb` canvas → `#ffffff` surface) carry 90% of visual hierarchy. Shadows stay whisper-quiet on standard cards and deepen only when an element interrupts the document flow (native modal dialogs) or anchors the focal telemetry instrument.

### Shadow Vocabulary
- **Micro Lift (`xs`):** `0 1px 2px rgba(15, 23, 42, 0.05)` — Primary buttons, standard cards, active segmented pills, and data table wrappers.
- **Card Ambient (`sm`):** `0 1px 3px rgba(15, 23, 42, 0.08), 0 1px 2px rgba(15, 23, 42, 0.04)` — Subtle hoverable panels and landing cards.
- **Shell Elevation (`md`):** `0 8px 24px -6px rgba(15, 23, 42, 0.1), 0 2px 6px -2px rgba(15, 23, 42, 0.05)` — Centered authentication shell and elevated popovers.
- **Dialog Overlay (`lg`):** `0 20px 40px -12px rgba(15, 23, 42, 0.18)` — Native `<dialog>` confirmation modals and evidence snapshot lightboxes.
- **Instrument Stage (`stage`):** `0 24px 48px -24px rgba(15, 23, 42, 0.35), 0 2px 6px rgba(15, 23, 42, 0.06)` — Deep ambient shadow anchoring the always-dark telemetry console on light surfaces.
- **Focus Ring (`focus`):** `0 0 0 3px rgba(29, 78, 216, 0.12)` — Soft cobalt halo on focused text inputs, paired with a `2.5px solid #1d4ed8` (`2px` offset) `:focus-visible` outline for keyboard navigation.

### Named Rules
**The Border-First Hierarchy Rule.** Never rely on drop shadow alone to separate a card from Vellum Paper (`#f6f8fb`). Every elevated surface must carry an explicit `1px solid` border (`#e2e8f0` on light, `#1e293b` on dark) so boundaries stay crisp on low-contrast displays and in print/PDF audit reports (`@media print` strips all box-shadows).

## Shapes
Corner geometry scales proportionally with container mass, keeping controls tactile without feeling bubbly or toy-like:
- **Small (`6px`):** Compact icon actions, skip links, inline code chips, and YOLO bounding-box corners.
- **Medium (`10px`):** Primary/secondary buttons, form inputs, alert banners, segmented control tracks, and feature list rows.
- **Large (`14px`–`16px`):** Workspace cards, table wrappers, telemetry stage chassis (`16px`), and inner video monitors (`12px`).
- **Extra-Large (`18px`):** Split authentication shell and high-prominence modal dialogs.
- **Pill (`999px`):** Status badges, telemetry health indicators, eyebrow tags, and user identity pills.

## Components

### Primary Button
Authoritative institutional action for high-priority commitments (launch exam, start demo, save review decision).
- **Shape & Spacing:** `10px` radius (`8px` for small), `40px` min-height (`46px` large, `34px` small), `8px 16px` padding, single-line `600` weight text.
- **Colors:** Cobalt Seal (`#1d4ed8`) fill with Ledger White (`#ffffff`) label and Micro Lift shadow.
- **States:** Hover darkens to Cobalt Deep (`#1e40af`); active applies `translateY(1px)` tactile press on landing CTAs; focus-visible shows `2.5px solid #1d4ed8` outline at `2px` offset; disabled drops to `0.55` opacity with `not-allowed` cursor.

### Secondary & Ghost Buttons
Structured supporting actions (explore console, sign in, cancel) that never compete with the primary CTA.
- **Shape & Spacing:** Matches Primary Button geometry (`10px` radius, `40px` min-height, `8px 16px` padding).
- **Colors:** Secondary uses Ledger White (`#ffffff`) fill, Ink Obsidian (`#0f172a`) text, and `1px solid` Rule Slate (`#cbd5e1`) border; Ghost uses transparent fill with Ink Body (`#334155`) text.
- **States:** Hover shifts fill to Slate Wash (`#f1f5f9`) or darkens border to Ink Muted (`#64748b`); focus-visible shows cobalt outline; disabled drops to `0.55` opacity.

### Danger Action Button
Reserved strictly for irreversible or breach-related actions (terminate session, delete exam, purge retention records).
- **Shape & Spacing:** `10px` radius, `40px` min-height, `8px 16px` padding.
- **Colors:** Solid variant uses Crimson Breach (`#b91c1c`) fill with Ledger White text; outline variant uses Ledger White fill, Crimson Breach text, and Crimson Border (`#fecaca`).
- **States:** Hover shifts solid fill to Crimson Deep (`#991b1b`) and outline fill to Crimson Tint (`#fef2f2`) with Crimson Breach border.

### Form Input
High-clarity text, email, and select controls designed for stress-free entry under exam conditions.
- **Shape & Spacing:** `10px` radius, `44px` min-height, `10px 14px` padding (`44px` right padding when paired with an inline visibility toggle).
- **Colors:** Ledger White (`#ffffff`) fill, Ink Obsidian (`#0f172a`) text, `1px solid` Rule Slate (`#cbd5e1`) border.
- **States:** Hover deepens border to `#94a3b8`; focus switches border to Cobalt Seal (`#1d4ed8`) with a `3px` cobalt halo (`rgba(29, 78, 216, 0.12)`); invalid (`aria-invalid="true"` or `:user-invalid`) switches border to Crimson Breach (`#b91c1c`).

### Integrity Status Badge / Chip
Compact, scannable state pills for session outcomes (`Completed`, `Ongoing`, `Flagged`, `Terminated`) and live telemetry tiers.
- **Shape & Spacing:** Full pill (`999px` radius), `3px 10px` padding, `1px solid` matching tinted border, optional `7px` status dot.
- **Colors:** Semantic triad pairing tinted background, deep foreground, and matching hairline border (Emerald for Clean/Completed, Cobalt Mist for Ongoing, Amber for Flagged/Soft Signal, Crimson for Terminated/Hard Breach).
- **States:** Smooth `200ms ease` color/border transition when live telemetry switches between clean, warning, and breach tiers.

### Surface Card
Calm, border-framed work unit for exam questions, summary KPIs, admin tables, and capability blocks.
- **Shape & Spacing:** `14px` radius, `24px` interior padding, `1px solid` Hairline Slate (`#e2e8f0`) border, Micro Lift shadow (`0 1px 2px rgba(15, 23, 42, 0.05)`).
- **Colors:** Ledger White (`#ffffff`) surface over Vellum Paper (`#f6f8fb`) canvas; Dark Precision landing cards use `#0d1322` over `#060911` with Graphite Border (`#1e293b`).

### Top Navigation Bar
Single-line sticky header anchoring brand identity, live API status, theme switching, and primary entry points.
- **Shape & Spacing:** `64px` height, sticky `top: 0`, `1px solid` bottom border, `10px 28px` fluid padding.
- **Colors:** Ledger White (`#ffffff`) in workspace views; translucent Architectural Canvas (`rgba(248, 250, 252, 0.86)`) with `backdrop-filter: saturate(160%) blur(10px)` on the landing page.
- **States:** Navigation links stay strictly single-line (`white-space: nowrap`) with a `1px` left-to-right hover underline (`200ms cubic-bezier(0.2, 0.7, 0.2, 1)`).

### Signature Component: Live Telemetry Stage
An always-dark optical instrument panel demonstrating SecureExam's real-time CV proctoring pipeline without requiring a visitor's webcam.
- **Anatomy:** Top status bar (`LIVE PROCTOR TELEMETRY`, session ID, live emerald dot, semantic tier chip) → full-width `640/376` dark video viewport with a subtle 20px telemetry grid, corner-bracket face reticle, animated scanline, and YOLO bounding box → 4-column horizontal tabular telemetry readout bar (`HEAD YAW`, `IRIS RATIO`, `DWELL TIMER`, `VIOLATION TIER`) → bottom scenario switcher (`Normal Reading`, `Head Scratch (2.5s)`, `Look Away (4s)`, `Phone on Screen`).
- **Colors:** Graphite Console (`#0b1120`) chassis, Graphite Panel (`#111827`) readouts, Graphite Border (`#1e293b`) framing, Telemetry Cyan (`#38bdf8`) / `#60a5fa` reticles, and high-luminance dark-tuned status chips (`#6ee7b7`, `#fcd34d`, `#fca5a5`).
- **Motion & Accessibility:** Scanline sweep (`4.2s`) and live pulse (`2s`) disable completely under `prefers-reduced-motion: reduce`.

## Do's and Don'ts

### Do:
- **Do** keep all live camera viewports, computer-vision reticles, and code blocks inside Graphite Console (`#0b1120`) with Graphite Border (`#1e293b`) regardless of light or dark page theme.
- **Do** use JetBrains Mono with `tabular-nums` for every risk score, dwell timer, head-yaw angle, timestamp, and cryptographic seal.
- **Do** pair every elevated surface with a `1px solid` structural border (`#e2e8f0` light, `#1e293b` dark) so layouts remain legible in print/PDF audit reports.
- **Do** enforce `white-space: nowrap` on navigation links and place the webcam preview above the assessment selector in pre-exam verification so candidates can confirm face alignment immediately.
- **Do** respect `prefers-reduced-motion: reduce` by disabling scanline sweeps, pulsing dots, and animated pipeline dashes.

### Don't:
- **Don't** introduce neon purple-pink gradients, blurry floating background blobs, or decorative glassmorphism over dense admin tables.
- **Don't** use Emerald Verified (`#15803d`), Amber Flag (`#b45309`), or Crimson Breach (`#b91c1c`) for decorative accents unrelated to integrity, health, or destructive state.
- **Don't** let wide admin tables clip action buttons (such as Inspect) off-screen; always wrap tables in horizontal scroll containers with adequate container width (`1400px`).
- **Don't** fabricate institutional logos, university counts, or unverified accuracy percentages anywhere in the UI.
- **Don't** wrap text navigation items onto two lines in the `64px` top header bar.
