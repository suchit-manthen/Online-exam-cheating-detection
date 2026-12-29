import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import LtiPlatformsModal from "../components/LtiPlatformsModal";
import LtiCallback from "../pages/LtiCallback";

const mockNavigate = vi.fn();
vi.mock("react-router-dom", async () => {
  const actual = await vi.importActual("react-router-dom");
  return { ...actual, useNavigate: () => mockNavigate };
});

function makeJwt(payload) {
  const encode = (obj) =>
    btoa(JSON.stringify(obj))
      .replace(/\+/g, "-")
      .replace(/\//g, "_")
      .replace(/=+$/g, "");
  return `${encode({ alg: "HS256", typ: "JWT" })}.${encode(payload)}.sig`;
}

function jsonResponse(body, status = 200) {
  return {
    ok: status >= 200 && status < 300,
    status,
    headers: { get: () => "application/json" },
    json: async () => body,
  };
}

describe("LtiCallback", () => {
  beforeEach(() => {
    localStorage.clear();
    mockNavigate.mockReset();
    vi.restoreAllMocks();
    window.history.replaceState(null, "", "/lti/callback");
  });

  it("parses hash parameters, saves session, clears URL hash, and routes student to /face-verify", async () => {
    const token = makeJwt({
      sub: "42",
      email: "learner@university.edu",
      role: "student",
      exp: Math.floor(Date.now() / 1000) + 3600,
    });
    window.location.hash = `#token=${encodeURIComponent(token)}&attempt_id=105&exam_id=ai_exam_1&role=student&email=${encodeURIComponent("learner@university.edu")}`;

    const replaceSpy = vi.spyOn(window.history, "replaceState");

    render(
      <MemoryRouter initialEntries={["/lti/callback"]}>
        <Routes>
          <Route path="/lti/callback" element={<LtiCallback />} />
        </Routes>
      </MemoryRouter>
    );

    await waitFor(() => {
      expect(mockNavigate).toHaveBeenCalledWith("/face-verify", { replace: true });
    });

    expect(localStorage.getItem("proctor_jwt_token")).toBe(token);
    expect(JSON.parse(localStorage.getItem("proctor_user"))).toEqual({
      id: "42",
      email: "learner@university.edu",
      role: "student",
    });
    expect(replaceSpy).toHaveBeenCalled();
    expect(window.location.hash).toBe("");
  });

  it("routes instructor/admin role to /admin", async () => {
    const token = makeJwt({
      sub: "7",
      email: "prof@university.edu",
      role: "admin",
      exp: Math.floor(Date.now() / 1000) + 3600,
    });
    window.location.hash = `#token=${encodeURIComponent(token)}&exam_id=ai_exam_1&role=admin&email=${encodeURIComponent("prof@university.edu")}`;

    render(
      <MemoryRouter initialEntries={["/lti/callback"]}>
        <Routes>
          <Route path="/lti/callback" element={<LtiCallback />} />
        </Routes>
      </MemoryRouter>
    );

    await waitFor(() => {
      expect(mockNavigate).toHaveBeenCalledWith("/admin", { replace: true });
    });
    expect(JSON.parse(localStorage.getItem("proctor_user"))).toEqual({
      id: "7",
      email: "prof@university.edu",
      role: "admin",
    });
  });

  it("shows error alert when token is missing and does not authenticate or redirect", async () => {
    window.location.hash = "";

    render(
      <MemoryRouter initialEntries={["/lti/callback"]}>
        <Routes>
          <Route path="/lti/callback" element={<LtiCallback />} />
        </Routes>
      </MemoryRouter>
    );

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent(/missing lti authentication token/i);
    expect(localStorage.getItem("proctor_jwt_token")).toBeNull();
    expect(mockNavigate).not.toHaveBeenCalled();
  });
});

describe("LtiPlatformsModal", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    localStorage.setItem("proctor_jwt_token", "admin.jwt.token");
    HTMLDialogElement.prototype.showModal = function showModal() {
      this.open = true;
    };
    HTMLDialogElement.prototype.close = function close() {
      this.open = false;
    };
  });

  it("displays copyable Tool URLs, registers a platform, and retries grade sync", async () => {
    let platforms = [];
    let launches = [
      {
        id: 11,
        platform_name: "Canvas Prod",
        attempt_id: 202,
        exam_id: "ai_exam_1",
        lms_user_sub: "user-sub-1",
        lms_user_email: "student@uni.edu",
        ags_lineitem_url: "https://canvas.example/lineitems/1",
        grade_sync_status: "failed",
        grade_sync_error: "HTTP 502: Bad Gateway",
        earned_points: 9,
        max_points: 10,
        created_at: "2026-12-29T07:00:00Z",
      },
    ];

    vi.spyOn(globalThis, "fetch").mockImplementation(async (url, opts) => {
      const target = String(url);
      const method = (opts?.method || "GET").toUpperCase();
      if (target.endsWith("/admin/lti/platforms") && method === "GET") {
        return jsonResponse({
          platforms,
          tool_urls: {
            login_url: "http://127.0.0.1:5000/lti/login",
            launch_url: "http://127.0.0.1:5000/lti/launch",
            jwks_url: "http://127.0.0.1:5000/lti/jwks",
          },
        });
      }
      if (target.endsWith("/admin/lti/launches") && method === "GET") {
        return jsonResponse({ launches });
      }
      if (target.endsWith("/admin/lti/platforms") && method === "POST") {
        const body = JSON.parse(opts.body);
        platforms = [{ id: 1, ...body, created_at: "2026-12-29T07:10:00Z" }];
        return jsonResponse({ platform: platforms[0] }, 201);
      }
      if (target.endsWith("/admin/lti/launches/11/sync-grade") && method === "POST") {
        launches = [{ ...launches[0], grade_sync_status: "synced", grade_sync_error: null }];
        return jsonResponse({ sync_result: { status: "synced" }, launch: launches[0] });
      }
      return jsonResponse({});
    });

    render(<LtiPlatformsModal open exams={[]} onClose={vi.fn()} onUnauthorized={vi.fn()} />);

    expect(await screen.findByText("http://127.0.0.1:5000/lti/login")).toBeInTheDocument();
    expect(screen.getByText("http://127.0.0.1:5000/lti/launch")).toBeInTheDocument();
    expect(screen.getByText("http://127.0.0.1:5000/lti/jwks")).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText(/platform name/i), { target: { value: "Canvas Prod" } });
    fireEvent.change(screen.getByLabelText(/issuer/i), { target: { value: "https://canvas.instructure.com" } });
    fireEvent.change(screen.getByLabelText(/client id/i), { target: { value: "client-1" } });
    fireEvent.change(screen.getByLabelText(/deployment id/i), { target: { value: "dep-1" } });
    fireEvent.change(screen.getByLabelText(/oidc auth login url/i), {
      target: { value: "https://canvas.instructure.com/api/lti/authorize_redirect" },
    });
    fireEvent.change(screen.getByLabelText(/oauth2 token url/i), {
      target: { value: "https://canvas.instructure.com/login/oauth2/token" },
    });
    fireEvent.change(screen.getByLabelText(/platform jwks url/i), {
      target: { value: "https://canvas.instructure.com/api/lti/security/jwks" },
    });
    fireEvent.click(screen.getByRole("button", { name: /register platform/i }));

    expect(await screen.findByText(/Registered LTI 1\.3 platform/i)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /retry sync/i }));
    await waitFor(() => {
      expect(screen.getByText("synced")).toBeInTheDocument();
    });
  });
});
