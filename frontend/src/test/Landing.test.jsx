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
    if (path === "/health") return jsonResponse({ status: "ok" });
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

  it("defaults to the light theme, toggles to dark and persists the choice", async () => {
    mockFetch();
    renderLanding();

    const root = screen.getByTestId("landing-root");
    expect(root).toHaveAttribute("data-theme", "light");

    const lightBtn = screen.getByRole("button", { name: /^light$/i });
    const darkBtn = screen.getByRole("button", { name: /^dark$/i });
    expect(lightBtn).toHaveAttribute("aria-pressed", "true");

    fireEvent.click(darkBtn);
    expect(root).toHaveAttribute("data-theme", "dark");
    expect(darkBtn).toHaveAttribute("aria-pressed", "true");
    expect(localStorage.getItem(THEME_STORAGE_KEY)).toBe("dark");

    fireEvent.click(lightBtn);
    expect(root).toHaveAttribute("data-theme", "light");
    expect(localStorage.getItem(THEME_STORAGE_KEY)).toBe("light");

    await waitFor(() =>
      expect(screen.getByTestId("health-pill")).toHaveTextContent("API Online · MediaPipe + YOLO11")
    );
  });

  it("restores a persisted dark theme and shows the demo fallback when the API is offline", async () => {
    localStorage.setItem(THEME_STORAGE_KEY, "dark");
    vi.spyOn(globalThis, "fetch").mockRejectedValue(new TypeError("Failed to fetch"));
    renderLanding();

    expect(screen.getByTestId("landing-root")).toHaveAttribute("data-theme", "dark");
    await waitFor(() => expect(screen.getByTestId("health-pill")).toHaveTextContent("Demo Preview Ready"));
  });

  it("switches telemetry scenarios with overlays and violation tiers", () => {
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
  });

  it("switches B2B integration code tabs and copies the snippet", async () => {
    mockFetch();
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
    renderLanding();

    const panel = screen.getByTestId("code-panel");
    expect(screen.getByRole("tab", { name: "JS SDK" })).toHaveAttribute("aria-selected", "true");
    expect(panel).toHaveTextContent("SecureExamProctor.start");

    fireEvent.click(screen.getByRole("tab", { name: "Webhooks" }));
    expect(screen.getByRole("tab", { name: "Webhooks" })).toHaveAttribute("aria-selected", "true");
    expect(screen.getByTestId("code-panel")).toHaveTextContent("X-SecureExam-Signature");

    fireEvent.click(screen.getByRole("tab", { name: "LTI 1.3" }));
    expect(screen.getByTestId("code-panel")).toHaveTextContent("/lti/jwks");

    fireEvent.click(screen.getByRole("button", { name: "Copy" }));
    await waitFor(() => expect(screen.getByRole("button", { name: /Copied/ })).toBeInTheDocument());
    expect(writeText).toHaveBeenCalledWith(expect.stringContaining("/lti/launch"));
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

  it("shows a friendly inline error when the demo backend is offline", async () => {
    vi.spyOn(globalThis, "fetch").mockRejectedValue(new TypeError("Failed to fetch"));
    renderLanding();

    fireEvent.click(screen.getByRole("button", { name: "Try Student Exam (1-Click Demo)" }));

    expect(await screen.findByRole("alert")).toHaveTextContent(/demo backend is offline/i);
    expect(mockNavigate).not.toHaveBeenCalled();
    expect(localStorage.getItem("proctor_jwt_token")).toBeNull();
  });
});
