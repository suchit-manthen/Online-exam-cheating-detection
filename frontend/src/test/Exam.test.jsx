import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import Exam from "../pages/Exam";

vi.mock("../components/Webcam", () => ({
  default: () => <div data-testid="mock-webcam" />,
}));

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
  });

  it("renders server questions, flags item, opens submit dialog, and displays graded result", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(async (url, opts) => {
      const target = String(url);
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
});
