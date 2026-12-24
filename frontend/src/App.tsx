import { useEffect, useState } from "react";
import { getClaim, listClaims, type ClaimDetail, type ClaimListItem } from "./api";

const users = ["alice", "bob", "carol", "david", "eve", "frank"];

function field(detail: Record<string, unknown>, key: string) {
  const value = detail[key];
  return value === null || value === undefined ? "-" : String(value);
}

export default function App() {
  const [user, setUser] = useState("alice");
  const [claims, setClaims] = useState<ClaimListItem[]>([]);
  const [selected, setSelected] = useState<string | null>(null);
  const [detail, setDetail] = useState<ClaimDetail | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    setSelected(null);
    setDetail(null);
    setError(null);
    listClaims(user)
      .then(setClaims)
      .catch((reason: Error) => setError(reason.message));
  }, [user]);

  useEffect(() => {
    if (!selected) return;
    setDetail(null);
    setError(null);
    getClaim(user, selected)
      .then(setDetail)
      .catch((reason: Error) => setError(reason.message));
  }, [selected, user]);

  return (
    <main>
      <h1>ClaimSense Dashboard</h1>
      <label>
        Development user{" "}
        <select value={user} onChange={(event) => setUser(event.target.value)}>
          {users.map((candidate) => (
            <option key={candidate} value={candidate}>{candidate}</option>
          ))}
        </select>
      </label>
      {error && <p role="alert">{error}</p>}
      <section>
        <h2>Assigned claims</h2>
        <ul>
          {claims.map((claim) => (
            <li key={claim.claim_id}>
              <button onClick={() => setSelected(claim.claim_id)}>
                {claim.claim_id} — {claim.incident_type}
              </button>
            </li>
          ))}
        </ul>
      </section>
      {detail && (
        <section>
          <h2>Claim detail</h2>
          <p><strong>Claim:</strong> {field(detail.claim, "claim_id")}</p>
          <p><strong>Claim status:</strong> {field(detail.claim, "claim_status")}</p>
          <h3>Policy</h3>
          <p><strong>Policy:</strong> {field(detail.policy, "policy_id")}</p>
          <p><strong>Form:</strong> {field(detail.policy, "form_id")}</p>
          <p><strong>Edition:</strong> {field(detail.policy, "edition")}</p>
          <p><strong>Policy start:</strong> {field(detail.policy, "policy_start")}</p>
          <p><strong>Policy end:</strong> {field(detail.policy, "policy_end")}</p>
          <p><strong>Legacy policy status:</strong> {field(detail.policy, "policy_status")}</p>
          <h3>Vehicle</h3>
          <p>{field(detail.vehicle, "vehicle_year")} {field(detail.vehicle, "vehicle_make")} {field(detail.vehicle, "vehicle_model")} ({field(detail.vehicle, "vin")})</p>
          <h3>Documents</h3>
          <ul>
            {detail.documents.map((document) => (
              <li key={String(document.document_id)}>
                {field(document, "document_id")} — {field(document, "document_type")}
                {" "}— {field(document, "description")} — {field(document, "page_count")} pages
              </li>
            ))}
          </ul>
        </section>
      )}
    </main>
  );
}
