import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import PartnerIntegrationsModal from "../components/PartnerIntegrationsModal";
import SharedReport from "../pages/SharedReport";

function jsonResponse(body, status = 200) {
  return {
    ok: status >= 200 && status < 300,
    status,
    headers: { get: () => "application/json" },
    json: async () => body,
  };
}

const SAMPLE_REPORT = {
  attempt_id: 108,
  exam_id: "ai_exam_1",
  candidate_label: "cand-acme-42",
  external_candidate_id: "cand-acme-42",
  external_session_id: "lms-session-777",
  partner_name: "Acme LMS",
  status: "FLAGGED",
  cheating_score: 14,
  flag_reason: "Flagged: Elevated risk score",
  started_at: "2026-12-29T06:00:00.000Z",
  ended_at: "2026-12-29T06:25:00.000Z",
  face_registered: true,
  liveness_verified: true,
  frames_analyzed: 48,
  max_frame_gap_seconds: 2.1,
  event_count: 2,
  event_counts: { PHONE_DETECTED: 1, TAB_SWITCH: 1 },
  review: {
    reviewed: true,
    review_note: "Confirmed phone reflection near desk",
    reviewed_at: "2026-12-29T06:30:00.000Z",
  },
  submission: {
    score: 8,
    total_questions: 10,
    percentage: 80.0,
    earned_points: 8,
    max_points: 10,
    grading_status: "graded",
  },
  events: [
    {
      event_type: "PHONE_DETECTED",
      weight: 5,
      evidence_url: "https://cdn.example.test/evidence/108/phone.jpg",
      details: { confidence: 0.91 },
      time: "2026-12-29T06:10:00.000Z",
    },
    {
      event_type: "TAB_SWITCH",
      weight: 3,
      evidence_url: null,
      details: null,
      time: "2026-12-29T06:15:00.000Z",
    },
  ],
};

describe("SharedReport", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    HTMLDialogElement.prototype.showModal = function showModal() {
      this.open = true;
    };
    HTMLDialogElement.prototype.close = function close() {
      this.open = false;
    };
  });

  it("renders valid shared report and opens/closes evidence snapshot lightbox", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(jsonResponse(SAMPLE_REPORT));

    render(
      <MemoryRouter initialEntries={["/report/valid.jwt.token"]}>
        <Routes>
          <Route path="/report/:token" element={<SharedReport />} />
        </Routes>
      </MemoryRouter>
    );

    expect(await screen.findByText(/Integrity Report #108/i)).toBeInTheDocument();
    expect(screen.getByText(/cand-acme-42/i)).toBeInTheDocument();
    expect(screen.getByText(/lms-session-777/i)).toBeInTheDocument();
    expect(screen.getByText(/14 pts/i)).toBeInTheDocument();
    expect(screen.getByText(/PHONE DETECTED/i)).toBeInTheDocument();
    expect(screen.getByText(/Confirmed phone reflection near desk/i)).toBeInTheDocument();

    // Open snapshot lightbox
    fireEvent.click(screen.getByRole("button", { name: /view snapshot/i }));
    const dialog = await screen.findByRole("dialog");
    const img = within(dialog).getByAltText("Evidence snapshot for PHONE_DETECTED");
    expect(img).toHaveAttribute("src", "https://cdn.example.test/evidence/108/phone.jpg");

    // Close lightbox
    fireEvent.click(within(dialog).getByRole("button", { name: /^close$/i }));
    await waitFor(() => {
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    });
  });

  it("displays clear error state when report token is invalid or expired", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
      jsonResponse(
        {
          error: {
            code: "INVALID_REPORT_TOKEN",
            message: "Report link has expired",
          },
        },
        401
      )
    );

    render(
      <MemoryRouter initialEntries={["/report/expired.jwt.token"]}>
        <Routes>
          <Route path="/report/:token" element={<SharedReport />} />
        </Routes>
      </MemoryRouter>
    );

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent(/Report link has expired/i);
    expect(screen.queryByText(/Integrity Report #/i)).not.toBeInTheDocument();
  });
});

describe("PartnerIntegrationsModal", () => {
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

  it("creates a partner key, reveals one-time credentials, and displays embed snippet", async () => {
    let partnersList = [];
    vi.spyOn(globalThis, "fetch").mockImplementation(async (url, opts) => {
      const target = String(url);
      const method = (opts?.method || "GET").toUpperCase();
      if (target.endsWith("/admin/partners") && method === "GET") {
        return jsonResponse({ partners: partnersList });
      }
      if (target.endsWith("/admin/partners") && method === "POST") {
        const body = JSON.parse(opts.body);
        const createdPartner = {
          id: 7,
          name: body.name,
          api_key_prefix: "sk_live_abc12345",
          webhook_url: body.webhook_url || null,
          has_webhook_secret: true,
          is_active: true,
          deliveries_delivered: 0,
          deliveries_failed: 0,
          sessions_count: 0,
        };
        partnersList = [createdPartner];
        return jsonResponse(
          {
            partner: createdPartner,
            api_key: "sk_live_abc12345_full_secret_key",
            webhook_secret: "whsec_test_signing_secret",
          },
          201
        );
      }
      return jsonResponse({});
    });

    render(<PartnerIntegrationsModal open onClose={vi.fn()} onUnauthorized={vi.fn()} />);

    expect(await screen.findByText(/Partner API, Webhooks/i)).toBeInTheDocument();
    expect(screen.getByText(/secureexam-proctor\.js/i)).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText(/partner name/i), {
      target: { value: "Acme Assessment Portal" },
    });
    fireEvent.change(screen.getByLabelText(/webhook url/i), {
      target: { value: "https://acme.example.com/webhooks" },
    });
    fireEvent.click(screen.getByRole("button", { name: /create partner key/i }));

    expect(await screen.findByText("sk_live_abc12345_full_secret_key")).toBeInTheDocument();
    expect(screen.getByText("whsec_test_signing_secret")).toBeInTheDocument();
    expect(await screen.findByText("Acme Assessment Portal")).toBeInTheDocument();
  });
});
