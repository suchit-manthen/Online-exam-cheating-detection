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
});
