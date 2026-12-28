import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import Login from "../pages/Login";

const mockNavigate = vi.fn();
vi.mock("react-router-dom", async () => {
  const actual = await vi.importActual("react-router-dom");
  return { ...actual, useNavigate: () => mockNavigate };
});

describe("Login", () => {
  beforeEach(() => {
    localStorage.clear();
    mockNavigate.mockReset();
    vi.restoreAllMocks();
    vi.unstubAllEnvs();
  });

  afterEach(() => {
    vi.unstubAllEnvs();
  });

  it("switches roles and validates empty form submission", () => {
    render(
      <MemoryRouter>
        <Login />
      </MemoryRouter>
    );

    const adminBtn = screen.getByRole("button", { name: /admin/i });
    fireEvent.click(adminBtn);
    expect(adminBtn).toHaveAttribute("aria-pressed", "true");

    fireEvent.click(screen.getByRole("button", { name: /sign in/i }));
    expect(screen.getByRole("alert")).toHaveTextContent(/email/i);
  });

  it("stores JWT and redirects on successful login", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue({
      ok: true,
      status: 200,
      headers: { get: () => "application/json" },
      json: async () => ({
        token: "fake.jwt.token",
        user: { id: 1, email: "student@example.com", role: "student" },
      }),
    });

    render(
      <MemoryRouter>
        <Login />
      </MemoryRouter>
    );

    fireEvent.change(screen.getByLabelText(/email/i), { target: { value: "student@example.com" } });
    fireEvent.change(screen.getByLabelText(/^password$/i), { target: { value: "exam123" } });
    fireEvent.click(screen.getByRole("button", { name: /sign in/i }));

    await waitFor(() => {
      expect(mockNavigate).toHaveBeenCalledWith("/face-verify", { replace: true });
    });
    expect(localStorage.getItem("proctor_jwt_token")).toBe("fake.jwt.token");
  });

  it("shows demo credentials box in dev mode and hides it when disabled outside dev", () => {
    const { unmount } = render(
      <MemoryRouter>
        <Login />
      </MemoryRouter>
    );
    expect(screen.getByRole("button", { name: /use demo/i })).toBeInTheDocument();
    unmount();

    vi.stubEnv("DEV", false);
    vi.stubEnv("VITE_SHOW_DEMO_CREDENTIALS", "false");
    render(
      <MemoryRouter>
        <Login />
      </MemoryRouter>
    );
    expect(screen.queryByRole("button", { name: /use demo/i })).not.toBeInTheDocument();
  });

  it("rejects passwords shorter than 8 characters during student registration", () => {
    const fetchSpy = vi.spyOn(globalThis, "fetch");

    render(
      <MemoryRouter>
        <Login />
      </MemoryRouter>
    );

    fireEvent.click(screen.getByRole("button", { name: /create an account/i }));
    fireEvent.change(screen.getByLabelText(/email/i), { target: { value: "newstudent@example.com" } });
    fireEvent.change(screen.getByLabelText(/^password$/i), { target: { value: "short12" } });
    fireEvent.click(screen.getByRole("button", { name: /create student account/i }));

    expect(screen.getByRole("alert")).toHaveTextContent(/at least 8 characters/i);
    expect(fetchSpy).not.toHaveBeenCalled();
  });
});
