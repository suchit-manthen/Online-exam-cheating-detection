import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import AdminDashboard from "../pages/AdminDashboard";

const mockNavigate = vi.fn();
vi.mock("react-router-dom", async () => {
  const actual = await vi.importActual("react-router-dom");
  return { ...actual, useNavigate: () => mockNavigate };
});

function jsonResponse(body, status = 200, extraHeaders = {}) {
  const headerMap = {
    "content-type": "application/json",
    ...Object.fromEntries(Object.entries(extraHeaders).map(([k, v]) => [k.toLowerCase(), String(v)])),
  };
  return {
    ok: status >= 200 && status < 300,
    status,
    headers: {
      get: (name) => headerMap[String(name).toLowerCase()] ?? null,
    },
    json: async () => body,
  };
}

function makeAttemptRow(id) {
  return {
    id,
    user_id: `student${id}@example.com`,
    exam_id: "ai_exam_1",
    status: id % 2 === 0 ? "COMPLETED" : "FLAGGED",
    cheating_score: id % 2 === 0 ? 0 : 9,
    event_count: id % 2 === 0 ? 0 : 2,
    frames_analyzed: 12,
    liveness_verified: true,
    flag_reason: id % 2 === 0 ? "Clean session" : "Flagged: Elevated risk",
    started_at: "2026-12-28T05:00:00.000Z",
    ended_at: "2026-12-28T05:20:00.000Z",
    submission: { score: 8, total_questions: 10, percentage: 80.0 },
  };
}

