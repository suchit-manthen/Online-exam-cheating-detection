import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import Exam from "../pages/Exam";

let mockWebcamProps = {};
vi.mock("../components/Webcam", () => ({
  default: (props) => {
    mockWebcamProps = props;
    return <div data-testid="mock-webcam" />;
  },
}));

function mockQuestionsFetch(overrides = {}) {
  return vi.spyOn(globalThis, "fetch").mockImplementation(async (url, opts) => {
    const target = String(url);
    if (overrides.handler) {
      const custom = await overrides.handler(target, opts);
      if (custom) return custom;
    }
    if (target.includes("/questions")) {
      return {
        ok: true,
        status: 200,
        headers: { get: () => "application/json" },
        json: async () => ({
          exam_id: "ai_exam_1",
          title: "Mock Assessment",
          description: "Test description",
          duration_seconds: 600,
          question_count: 1,
          questions: [{ id: 1, question: "What is 2 + 2?", options: ["3", "4"] }],
        }),
      };
    }
    if (target.includes("/attempts/active")) {
      return {
        ok: true,
        status: 200,
        headers: { get: () => "application/json" },
        json: async () => ({ active_attempt: null }),
      };
    }
    if (target.includes("/end-exam") && opts?.method === "POST") {
      return {
        ok: true,
        status: 200,
        headers: { get: () => "application/json" },
        json: async () => ({
          status: "COMPLETED",
          reason: "Clean session",
          exam_result: { correct: 1, total: 1, percentage: 100 },
        }),
      };
    }
    return {
      ok: true,
      status: 200,
      headers: { get: () => "application/json" },
      json: async () => ({}),
    };
  });
}

