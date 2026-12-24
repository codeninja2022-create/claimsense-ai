import "@testing-library/jest-dom/vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { expect, test, vi } from "vitest";
import App from "./App";

vi.mock("./api", () => ({
  listClaims: vi.fn(async (user: string) => user === "david"
    ? [{ claim_id: "CLM-2024-2822", policy_id: "POL-TXA-89582", incident_date: "2024-01-31", incident_type: "Pothole damage", claim_status: "Approved", assigned_adjuster: "david" }]
    : []),
  getClaim: vi.fn(async () => ({
    claim: { claim_id: "CLM-2024-2822", claim_status: "Approved" },
    policy: {
      policy_id: "POL-TXA-89582",
      form_id: "TXA-PAP-01",
      edition: "2023-01",
      policy_start: "2023-01-28",
      policy_end: "2024-01-28",
      policy_status: "Active",
    },
    vehicle: { vin: "5XYPGDA50NG024689", vehicle_year: 2022, vehicle_make: "Kia", vehicle_model: "Sorento" },
    documents: [
      { document_id: "DOC-00054", document_type: "FNOL_FORM", description: "First Notice", page_count: 2 },
      { document_id: "DOC-00055", document_type: "DAMAGE_PHOTOS", description: "Photos", page_count: 1 },
    ],
  })),
}));

test("david can open 2822 and see raw policy metadata and 2 documents", async () => {
  render(<App />);
  fireEvent.change(screen.getByLabelText(/development user/i), { target: { value: "david" } });

  await waitFor(() => expect(screen.getByRole("button", { name: /CLM-2024-2822/ })).toBeInTheDocument());
  fireEvent.click(screen.getByRole("button", { name: /CLM-2024-2822/ }));

  await waitFor(() => expect(screen.getByText("TXA-PAP-01")).toBeInTheDocument());
  expect(screen.getByText("2023-01-28")).toBeInTheDocument();
  expect(screen.getByText("2024-01-28")).toBeInTheDocument();
  expect(screen.getByText("2023-01")).toBeInTheDocument();
  expect(screen.getAllByRole("listitem")).toHaveLength(3);
  expect(screen.getByText(/DOC-00054/)).toBeInTheDocument();
  expect(screen.getByText(/DOC-00055/)).toBeInTheDocument();
});
