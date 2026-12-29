import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import AttemptDetails from "../pages/AttemptDetails";

function jsonResponse(body, status = 200) {
  return {
    ok: status >= 200 && status < 300,
    status,
    headers: { get: () => "application/json" },
    json: async () => body,
  };
}

const INITIAL_DETAILS = {
  attempt: {
    attempt_id: 42,
    user_id: "student@example.com",
    exam_id: "ai_exam_1",
    status: "FLAGGED",
    cheating_score: 8,
    event_count: 1,
    event_counts: { TAB_SWITCH: 1 },
    frames_analyzed: 14,
    liveness_verified: true,
    face_registered: true,
    flag_reason: "Flagged: Elevated risk score",
    started_at: "2026-12-28T05:00:00.000Z",
    ended_at: "2026-12-28T05:25:00.000Z",
    reviewed_by: null,
    review_note: null,
    reviewed_at: null,
    submission: { score: 9, total_questions: 10, percentage: 90 },
  },
  events: [
    {
      event_type: "TAB_SWITCH",
      weight: 3,
      evidence_url: null,
      details: null,
      time: "2026-12-28T05:10:00.000Z",
    },
  ],
};

describe("AttemptDetails", () => {
  beforeEach(() => {
    localStorage.clear();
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

  it("fetches details exactly once on mount and saves proctor review without a duplicate GET", async () => {
    let getDetailsCount = 0;
    let submittedReviewBody = null;

    vi.spyOn(globalThis, "fetch").mockImplementation(async (url, opts) => {
      const target = String(url);
      const method = (opts?.method || "GET").toUpperCase();
      if (target.includes("/admin/attempt/42/details") && method === "GET") {
        getDetailsCount += 1;
        return jsonResponse(INITIAL_DETAILS);
      }
      if (target.includes("/admin/attempts/42/review") && method === "POST") {
        submittedReviewBody = JSON.parse(opts.body);
        return jsonResponse({
          attempt: {
            ...INITIAL_DETAILS.attempt,
            status: "COMPLETED",
            reviewed_by: "admin@example.com",
            review_note: "Confirmed lighting glare false positive",
            reviewed_at: "2026-12-28T05:30:00.000Z",
            flag_reason: "Reviewed & cleared by admin: Confirmed lighting glare false positive",
          },
          events: INITIAL_DETAILS.events,
        });
      }
      return jsonResponse({});
    });

    render(
      <MemoryRouter initialEntries={["/admin/attempt/42"]}>
        <Routes>
          <Route path="/admin/attempt/:id" element={<AttemptDetails />} />
        </Routes>
      </MemoryRouter>
    );

    expect(await screen.findByText(/Session #42 Audit/i)).toBeInTheDocument();
    expect(getDetailsCount).toBe(1);

    fireEvent.click(screen.getByRole("radio", { name: /clear false positive/i }));
    fireEvent.change(screen.getByLabelText(/reviewer note/i), {
      target: { value: "Confirmed lighting glare false positive" },
    });
    fireEvent.click(screen.getByRole("button", { name: /save review decision/i }));

    expect(await screen.findByRole("status")).toHaveTextContent(/proctor review saved/i);
    expect(submittedReviewBody).toEqual({
      status: "COMPLETED",
      review_note: "Confirmed lighting glare false positive",
    });
    expect(screen.getByText(/Reviewed by:/i)).toBeInTheDocument();
    await waitFor(() => {
      expect(getDetailsCount).toBe(1);
    });
  });

  it("renders subjective student answers and saves manual grades via POST /admin/attempts/:id/grade", async () => {
    let getDetailsCount = 0;
    let submittedGradePayload = null;

    const detailsWithPending = {
      attempt: {
        ...INITIAL_DETAILS.attempt,
        status: "COMPLETED",
        submission: {
          score: 1,
          total_questions: 2,
          earned_points: 2,
          max_points: 7,
          percentage: 28.6,
          grading_status: "pending_review",
          answers: {
            0: 1,
            1: "Transactions guarantee atomicity and durability.",
          },
          question_grades: {
            0: {
              question_id: 1,
              question_type: "mcq_single",
              earned_points: 2,
              max_points: 2,
              status: "auto_graded",
              feedback: "",
            },
            1: {
              question_id: 2,
              question_type: "short_answer",
              earned_points: 0,
              max_points: 5,
              status: "pending_manual",
              feedback: "",
            },
          },
        },
      },
      events: [],
      questions: [
        { id: 1, question: "Pick right", question_type: "mcq_single", points: 2, options: ["No", "Yes"] },
        { id: 2, question: "Explain ACID", question_type: "short_answer", points: 5, metadata: { rubric: "Mention atomicity" } },
      ],
    };

    vi.spyOn(globalThis, "fetch").mockImplementation(async (url, opts) => {
      const target = String(url);
      const method = (opts?.method || "GET").toUpperCase();
      if (target.includes("/admin/attempt/42/details") && method === "GET") {
        getDetailsCount += 1;
        return jsonResponse(detailsWithPending);
      }
      if (target.includes("/admin/attempts/42/grade") && method === "POST") {
        submittedGradePayload = JSON.parse(opts.body);
        return jsonResponse({
          ...detailsWithPending,
          attempt: {
            ...detailsWithPending.attempt,
            submission: {
              ...detailsWithPending.attempt.submission,
              earned_points: 6.5,
              max_points: 7,
              percentage: 92.9,
              grading_status: "graded",
              graded_by: "admin@example.com",
              question_grades: {
                ...detailsWithPending.attempt.submission.question_grades,
                1: {
                  question_id: 2,
                  question_type: "short_answer",
                  earned_points: 4.5,
                  max_points: 5,
                  status: "manually_graded",
                  feedback: "Clear explanation",
                },
              },
            },
          },
        });
      }
      return jsonResponse({});
    });

    render(
      <MemoryRouter initialEntries={["/admin/attempt/42"]}>
        <Routes>
          <Route path="/admin/attempt/:id" element={<AttemptDetails />} />
        </Routes>
      </MemoryRouter>
    );

    expect(await screen.findByText(/Transactions guarantee atomicity and durability/i)).toBeInTheDocument();
    expect(screen.getByText(/Mention atomicity/i)).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText("Points for Question 2"), { target: { value: "4.5" } });
    fireEvent.change(screen.getByLabelText("Feedback for Question 2"), { target: { value: "Clear explanation" } });
    fireEvent.click(screen.getByRole("button", { name: /save grades/i }));

    expect(await screen.findByRole("status")).toHaveTextContent(/manual grades saved/i);
    expect(submittedGradePayload).toEqual({
      grades: {
        1: { earned_points: 4.5, feedback: "Clear explanation" },
      },
    });
    expect(screen.getByText(/6\.5 \/ 7 pts/i)).toBeInTheDocument();
    expect(getDetailsCount).toBe(1);
  });
});
