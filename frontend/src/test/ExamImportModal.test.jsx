import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import ExamImportModal from "../components/ExamImportModal";

describe("ExamImportModal", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    // jsdom does not implement HTMLDialogElement.showModal / close
    HTMLDialogElement.prototype.showModal = function showModal() {
      this.open = true;
    };
    HTMLDialogElement.prototype.close = function close() {
      this.open = false;
    };
    URL.createObjectURL = vi.fn(() => "blob:mock-template");
    URL.revokeObjectURL = vi.fn();
  });

  it("downloads CSV template when requested", async () => {
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      status: 200,
      headers: new Headers({ "content-type": "text/csv" }),
      text: async () => "question_type,prompt\nmcq_single,Hello?\n",
    });
    vi.stubGlobal("fetch", fetchMock);

    render(
      <ExamImportModal
        open={true}
        exams={[{ exam_id: "ex_1", title: "Exam 1", question_count: 5 }]}
        onClose={() => {}}
        onImported={() => {}}
      />
    );

    fireEvent.click(screen.getByRole("button", { name: /Download CSV Template/i }));

    await waitFor(() => {
      expect(fetchMock).toHaveBeenCalledWith(
        expect.stringContaining("/admin/exams/import/template?format=csv"),
        expect.any(Object)
      );
    });
  });

  it("shows validation preview errors and blocks confirm until valid", async () => {
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      status: 200,
      headers: new Headers({ "content-type": "application/json" }),
      json: async () => ({
        format_detected: "csv",
        valid_count: 1,
        error_count: 1,
        errors: [{ index: 2, field: "correct_index", message: "Out of bounds" }],
        exam_meta: {},
        type_breakdown: { mcq_single: 1 },
        questions: [
          { question: "Valid Q1?", question_type: "mcq_single", points: 2, options: ["A", "B"] },
        ],
      }),
    });
    vi.stubGlobal("fetch", fetchMock);

    render(
      <ExamImportModal
        open={true}
        exams={[]}
        onClose={() => {}}
        onImported={() => {}}
      />
    );

    const textarea = screen.getByLabelText(/Or Paste Raw Content/i);
    fireEvent.change(textarea, { target: { value: "question_type,prompt" } });
    fireEvent.click(screen.getByRole("button", { name: /Validate & Preview/i }));

    expect(await screen.findByText(/1 valid question, 1 error/i)).toBeInTheDocument();
    expect(screen.getByText(/Out of bounds/i)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Confirm Import/i })).toBeDisabled();
  });

  it("validates cleanly and confirms import", async () => {
    const onImported = vi.fn();
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce({
        ok: true,
        status: 200,
        headers: new Headers({ "content-type": "application/json" }),
        json: async () => ({
          format_detected: "json",
          valid_count: 2,
          error_count: 0,
          errors: [],
          exam_meta: { exam_id: "new_imp", title: "New Imported Exam", duration_seconds: 1800 },
          type_breakdown: { mcq_single: 1, short_answer: 1 },
          questions: [
            { question: "Q1?", question_type: "mcq_single", points: 1, options: ["A", "B"] },
            { question: "Q2?", question_type: "short_answer", points: 3, options: [] },
          ],
        }),
      })
      .mockResolvedValueOnce({
        ok: true,
        status: 201,
        headers: new Headers({ "content-type": "application/json" }),
        json: async () => ({
          exam: { exam_id: "new_imp", title: "New Imported Exam", question_count: 2 },
          imported_count: 2,
          format_detected: "json",
          mode: "create",
        }),
      });
    vi.stubGlobal("fetch", fetchMock);

    render(
      <ExamImportModal
        open={true}
        exams={[]}
        onClose={() => {}}
        onImported={onImported}
      />
    );

    const textarea = screen.getByLabelText(/Or Paste Raw Content/i);
    fireEvent.change(textarea, { target: { value: "[]" } });
    fireEvent.click(screen.getByRole("button", { name: /Validate & Preview/i }));

    expect(await screen.findByText(/2 valid questions/i)).toBeInTheDocument();
    const confirmBtn = screen.getByRole("button", { name: /Confirm Import/i });
    expect(confirmBtn).toBeEnabled();

    fireEvent.click(confirmBtn);

    await waitFor(() => {
      expect(onImported).toHaveBeenCalledWith(
        expect.objectContaining({
          imported_count: 2,
          format_detected: "json",
          mode: "create",
        })
      );
    });
  });
});
