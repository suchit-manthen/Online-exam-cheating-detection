import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import FaceVerify from "../pages/FaceVerify";

const mockNavigate = vi.fn();
vi.mock("react-router-dom", async () => {
  const actual = await vi.importActual("react-router-dom");
  return { ...actual, useNavigate: () => mockNavigate };
});

vi.mock("../utils/fullscreen", () => ({
  enterFullscreen: vi.fn().mockResolvedValue(true),
}));

vi.mock("react-webcam", async () => {
  const React = await import("react");
  let shotCounter = 0;
  const MockWebcam = React.forwardRef(({ onUserMedia }, ref) => {
    React.useImperativeHandle(ref, () => ({
      getScreenshot: () => {
        shotCounter += 1;
        return `data:image/jpeg;base64,fakeframe${shotCounter}`;
      },
    }));
    React.useEffect(() => {
      onUserMedia?.({ getVideoTracks: () => [] });
    }, [onUserMedia]);
    return <div data-testid="mock-react-webcam" />;
  });
  MockWebcam.displayName = "MockWebcam";
  return { default: MockWebcam };
});

function jsonResponse(body, status = 200) {
  return {
    ok: status >= 200 && status < 300,
    status,
    headers: { get: () => "application/json" },
    json: async () => body,
  };
}

const SAMPLE_EXAMS = [
  {
    exam_id: "ai_exam_1",
    title: "AI Fundamentals",
    description: "Core AI concepts",
    duration_seconds: 1800,
    question_count: 10,
    is_active: true,
  },
  {
    exam_id: "sys_exam_2",
    title: "Systems Design",
    description: "Distributed systems quiz",
    duration_seconds: 1200,
    question_count: 5,
    is_active: true,
  },
];

