import "@testing-library/jest-dom/vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import App from "./App";
import { authSettings, devPickerAllowed } from "./auth";
import * as api from "./api";

vi.mock("./auth", async (orig) => ({ ...(await orig<typeof import("./auth")>()), devPickerAllowed: vi.fn(() => true) }));

const rec = {
  claim_id: "CLM-2024-2822", run_id: "r1", generated_by: "model", outcome: "FLAG", route_target: null, coverage_line: "collision",
  reasoning: "Signals need an investigator.", payout: null, validator_notes: [], judgments: [],
  facts: { documents_missing: ["POLICE_REPORT"] }, floor_outcome: "FLAG", floor_route_target: null, partial_outputs: [],
};
const fallbackRec = { ...rec, generated_by: "deterministic_fallback", outcome: "ROUTE", route_target: "manual_review", floor_outcome: "ROUTE",
  partial_outputs: [{ step: "file_reader", status: "ok", error_class: null }, { step: "drafter", status: "failed", error_class: "TimeoutError" }] };

let current: unknown;
vi.mock("./api", async (orig) => {
  const real = await orig<typeof import("./api")>();
  return {
    ...real,
    getMe: vi.fn(async () => ({ user_id: "x", roles: ["adjuster"] })),
    listClaims: vi.fn(async () => [{ claim_id: "CLM-2024-2822", policy_id: "P", incident_date: "2024-01-31", incident_type: "Pothole damage", claim_status: "Pending Review", assigned_adjuster: "david" }]),
    listFlagged: vi.fn(async () => []),
    getClaim: vi.fn(async () => ({
      claim: { claim_id: "CLM-2024-2822", claim_status: "Pending Review" },
      policy: { policy_id: "POL-TXA-89582", form_id: "TXA-PAP-01", edition: "2023-01", policy_start: "2023-01-28", policy_end: "2024-01-28", policy_status: "Active" },
      vehicle: { vin: "5XY", vehicle_year: 2022, vehicle_make: "Kia", vehicle_model: "Sorento" },
      documents: [{ document_id: "DOC-00054", document_type: "FNOL_FORM", description: "First Notice", page_count: 2 }],
    })),
    getRecommendation: vi.fn(async () => current),
    getHistory: vi.fn(async () => []),
    recordDecision: vi.fn(async () => ({ new_claim_status: "Under Investigation", below_floor: false })),
    requestDocuments: vi.fn(async () => ({ requests: [{ document_type: "POLICE_REPORT", state: "draft" }] })),
  };
});

function drafted(payload: unknown) {
  current = { claim_version: 3, claim_status: "Pending Review", recommendation: { recommendation_id: "rid-1", payload, status: "current" }, decision: null };
}

async function open() {
  render(<App />);
  fireEvent.change(screen.getByLabelText(/development user/i), { target: { value: "david" } });
  fireEvent.click(await screen.findByRole("button", { name: /CLM-2024-2822/ }));
  await screen.findByText(/Signals need an investigator/);
}

beforeEach(() => { vi.clearAllMocks(); });
afterEach(cleanup);

test("a draft shows as a draft, with the claim status unchanged and confirm available", async () => {
  drafted(rec);
  await open();
  expect(screen.getByText(/A licensed adjuster must confirm or change it/)).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: /Confirm FLAG/ }));
  await waitFor(() => expect(api.recordDecision).toHaveBeenCalled());
  const [, claim, body, key] = (api.recordDecision as unknown as { mock: { calls: unknown[][] } }).mock.calls[0];
  expect(claim).toBe("CLM-2024-2822");
  expect(body).toMatchObject({ recommendation_id: "rid-1", action: "confirm", final_outcome: "FLAG", expected_claim_version: 3 });
  expect(String(key)).toMatch(/^ui-/);
});

test("an override needs a note of 30 characters and warns when it goes below the minimum outcome", async () => {
  drafted(rec);
  await open();
  fireEvent.click(screen.getByRole("button", { name: /Override/ }));
  fireEvent.change(screen.getByLabelText(/New outcome/), { target: { value: "APPROVE" } });
  expect(screen.getByRole("alert")).toHaveTextContent(/below the minimum outcome \(FLAG\)/);
  const record = screen.getByRole("button", { name: /Record override/ });
  expect(record).toBeDisabled();
  fireEvent.change(screen.getByLabelText(/Note/), { target: { value: "Photos show prior damage the estimate ignores." } });
  expect(record).toBeEnabled();
});

test("a fallback draft cannot be confirmed and labels its partial results", async () => {
  drafted(fallbackRec);
  render(<App />);
  fireEvent.change(screen.getByLabelText(/development user/i), { target: { value: "david" } });
  fireEvent.click(await screen.findByRole("button", { name: /CLM-2024-2822/ }));
  await screen.findByText(/Partial: fallback run, not a decision/);
  expect(screen.getByRole("button", { name: /Confirm ROUTE/ })).toBeDisabled();
  expect(screen.getByText(/drafter: failed \(TimeoutError\)/)).toBeInTheDocument();
});

test("missing documents offer draft requests that are not sent", async () => {
  drafted(rec);
  await open();
  fireEvent.click(screen.getByRole("button", { name: /Draft document requests/ }));
  await waitFor(() => expect(screen.getByText(/Drafted requests \(not sent\): POLICE_REPORT/)).toBeInTheDocument());
});

test("the SIU user sees no decision controls", async () => {
  drafted(rec);
  render(<App />);
  fireEvent.change(screen.getByLabelText(/development user/i), { target: { value: "audrey" } });
  fireEvent.click(await screen.findByRole("button", { name: /CLM-2024-2822/ }));
  await screen.findByText(/Signals need an investigator/);
  expect(screen.queryByRole("button", { name: /Confirm/ })).toBeNull();
  expect(screen.getByText(/Read only/)).toBeInTheDocument();
});

test("auth settings need all three Entra values, and a production build never shows the dev picker", () => {
  expect(authSettings({})).toBeNull();
  expect(authSettings({ VITE_ENTRA_TENANT_ID: "t", VITE_ENTRA_WEB_CLIENT_ID: "w", VITE_ENTRA_API_CLIENT_ID: "a" }))
    .toEqual({ tenant: "t", client: "w", scope: "api://a/claims" });
  const real = vi.importActual<typeof import("./auth")>("./auth");
  return real.then((m) => {
    expect(m.devPickerAllowed({ DEV: false, VITE_AUTH_MODE: "dev" })).toBe(false);
    expect(m.devPickerAllowed({ DEV: true })).toBe(false);
    expect(m.devPickerAllowed({ DEV: true, VITE_AUTH_MODE: "dev" })).toBe(true);
    void devPickerAllowed;
  });
});

test("the claims-system status is labelled and shown apart from the AI draft, so a legacy Approved is not read as a decision", async () => {
  drafted({ ...rec, outcome: "DENY", floor_outcome: "DENY" });
  (current as { claim_status: string }).claim_status = "Approved";
  await open();
  const status = screen.getByLabelText("Current status");
  expect(status).toHaveTextContent("Current status (claims system): Approved");
  expect(status).toHaveTextContent(/not the AI's draft or an adjuster's decision/);
  const draft = screen.getByText(/AI draft \(not a decision\):/).closest("p")!;
  expect(draft).toHaveTextContent("DENY");
  expect(draft).not.toHaveTextContent("Approved");
  expect(status.contains(draft)).toBe(false);
});
