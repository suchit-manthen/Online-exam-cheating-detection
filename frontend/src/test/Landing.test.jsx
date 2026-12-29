import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import Landing, { THEME_STORAGE_KEY } from "../pages/Landing";

const mockNavigate = vi.fn();
vi.mock("react-router-dom", async () => {
  const actual = await vi.importActual("react-router-dom");
  return { ...actual, useNavigate: () => mockNavigate };
});

const jsonResponse = (body, status = 200) => ({
  ok: status >= 200 && status < 300,
  status,
  headers: { get: () => "application/json" },
  json: async () => body,
});

/**
 * Routes fetch calls by path. Unlisted paths (e.g. /health) resolve healthy.
 */
const mockFetch = (routes = {}) =>
  vi.spyOn(globalThis, "fetch").mockImplementation(async (url, init = {}) => {
    const path = new URL(url).pathname;
    const handler = routes[path];
    if (handler) return handler(init);
    if (path === "/health") {
      return jsonResponse({
        status: "ok",
        capabilities: { phone_detection: "disabled", liveness_check: "enabled" },
      });
    }
    return jsonResponse({ error: "not found" }, 404);
  });

const renderLanding = () =>
  render(
    <MemoryRouter>
      <Landing />
    </MemoryRouter>
  );

describe("Landing", () => {
  beforeEach(() => {
    localStorage.clear();
    mockNavigate.mockReset();
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("defaults to the light theme, toggles to dark, persists the choice, and reports honest free-tier health", async () => {
    mockFetch();
    renderLanding();

    const root = screen.getByTestId("landing-root");
    expect(root).toHaveAttribute("data-theme", "light");

    const toggleBtn = screen.getByRole("button", { name: /switch to dark theme/i });
    expect(toggleBtn).toHaveAttribute("aria-pressed", "false");

    fireEvent.click(toggleBtn);
    expect(root).toHaveAttribute("data-theme", "dark");
    expect(localStorage.getItem(THEME_STORAGE_KEY)).toBe("dark");

    const lightToggle = screen.getByRole("button", { name: /switch to light theme/i });
    expect(lightToggle).toHaveAttribute("aria-pressed", "true");
    fireEvent.click(lightToggle);
    expect(root).toHaveAttribute("data-theme", "light");
    expect(localStorage.getItem(THEME_STORAGE_KEY)).toBe("light");

    await waitFor(() =>
      expect(screen.getByTestId("health-pill")).toHaveTextContent("API Online · MediaPipe + Liveness")
    );
  });

  it("reports YOLO11 only when backend /health reports phone_detection active", async () => {
    mockFetch({
      "/health": async () =>
        jsonResponse({
          status: "ok",
          capabilities: { phone_detection: "yolo11n", liveness_check: "enabled" },
        }),
    });
    renderLanding();

    await waitFor(() =>
      expect(screen.getByTestId("health-pill")).toHaveTextContent("API Online · MediaPipe + YOLO11")
    );
  });

  it("restores a persisted dark theme and shows an honest retryable offline pill when the API is unreachable", async () => {
    localStorage.setItem(THEME_STORAGE_KEY, "dark");
    vi.spyOn(globalThis, "fetch").mockRejectedValue(new TypeError("Failed to fetch"));
    renderLanding();

    expect(screen.getByTestId("landing-root")).toHaveAttribute("data-theme", "dark");
    await waitFor(() =>
      expect(screen.getByTestId("health-pill")).toHaveTextContent("API Waking / Offline · Retry")
    );
  });

  it("switches telemetry scenarios with overlays, violation tiers, and play/pause control", () => {
    mockFetch();
    renderLanding();

    const stage = screen.getByTestId("telemetry-stage");
    const pills = within(stage);
    expect(pills.getByRole("button", { name: "Normal Reading" })).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByTestId("violation-tier")).toHaveTextContent("NONE");
    expect(screen.queryByTestId("phone-overlay")).not.toBeInTheDocument();

    fireEvent.click(pills.getByRole("button", { name: "Phone on Screen" }));
    expect(pills.getByRole("button", { name: "Phone on Screen" })).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByTestId("phone-overlay")).toHaveTextContent("[PHONE 0.91]");
    expect(screen.getByTestId("violation-tier")).toHaveTextContent("HARD VIOLATION");
    expect(screen.getByTestId("stage-badge")).toHaveTextContent("HARD BREACH");

    fireEvent.click(pills.getByRole("button", { name: /Head Scratch/ }));
    expect(screen.queryByTestId("phone-overlay")).not.toBeInTheDocument();
    expect(screen.getByTestId("hand-overlay")).toHaveTextContent("OCCLUDED 2.5s");
    expect(screen.getByTestId("violation-tier")).toHaveTextContent("IGNORED (BRIEF)");

    fireEvent.click(pills.getByRole("button", { name: /Look Away/ }));
    expect(screen.getByTestId("violation-tier")).toHaveTextContent("SOFT (REVIEW ONLY)");

    const pauseBtn = pills.getByRole("button", { name: /pause demo video/i });
    fireEvent.click(pauseBtn);
    expect(pills.getByRole("button", { name: /play demo video/i })).toHaveAttribute("aria-pressed", "true");
  });

  it("supports arrow-key tab switching and reports honest clipboard copy success and failure", async () => {
    mockFetch();
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
    renderLanding();

    const sdkTab = screen.getByRole("tab", { name: "JS SDK" });
    const webhooksTab = screen.getByRole("tab", { name: "Webhooks" });
    expect(sdkTab).toHaveAttribute("aria-selected", "true");
    expect(sdkTab).toHaveAttribute("tabindex", "0");
    expect(webhooksTab).toHaveAttribute("tabindex", "-1");

    fireEvent.keyDown(screen.getByRole("tablist"), { key: "ArrowRight" });
    expect(webhooksTab).toHaveAttribute("aria-selected", "true");
    expect(screen.getByTestId("code-panel")).toHaveTextContent("X-SecureExam-Signature");

    fireEvent.click(screen.getByRole("tab", { name: "LTI 1.3" }));
    expect(screen.getByTestId("code-panel")).toHaveTextContent("/lti/jwks");

    fireEvent.click(screen.getByRole("button", { name: "Copy" }));
    await waitFor(() => expect(screen.getByRole("button", { name: /Copied/ })).toBeInTheDocument());
    expect(writeText).toHaveBeenCalledWith(expect.stringContaining("/lti/launch"));

    // Simulate clipboard failure: button must NOT claim "Copied"
    writeText.mockRejectedValueOnce(new Error("Clipboard denied"));
    fireEvent.click(screen.getByRole("button", { name: /Copied/ }));
    await waitFor(() =>
      expect(screen.getByRole("button", { name: /Copy failed/i })).toBeInTheDocument()
    );
  });

  it("opens the mobile menu with section links and Sign In", () => {
    mockFetch();
    renderLanding();

    const menuBtn = screen.getByRole("button", { name: /^menu$/i });
    expect(menuBtn).toHaveAttribute("aria-expanded", "false");

    fireEvent.click(menuBtn);
    expect(screen.getByRole("button", { name: /^close$/i })).toHaveAttribute("aria-expanded", "true");
    const mobileNav = screen.getByRole("navigation", { name: /mobile navigation/i });
    expect(within(mobileNav).getByRole("link", { name: "Sign In" })).toHaveAttribute("href", "/login");
    expect(within(mobileNav).getByRole("link", { name: "Capabilities" })).toBeInTheDocument();
  });

  it("launches the 1-click student demo and stores the session", async () => {
    const fetchSpy = mockFetch({
      "/auth/demo-login": async () =>
        jsonResponse({ token: "demo.student.jwt", user: { id: 7, email: "demo.student@secureexam.app", role: "student" } }),
    });
    renderLanding();

    fireEvent.click(screen.getByRole("button", { name: "Try Student Exam (1-Click Demo)" }));

    await waitFor(() => expect(mockNavigate).toHaveBeenCalledWith("/face-verify"));
    const call = fetchSpy.mock.calls.find(([url]) => String(url).endsWith("/auth/demo-login"));
    expect(call[1].method).toBe("POST");
    expect(JSON.parse(call[1].body)).toEqual({ role: "student" });
    expect(localStorage.getItem("proctor_jwt_token")).toBe("demo.student.jwt");
    expect(JSON.parse(localStorage.getItem("proctor_user")).role).toBe("student");
  });

  it("launches the 1-click admin demo using access_token", async () => {
    const fetchSpy = mockFetch({
      "/auth/demo-login": async () =>
        jsonResponse({ access_token: "demo.admin.jwt", user: { id: 1, email: "demo.admin@secureexam.app", role: "admin" } }),
    });
    renderLanding();

    fireEvent.click(screen.getByRole("button", { name: "Explore Admin Console" }));

    await waitFor(() => expect(mockNavigate).toHaveBeenCalledWith("/admin"));
    const call = fetchSpy.mock.calls.find(([url]) => String(url).endsWith("/auth/demo-login"));
    expect(JSON.parse(call[1].body)).toEqual({ role: "admin" });
    expect(localStorage.getItem("proctor_jwt_token")).toBe("demo.admin.jwt");
  });

  it("opens the sample signed audit report", async () => {
    mockFetch({
      "/public/demo-report-token": async () => jsonResponse({ token: "signed-report-token" }),
    });
    renderLanding();

    fireEvent.click(screen.getByRole("button", { name: /Inspect Sample Signed Audit Report/ }));
    await waitFor(() => expect(mockNavigate).toHaveBeenCalledWith("/report/signed-report-token"));
  });

  it("shows an in-viewport recovery error with Retry when the demo backend is unreachable", async () => {
    vi.spyOn(globalThis, "fetch").mockRejectedValue(new TypeError("Failed to fetch"));
    renderLanding();

    fireEvent.click(screen.getByRole("button", { name: "Try Student Exam (1-Click Demo)" }));

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent(/could not reach the demo server/i);
    expect(within(alert).getByRole("button", { name: "Retry" })).toBeInTheDocument();
    expect(mockNavigate).not.toHaveBeenCalled();
    expect(localStorage.getItem("proctor_jwt_token")).toBeNull();
  });
});