describe("FaceVerify", () => {
  beforeEach(() => {
    localStorage.clear();
    mockNavigate.mockReset();
    vi.restoreAllMocks();
    localStorage.setItem("proctor_jwt_token", "valid.jwt.token");
    localStorage.setItem("proctor_user", JSON.stringify({ id: 1, email: "student@example.com", role: "student" }));
  });

  it("loads exam selector from GET /exams and allows switching assessments", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(async (url) => {
      const target = String(url);
      if (target.includes("/attempts/active")) return jsonResponse({ active_attempt: null });
      if (target.includes("/exams")) return jsonResponse({ exams: SAMPLE_EXAMS });
      return jsonResponse({});
    });

    render(
      <MemoryRouter>
        <FaceVerify />
      </MemoryRouter>
    );

    const aiRadio = await screen.findByRole("radio", { name: /AI Fundamentals/i });
    const sysRadio = screen.getByRole("radio", { name: /Systems Design/i });
    expect(aiRadio).toBeChecked();
    expect(sysRadio).not.toBeChecked();

    fireEvent.click(sysRadio);
    expect(sysRadio).toBeChecked();
    expect(screen.getByText(/20 minutes/i)).toBeInTheDocument();
  });

  it("shows Resume Active Session for resumableAttempt without calling /capture-face", async () => {
    const fetchSpy = vi.spyOn(globalThis, "fetch").mockImplementation(async (url) => {
      const target = String(url);
      if (target.includes("/attempts/active")) {
        return jsonResponse({
          active_attempt: {
            attempt_id: 77,
            exam_id: "ai_exam_1",
            exam: SAMPLE_EXAMS[0],
            face_registered: true,
            expires_at: "2026-12-28T12:00:00.000Z",
            remaining_seconds: 900,
            draft_answers: { 0: 2 },
          },
        });
      }
      if (target.includes("/exams")) return jsonResponse({ exams: SAMPLE_EXAMS });
      return jsonResponse({});
    });

    render(
      <MemoryRouter>
        <FaceVerify />
      </MemoryRouter>
    );

    const resumeBtn = await screen.findByRole("button", { name: /resume active session/i });
    expect(screen.queryByRole("button", { name: /verify identity/i })).not.toBeInTheDocument();

    fireEvent.click(resumeBtn);

    await waitFor(() => {
      expect(mockNavigate).toHaveBeenCalledWith(
        "/exam",
        expect.objectContaining({
          replace: true,
          state: expect.objectContaining({ attemptId: 77, examId: "ai_exam_1", draftAnswers: { 0: 2 } }),
        })
      );
    });
    expect(fetchSpy.mock.calls.some(([u]) => String(u).includes("/capture-face"))).toBe(false);
  });

  it("preserves HTTP 409 error message after re-initializing session", async () => {
    let activeCalls = 0;
    vi.spyOn(globalThis, "fetch").mockImplementation(async (url) => {
      const target = String(url);
      if (target.includes("/attempts/active")) {
        activeCalls += 1;
        if (activeCalls === 1) return jsonResponse({ active_attempt: null });
        return jsonResponse({
          active_attempt: {
            attempt_id: 88,
            exam_id: "ai_exam_1",
            exam: SAMPLE_EXAMS[0],
            face_registered: true,
            expires_at: "2026-12-28T12:00:00.000Z",
            remaining_seconds: 1200,
            draft_answers: {},
          },
        });
      }
      if (target.includes("/exams")) return jsonResponse({ exams: SAMPLE_EXAMS });
      if (target.includes("/start-exam")) {
        return jsonResponse(
          {
            error: {
              code: "ACTIVE_ATTEMPT_EXISTS",
              message: "An active attempt already exists for this assessment.",
            },
          },
          409
        );
      }
      return jsonResponse({});
    });

    render(
      <MemoryRouter>
        <FaceVerify />
      </MemoryRouter>
    );

    const startBtn = await screen.findByRole("button", { name: /verify identity & start exam/i });
    await waitFor(() => expect(startBtn).toBeEnabled());
    fireEvent.click(startBtn);

    expect(await screen.findByRole("alert")).toHaveTextContent(
      /an active attempt already exists for this assessment/i
    );
    expect(await screen.findByRole("button", { name: /resume active session/i })).toBeInTheDocument();
  });

  it("succeeds and enters exam when server returns liveness.mode === 'disabled'", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(async (url) => {
      const target = String(url);
      if (target.includes("/attempts/active")) return jsonResponse({ active_attempt: null });
      if (target.includes("/exams")) return jsonResponse({ exams: SAMPLE_EXAMS });
      if (target.includes("/start-exam")) {
        return jsonResponse(
          {
            attempt_id: 91,
            exam: SAMPLE_EXAMS[0],
            expires_at: "2026-12-28T12:00:00.000Z",
          },
          201
        );
      }
      if (target.includes("/capture-face")) {
        return jsonResponse({
          status: "FACE_REGISTERED",
          identity_tracking: "enabled",
          liveness: { passed: false, mode: "disabled" },
        });
      }
      return jsonResponse({});
    });

    render(
      <MemoryRouter>
        <FaceVerify />
      </MemoryRouter>
    );

    const startBtn = await screen.findByRole("button", { name: /verify identity & start exam/i });
    await waitFor(() => expect(startBtn).toBeEnabled());
    fireEvent.click(startBtn);

    await waitFor(
      () => {
        expect(mockNavigate).toHaveBeenCalledWith(
          "/exam",
          expect.objectContaining({
            replace: true,
            state: expect.objectContaining({ attemptId: 91, examId: "ai_exam_1" }),
          })
        );
      },
      { timeout: 4000 }
    );
  });

  it("disables Start button for an exam returning EXAM_LOCKED and re-enables for another exam", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(async (url) => {
      const target = String(url);
      if (target.includes("/attempts/active")) return jsonResponse({ active_attempt: null });
      if (target.includes("/exams")) return jsonResponse({ exams: SAMPLE_EXAMS });
      if (target.includes("/start-exam")) {
        return jsonResponse(
          {
            error: {
              code: "EXAM_LOCKED",
              message: "Your previous attempt was terminated. Contact an administrator.",
            },
          },
          403
        );
      }
      return jsonResponse({});
    });

    render(
      <MemoryRouter>
        <FaceVerify />
      </MemoryRouter>
    );

    const startBtn = await screen.findByRole("button", { name: /verify identity & start exam/i });
    await waitFor(() => expect(startBtn).toBeEnabled());
    fireEvent.click(startBtn);

    expect(await screen.findByRole("alert")).toHaveTextContent(/previous attempt was terminated/i);
    expect(screen.getByText(/Unavailable/i)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /verify identity & start exam/i })).toBeDisabled();

    // Selecting the other unlocked exam re-enables Start
    fireEvent.click(screen.getByRole("radio", { name: /Systems Design/i }));
    expect(screen.getByRole("button", { name: /verify identity & start exam/i })).toBeEnabled();
  });
});
