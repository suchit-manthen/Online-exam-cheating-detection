import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import OrgGovernanceModal from "../components/OrgGovernanceModal";

function jsonResponse(body, status = 200) {
  return {
    ok: status >= 200 && status < 300,
    status,
    headers: { get: () => "application/json" },
    json: async () => body,
  };
}

describe("OrgGovernanceModal", () => {
  beforeEach(() => {
    localStorage.clear();
    vi.restoreAllMocks();
    localStorage.setItem("proctor_jwt_token", "admin.jwt.token");
    HTMLDialogElement.prototype.showModal = function showModal() {
      this.open = true;
    };
    HTMLDialogElement.prototype.close = function close() {
      this.open = false;
    };
  });

  it("loads organizations, creates a new tenant org, and runs dry-run & live privacy purge", async () => {
    const orgList = [
      {
        id: 1,
        slug: "default",
        name: "Default Organization",
        brand_color: "#2563eb",
        logo_url: null,
        proctoring_profile: "balanced",
        retention_days: 30,
        require_biometric_consent: true,
        is_active: true,
        exam_count: 2,
        attempt_count: 5,
      },
    ];
    let createdPayload = null;
    const purgePayloads = [];

    vi.spyOn(globalThis, "fetch").mockImplementation(async (url, opts) => {
      const target = String(url);
      const method = (opts?.method || "GET").toUpperCase();

      if (target.includes("/admin/organizations") && method === "GET") {
        return jsonResponse({ organizations: [...orgList] });
      }
      if (target.includes("/admin/organizations") && method === "POST") {
        createdPayload = JSON.parse(opts.body);
        const created = {
          id: 2,
          ...createdPayload,
          is_active: true,
          exam_count: 0,
          attempt_count: 0,
        };
        orgList.push(created);
        return jsonResponse({ organization: created }, 201);
      }
      if (target.includes("/admin/privacy/purge-expired") && method === "POST") {
        const body = JSON.parse(opts.body);
        purgePayloads.push(body);
        return jsonResponse({
          dry_run: body.dry_run,
          retention_days: body.retention_days,
          org_id: body.org_id ?? null,
          expired_attempts: 3,
          purged_embeddings: 2,
          purged_snapshots: 4,
        });
      }
      return jsonResponse({});
    });

    render(<OrgGovernanceModal open={true} onClose={vi.fn()} onUnauthorized={vi.fn()} />);

    // Initial org loaded
    expect(await screen.findByText("Default Organization")).toBeInTheDocument();

    // Create a new tenant organization
    fireEvent.change(screen.getByLabelText(/organization slug/i), {
      target: { value: "acme-uni" },
    });
    fireEvent.change(screen.getByLabelText(/organization name/i), {
      target: { value: "Acme University" },
    });
    fireEvent.change(screen.getByLabelText(/proctoring profile/i), {
      target: { value: "strict" },
    });
    fireEvent.change(screen.getByLabelText(/retention days/i), {
      target: { value: "14" },
    });
    fireEvent.click(screen.getByRole("button", { name: /create organization/i }));

    await waitFor(() => {
      expect(screen.getByText("Acme University")).toBeInTheDocument();
    });
    expect(createdPayload).toMatchObject({
      slug: "acme-uni",
      name: "Acme University",
      proctoring_profile: "strict",
      retention_days: 14,
      require_biometric_consent: true,
    });

    // Run Dry-Run Preview
    fireEvent.change(screen.getByLabelText(/retention window/i), {
      target: { value: "21" },
    });
    fireEvent.click(screen.getByRole("button", { name: /dry-run preview/i }));

    expect(await screen.findByText(/dry-run summary/i)).toBeInTheDocument();
    expect(screen.getByRole("region", { name: /retention purge summary/i })).toHaveTextContent(
      /3 expired attempts/i
    );

    // Execute Live Privacy Purge
    fireEvent.click(screen.getByRole("button", { name: /execute privacy purge/i }));

    expect(await screen.findByText(/live purge executed/i)).toBeInTheDocument();
    expect(purgePayloads).toEqual([
      { retention_days: 21, dry_run: true },
      { retention_days: 21, dry_run: false },
    ]);
  });
});