describe("AdminDashboard", () => {
  beforeEach(() => {
    localStorage.clear();
    mockNavigate.mockReset();
    vi.restoreAllMocks();
    localStorage.setItem("proctor_jwt_token", "admin.jwt.token");
    localStorage.setItem("proctor_user", JSON.stringify({ id: 99, email: "admin@example.com", role: "admin" }));
    HTMLDialogElement.prototype.showModal = function showModal() {
      this.open = true;
    };
    HTMLDialogElement.prototype.close = function close() {
      this.open = false;
    };
  });

  it("paginates attempts using X-Total-Count header", async () => {
    const requestedUrls = [];
    vi.spyOn(globalThis, "fetch").mockImplementation(async (url) => {
      const target = String(url);
      requestedUrls.push(target);
      if (target.includes("/admin/exams")) return jsonResponse({ exams: [] });
      if (target.includes("/admin/attempts")) {
        if (target.includes("offset=25")) {
          return jsonResponse([makeAttemptRow(26)], 200, { "X-Total-Count": "60" });
        }
        return jsonResponse([makeAttemptRow(1)], 200, { "X-Total-Count": "60" });
      }
      return jsonResponse({});
    });

    render(
      <MemoryRouter>
        <AdminDashboard />
      </MemoryRouter>
    );

    expect(await screen.findByText(/Page 1 of 3/i)).toBeInTheDocument();
    expect(screen.getByText(/student1@example.com/i)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /^next$/i }));

    expect(await screen.findByText(/Page 2 of 3/i)).toBeInTheDocument();
    expect(screen.getByText(/student26@example.com/i)).toBeInTheDocument();
    expect(requestedUrls.some((u) => u.includes("offset=25"))).toBe(true);
  });

  it("supports multi-question builder, blocks duplicate exam_id, and reactivates archived exam on edit", async () => {
    let savedPayload = null;
    let updatedPayload = null;
    const examsCatalog = [
      {
        exam_id: "archived_quiz",
        title: "Archived Quiz",
        description: "Old quiz",
        duration_seconds: 900,
        question_count: 1,
        is_active: false,
      },
    ];

    const fetchSpy = vi.spyOn(globalThis, "fetch").mockImplementation(async (url, opts) => {
      const target = String(url);
      const method = (opts?.method || "GET").toUpperCase();
      if (target.includes("/admin/attempts")) {
        return jsonResponse([], 200, { "X-Total-Count": "0" });
      }
      if (target.endsWith("/admin/exams") && method === "GET") {
        return jsonResponse({ exams: examsCatalog });
      }
      if (target.endsWith("/admin/exams/archived_quiz") && method === "GET") {
        return jsonResponse({
          exam: {
            ...examsCatalog[0],
            questions: [{ question: "Legacy Q1?", options: ["No", "Yes"], correct_index: 1 }],
          },
        });
      }
      if (target.endsWith("/admin/exams/archived_quiz") && method === "PUT") {
        updatedPayload = JSON.parse(opts.body);
        return jsonResponse({ exam: { ...updatedPayload, question_count: updatedPayload.questions.length } });
      }
      if (target.endsWith("/admin/exams") && method === "POST") {
        savedPayload = JSON.parse(opts.body);
        return jsonResponse({ exam: { ...savedPayload, question_count: savedPayload.questions.length } }, 201);
      }
      return jsonResponse({});
    });

    render(
      <MemoryRouter>
        <AdminDashboard />
      </MemoryRouter>
    );

    fireEvent.click(await screen.findByRole("tab", { name: /exam management/i }));
    expect(await screen.findByText("Archived Quiz")).toBeInTheDocument();

    // 1) Duplicate exam_id is blocked client-side without POST
    fireEvent.change(screen.getByLabelText(/^exam id$/i), { target: { value: "archived_quiz" } });
    fireEvent.change(screen.getByLabelText(/^exam title$/i), { target: { value: "Dup Exam" } });
    fireEvent.change(screen.getByLabelText(/question 1 prompt/i), { target: { value: "Prompt 1" } });
    fireEvent.change(screen.getByLabelText("Question 1 Option A"), { target: { value: "Opt A" } });
    fireEvent.change(screen.getByLabelText("Question 1 Option B"), { target: { value: "Opt B" } });
    fireEvent.click(screen.getByRole("button", { name: /^save exam$/i }));

    expect(await screen.findByRole("alert")).toHaveTextContent(/already exists/i);
    expect(fetchSpy.mock.calls.some(([, o]) => (o?.method || "GET").toUpperCase() === "POST")).toBe(false);

    // 2) Add a second question and create a valid 2-question exam
    fireEvent.change(screen.getByLabelText(/^exam id$/i), { target: { value: "new_two_q" } });
    fireEvent.change(screen.getByLabelText(/^exam title$/i), { target: { value: "Two Question Exam" } });
    fireEvent.click(screen.getByRole("button", { name: /add question/i }));
    expect(screen.getByText(/2 Questions/i)).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText(/question 2 prompt/i), { target: { value: "Prompt 2" } });
    fireEvent.change(screen.getByLabelText("Question 2 Option A"), { target: { value: "Wrong" } });
    fireEvent.change(screen.getByLabelText("Question 2 Option B"), { target: { value: "Right" } });
    fireEvent.click(screen.getByRole("radio", { name: /mark option b as correct answer for question 2/i }));
    fireEvent.click(screen.getByRole("button", { name: /^save exam$/i }));

    await waitFor(() => {
      expect(savedPayload).not.toBeNull();
    });
    expect(savedPayload.exam_id).toBe("new_two_q");
    expect(savedPayload.questions).toHaveLength(2);
    expect(savedPayload.questions[1].correct_index).toBe(1);

    // 3) Edit archived exam -> PUT payload sends is_active: true to reactivate
    fireEvent.click(screen.getByRole("button", { name: /edit archived quiz/i }));
    expect(await screen.findByText(/edit exam: archived_quiz/i)).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText(/^exam title$/i), { target: { value: "Reactivated Quiz" } });
    fireEvent.click(screen.getByRole("button", { name: /^update exam$/i }));

    await waitFor(() => {
      expect(updatedPayload).not.toBeNull();
    });
    expect(updatedPayload.title).toBe("Reactivated Quiz");
    expect(updatedPayload.is_active).toBe(true);
  });

  it("supports multi-type exam creation with pool_size and pending grading queue filter", async () => {
    let createdPayload = null;
    const requestedUrls = [];

    vi.spyOn(globalThis, "fetch").mockImplementation(async (url, opts) => {
      const target = String(url);
      const method = (opts?.method || "GET").toUpperCase();
      requestedUrls.push(target);

      if (target.includes("/admin/grading/pending")) {
        return jsonResponse({ pending: [{ attempt_id: 12 }], total: 1 });
      }
      if (target.includes("/admin/attempts")) {
        const row = {
          ...makeAttemptRow(12),
          submission: {
            score: 1,
            total_questions: 2,
            earned_points: 2,
            max_points: 7,
            percentage: 28.6,
            grading_status: "pending_review",
          },
        };
        return jsonResponse([row], 200, { "X-Total-Count": "1" });
      }
      if (target.endsWith("/admin/exams") && method === "GET") {
        return jsonResponse({ exams: [] });
      }
      if (target.endsWith("/admin/exams") && method === "POST") {
        createdPayload = JSON.parse(opts.body);
        return jsonResponse({ exam: { ...createdPayload, question_count: createdPayload.questions.length } }, 201);
      }
      return jsonResponse({});
    });

    render(
      <MemoryRouter>
        <AdminDashboard />
      </MemoryRouter>
    );

    // Pending grading badge & filter
    expect(await screen.findByText(/pending grading/i, { selector: "span.badge" })).toBeInTheDocument();
    const pendingFilterBtn = screen.getByRole("button", { name: /pending grading/i });
    fireEvent.click(pendingFilterBtn);
    await waitFor(() => {
      expect(requestedUrls.some((u) => u.includes("grading_status=pending_review"))).toBe(true);
    });

    // Switch to Exam Management and build a mixed-type exam with pool_size
    fireEvent.click(screen.getByRole("tab", { name: /exam management/i }));
    fireEvent.change(screen.getByLabelText(/^exam id$/i), { target: { value: "mixed_builder_exam" } });
    fireEvent.change(screen.getByLabelText(/^exam title$/i), { target: { value: "Mixed Builder Exam" } });
    fireEvent.change(screen.getByLabelText(/question pool size/i), { target: { value: "1" } });

    fireEvent.change(screen.getByLabelText("Question 1 Type"), { target: { value: "short_answer" } });
    fireEvent.change(screen.getByLabelText("Question 1 Points"), { target: { value: "5" } });
    fireEvent.change(screen.getByLabelText(/question 1 prompt/i), {
      target: { value: "Describe ACID properties." },
    });

    fireEvent.click(screen.getByRole("button", { name: /^save exam$/i }));

    await waitFor(() => {
      expect(createdPayload).not.toBeNull();
    });
    expect(createdPayload.pool_size).toBe(1);
    expect(createdPayload.questions[0].question_type).toBe("short_answer");
    expect(createdPayload.questions[0].points).toBe(5);
  });
});