describe("Exam", () => {
  beforeEach(() => {
    localStorage.clear();
    sessionStorage.clear();
    vi.restoreAllMocks();
    // jsdom does not implement native <dialog> showModal/close
    HTMLDialogElement.prototype.showModal = function showModal() {
      this.open = true;
    };
    HTMLDialogElement.prototype.close = function close() {
      this.open = false;
    };
    Object.defineProperty(document.documentElement, "requestFullscreen", {
      configurable: true,
      value: vi.fn().mockResolvedValue(undefined),
    });
    Object.defineProperty(document, "fullscreenEnabled", {
      configurable: true,
      value: true,
    });
    Object.defineProperty(document, "fullscreenElement", {
      configurable: true,
      value: null,
    });
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it("renders server questions, flags item, opens submit dialog, and displays graded result", async () => {
    mockQuestionsFetch();

    render(
      <MemoryRouter initialEntries={[{ pathname: "/exam", state: { attemptId: 42, examId: "ai_exam_1" } }]}>
        <Routes>
          <Route path="/exam" element={<Exam />} />
        </Routes>
      </MemoryRouter>
    );

    expect(await screen.findByText("What is 2 + 2?")).toBeInTheDocument();

    const flagBtn = screen.getByRole("button", { name: /flag for review/i });
    fireEvent.click(flagBtn);
    expect(flagBtn).toHaveAttribute("aria-pressed", "true");

    fireEvent.click(screen.getByText("4"));
    const mainSection = screen.getByLabelText("Question 1 of 1");
    fireEvent.click(within(mainSection).getByRole("button", { name: /^submit exam$/i }));
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByText(/submit your exam\?/i)).toBeInTheDocument();

    fireEvent.click(within(dialog).getByRole("button", { name: /^submit exam$/i }));

    await waitFor(() => {
      expect(screen.getByText(/exam submitted/i)).toBeInTheDocument();
      expect(screen.getByText(/1 \/ 1 \(100%\)/i)).toBeInTheDocument();
    });
  });

  it("enforces fullscreen on mount (F5 reload) by opening the required modal", async () => {
    mockQuestionsFetch();

    render(
      <MemoryRouter initialEntries={[{ pathname: "/exam", state: { attemptId: 42, examId: "ai_exam_1" } }]}>
        <Routes>
          <Route path="/exam" element={<Exam />} />
        </Routes>
      </MemoryRouter>
    );

    expect(await screen.findByText("What is 2 + 2?")).toBeInTheDocument();

    const fsDialog = await waitFor(() => {
      const dlg = screen.getByRole("dialog", { name: /fullscreen mode required/i });
      expect(dlg).toHaveAttribute("open");
      return dlg;
    });
    expect(within(fsDialog).getByText(/return to fullscreen within/i)).toBeInTheDocument();
  });

  it("suppresses fullscreen countdown modal when questions fail to load", async () => {
    mockQuestionsFetch({
      handler: async (target) => {
        if (target.includes("/questions")) {
          return {
            ok: false,
            status: 403,
            headers: { get: () => "application/json" },
            json: async () => ({
              error: { code: "FACE_VERIFICATION_REQUIRED", message: "Verify your identity first." },
            }),
          };
        }
        return null;
      },
    });

    render(
      <MemoryRouter initialEntries={[{ pathname: "/exam", state: { attemptId: 42, examId: "ai_exam_1" } }]}>
        <Routes>
          <Route path="/exam" element={<Exam />} />
        </Routes>
      </MemoryRouter>
    );

    expect(await screen.findByText(/unable to load assessment/i)).toBeInTheDocument();
    await act(async () => {
      await new Promise((r) => setTimeout(r, 50));
    });
    expect(screen.queryByText(/fullscreen mode required/i)).not.toBeInTheDocument();
  });

  it("logs Cmd+Option+I (e.code='KeyI') throttled on repeat, logs contextmenu, and blocks dragstart", async () => {
    const loggedEvents = [];
    mockQuestionsFetch({
      handler: async (target, opts) => {
        if (target.includes("/log-event") && opts?.body) {
          const parsed = JSON.parse(opts.body);
          loggedEvents.push(parsed.event);
          return {
            ok: true,
            status: 200,
            headers: { get: () => "application/json" },
            json: async () => ({ status: null, warning: parsed.event, cheating_score: 2 }),
          };
        }
        return null;
      },
    });

    // Keep fullscreen active so fullscreen dialog does not interfere
    Object.defineProperty(document, "fullscreenElement", {
      configurable: true,
      value: document.documentElement,
    });

    render(
      <MemoryRouter initialEntries={[{ pathname: "/exam", state: { attemptId: 42, examId: "ai_exam_1" } }]}>
        <Routes>
          <Route path="/exam" element={<Exam />} />
        </Routes>
      </MemoryRouter>
    );

    expect(await screen.findByText("What is 2 + 2?")).toBeInTheDocument();

    // Cmd+Option+I using e.code="KeyI" (macOS emits non-ASCII e.key like "ˆ")
    const firstKey = new KeyboardEvent("keydown", {
      key: "ˆ",
      code: "KeyI",
      metaKey: true,
      altKey: true,
      repeat: false,
      bubbles: true,
      cancelable: true,
    });
    const repeatKey = new KeyboardEvent("keydown", {
      key: "ˆ",
      code: "KeyI",
      metaKey: true,
      altKey: true,
      repeat: true,
      bubbles: true,
      cancelable: true,
    });
    window.dispatchEvent(firstKey);
    window.dispatchEvent(repeatKey);
    expect(firstKey.defaultPrevented).toBe(true);
    expect(repeatKey.defaultPrevented).toBe(true);

    // Right-click context menu blocked & logged
    const ctxEvt = new MouseEvent("contextmenu", { bubbles: true, cancelable: true });
    document.dispatchEvent(ctxEvt);
    expect(ctxEvt.defaultPrevented).toBe(true);

    // Drag start prevented
    const dragEvt = new Event("dragstart", { bubbles: true, cancelable: true });
    document.dispatchEvent(dragEvt);
    expect(dragEvt.defaultPrevented).toBe(true);

    await waitFor(() => {
      expect(loggedEvents).toContain("DEVTOOLS_OPEN");
      expect(loggedEvents).toContain("RIGHT_CLICK_ATTEMPT");
    });
    expect(loggedEvents.filter((e) => e === "DEVTOOLS_OPEN")).toHaveLength(1);
    expect(loggedEvents.filter((e) => e === "RIGHT_CLICK_ATTEMPT")).toHaveLength(1);
  });

  it("logs CAMERA_DISCONNECTED on webcam error and halts cleanly when server returns FLAGGED", async () => {
    const loggedEvents = [];
    mockWebcamProps = {};
    mockQuestionsFetch({
      handler: async (target, opts) => {
        if (target.includes("/log-event") && opts?.body) {
          const parsed = JSON.parse(opts.body);
          loggedEvents.push(parsed.event);
          return {
            ok: true,
            status: 200,
            headers: { get: () => "application/json" },
            json: async () => ({ status: null, warning: null, cheating_score: 3 }),
          };
        }
        if (target.includes("/analyze-frame")) {
          return {
            ok: true,
            status: 200,
            headers: { get: () => "application/json" },
            json: async () => ({
              status: "FLAGGED",
              cheating_score: 3,
              termination_reason: "Session flagged by proctor",
            }),
          };
        }
        return null;
      },
    });

    Object.defineProperty(document, "fullscreenElement", {
      configurable: true,
      value: document.documentElement,
    });
    sessionStorage.setItem("secureexam_active_session", JSON.stringify({ attemptId: 42, examId: "ai_exam_1" }));

    render(
      <MemoryRouter initialEntries={[{ pathname: "/exam", state: { attemptId: 42, examId: "ai_exam_1" } }]}>
        <Routes>
          <Route path="/exam" element={<Exam />} />
        </Routes>
      </MemoryRouter>
    );

    expect(await screen.findByText("What is 2 + 2?")).toBeInTheDocument();

    // Trigger camera disconnect -> logs CAMERA_DISCONNECTED once and shows critical warning
    await act(async () => {
      mockWebcamProps.onCameraError?.("Camera disconnected mid-exam.");
      mockWebcamProps.onCameraError?.("Camera disconnected mid-exam.");
    });

    await waitFor(() => {
      expect(loggedEvents).toEqual(["CAMERA_DISCONNECTED"]);
      expect(screen.getByText(/webcam disconnected or access revoked/i)).toBeInTheDocument();
    });

    // Server returns FLAGGED on /analyze-frame -> closes exam cleanly and clears sessionStorage
    await act(async () => {
      await mockWebcamProps.onCapture?.("data:image/jpeg;base64,AAAA");
    });

    await waitFor(() => {
      expect(screen.getByText(/session flagged & closed/i)).toBeInTheDocument();
      expect(screen.getByText(/session flagged by proctor/i)).toBeInTheDocument();
      expect(screen.getByText(/^flagged$/i)).toBeInTheDocument();
    });
    expect(sessionStorage.getItem("secureexam_active_session")).toBeNull();
  });

  it("halts exam cleanly when logEvent returns COMPLETED status from server", async () => {
    mockWebcamProps = {};
    mockQuestionsFetch({
      handler: async (target) => {
        if (target.includes("/log-event")) {
          return {
            ok: true,
            status: 200,
            headers: { get: () => "application/json" },
            json: async () => ({ status: "COMPLETED", cheating_score: 0 }),
          };
        }
        return null;
      },
    });

    Object.defineProperty(document, "fullscreenElement", {
      configurable: true,
      value: document.documentElement,
    });
    sessionStorage.setItem("secureexam_active_session", JSON.stringify({ attemptId: 42, examId: "ai_exam_1" }));

    render(
      <MemoryRouter initialEntries={[{ pathname: "/exam", state: { attemptId: 42, examId: "ai_exam_1" } }]}>
        <Routes>
          <Route path="/exam" element={<Exam />} />
        </Routes>
      </MemoryRouter>
    );

    expect(await screen.findByText("What is 2 + 2?")).toBeInTheDocument();

    await act(async () => {
      mockWebcamProps.onCameraError?.("Camera disconnected.");
    });

    await waitFor(() => {
      expect(screen.getByText(/exam submitted/i)).toBeInTheDocument();
      expect(screen.getByText(/already been closed/i)).toBeInTheDocument();
    });
    expect(sessionStorage.getItem("secureexam_active_session")).toBeNull();
  });

  it("renders mcq_multi, short_answer, and exercise_upload inputs and submits pending_review result", async () => {
    let submittedAnswers = null;
    mockQuestionsFetch({
      handler: async (target, opts) => {
        if (target.includes("/questions")) {
          return {
            ok: true,
            status: 200,
            headers: { get: () => "application/json" },
            json: async () => ({
              exam_id: "mixed_exam",
              title: "Mixed Assessment",
              duration_seconds: 900,
              question_count: 3,
              questions: [
                {
                  id: 1,
                  question: "Select all primary colors",
                  question_type: "mcq_multi",
                  points: 2,
                  options: ["Red", "Green", "Blue"],
                  metadata: {},
                },
                {
                  id: 2,
                  question: "Explain statelessness",
                  question_type: "short_answer",
                  points: 5,
                  options: [],
                  metadata: { max_length: 500 },
                },
                {
                  id: 3,
                  question: "Submit your architecture notes",
                  question_type: "exercise_upload",
                  points: 5,
                  options: [],
                  metadata: { instructions: "Attach TXT or write notes", allowed_extensions: [".txt"], max_file_mb: 1 },
                },
              ],
            }),
          };
        }
        if (target.includes("/end-exam") && opts?.method === "POST") {
          submittedAnswers = JSON.parse(opts.body).answers;
          return {
            ok: true,
            status: 200,
            headers: { get: () => "application/json" },
            json: async () => ({
              status: "COMPLETED",
              reason: "Clean session",
              exam_result: {
                correct: 1,
                total: 3,
                percentage: 16.7,
                earned_points: 2,
                max_points: 12,
                grading_status: "pending_review",
              },
            }),
          };
        }
        return null;
      },
    });

    Object.defineProperty(document, "fullscreenElement", {
      configurable: true,
      value: document.documentElement,
    });

    render(
      <MemoryRouter initialEntries={[{ pathname: "/exam", state: { attemptId: 77, examId: "mixed_exam" } }]}>
        <Routes>
          <Route path="/exam" element={<Exam />} />
        </Routes>
      </MemoryRouter>
    );

    // Q1: mcq_multi checkboxes
    expect(await screen.findByText("Select all primary colors")).toBeInTheDocument();
    const redBox = screen.getByRole("checkbox", { name: /red/i });
    const blueBox = screen.getByRole("checkbox", { name: /blue/i });
    fireEvent.click(redBox);
    fireEvent.click(blueBox);
    expect(redBox).toBeChecked();
    expect(blueBox).toBeChecked();

    // Q2: short_answer textarea + word/char count
    fireEvent.click(screen.getByRole("button", { name: /next question/i }));
    expect(await screen.findByText("Explain statelessness")).toBeInTheDocument();
    const shortInput = screen.getByLabelText("Explain statelessness");
    fireEvent.change(shortInput, { target: { value: "Requests carry full context" } });
    expect(screen.getByText(/4 words/i)).toBeInTheDocument();
    expect(screen.getByText(/27 \/ 500 chars/i)).toBeInTheDocument();

    // Q3: exercise_upload notes + disallowed extension warning
    fireEvent.click(screen.getByRole("button", { name: /next question/i }));
    expect(await screen.findByText("Submit your architecture notes")).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText(/solution notes/i), {
      target: { value: "Diagram attached separately" },
    });

    const fileInput = screen.getByLabelText(/attach exercise file/i);
    const badFile = new File(["binary"], "bad.exe", { type: "application/octet-stream" });
    fireEvent.change(fileInput, { target: { files: [badFile] } });
    expect(await screen.findByRole("alert")).toHaveTextContent(/allowed file extensions/i);

    const mainSection = screen.getByLabelText("Question 3 of 3");
    fireEvent.click(within(mainSection).getByRole("button", { name: /^submit exam$/i }));
    const dialog = await screen.findByRole("dialog");
    fireEvent.click(within(dialog).getByRole("button", { name: /^submit exam$/i }));

    await waitFor(() => {
      expect(screen.getByText(/exam submitted/i)).toBeInTheDocument();
      expect(screen.getByText(/2 \/ 12 pts \(Pending Review\)/i)).toBeInTheDocument();
    });
    expect(submittedAnswers).toEqual({
      0: [0, 2],
      1: "Requests carry full context",
      2: { notes: "Diagram attached separately" },
    });
  });
});
