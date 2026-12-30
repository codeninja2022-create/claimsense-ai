import { useEffect, useMemo, useState } from "react";
import { getClaim, getMe, listClaims, listFlagged, type ClaimDetail, type ClaimListItem, type Credentials } from "./api";
import { accessToken, authSettings, currentAccount, devPickerAllowed, redirectProblem, signIn, signOut } from "./auth";
import Review from "./Review";

const users = ["alice", "bob", "carol", "david", "eve", "frank", "sam", "siu_sue", "audrey"];
const SIU = new Set(["siu_sue"]);
const READ_ONLY = new Set(["siu_sue", "audrey"]);

function field(detail: Record<string, unknown>, key: string) {
  const value = detail[key];
  return value === null || value === undefined ? "-" : String(value);
}

export default function App() {
  const settings = useMemo(() => authSettings(), []);
  const dev = devPickerAllowed();
  const [user, setUser] = useState("alice");
  const [account, setAccount] = useState<string | null | undefined>(dev ? null : undefined);   // undefined = checking
  const [claims, setClaims] = useState<ClaimListItem[]>([]);
  const [selected, setSelected] = useState<string | null>(null);
  const [detail, setDetail] = useState<ClaimDetail | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [authError, setAuthError] = useState<string | null>(null);

  useEffect(() => {
    if (dev || !settings) return;
    currentAccount(settings)
      .then((a) => setAccount(a ? a.username : null))
      .catch((reason: Error) => { setAuthError(`Sign-in could not be completed: ${reason.message}`); setAccount(null); });
  }, [dev, settings]);

  const creds: Credentials | null = useMemo(() => {
    if (dev) return { kind: "dev", user };
    if (settings && account) return { kind: "token", token: () => accessToken(settings) };
    return null;
  }, [dev, user, settings, account]);

  const [roles, setRoles] = useState<string[]>([]);
  useEffect(() => {
    setRoles([]);
    if (creds && !dev) getMe(creds).then((me) => setRoles(me.roles)).catch(() => setRoles([]));
  }, [creds, dev]);
  const readOnly = dev ? READ_ONLY.has(user) : !roles.some((r) => r === "adjuster" || r === "senior_adjuster");
  const siu = dev ? SIU.has(user) : roles.includes("siu");

  useEffect(() => {
    setSelected(null); setDetail(null); setError(null); setClaims([]);
    if (!creds) return;
    (siu ? listFlagged(creds) : listClaims(creds)).then(setClaims).catch((reason: Error) => setError(reason.message));
  }, [creds, siu]);

  useEffect(() => {
    if (!selected || !creds) return;
    setDetail(null); setError(null);
    getClaim(creds, selected).then(setDetail).catch((reason: Error) => setError(reason.message));
  }, [selected, creds]);

  if (!dev && !settings) {
    return <main><h1>ClaimSense Dashboard</h1><p role="alert">Sign-in is not configured. Set the VITE_ENTRA_* values (see frontend/.env.example).</p></main>;
  }
  if (!dev && account === undefined) return <main><h1>ClaimSense Dashboard</h1><p>Checking sign-in…</p></main>;
  if (!dev && !account && settings) {
    const problem = redirectProblem() ?? authError;
    return (
      <main>
        <h1>ClaimSense Dashboard</h1>
        {problem && <p role="alert">{problem}</p>}
        <p><button onClick={() => void signIn(settings).catch((reason: Error) => setAuthError(`Could not start sign-in: ${reason.message}`))}>Sign in with Microsoft</button></p>
      </main>
    );
  }

  return (
    <main>
      <h1>ClaimSense Dashboard</h1>
      {dev ? (
        <label>
          Development user{" "}
          <select value={user} onChange={(event) => setUser(event.target.value)}>
            {users.map((candidate) => (<option key={candidate} value={candidate}>{candidate}</option>))}
          </select>
        </label>
      ) : (
        <p>Signed in as {account} <button onClick={() => settings && void signOut(settings)}>Sign out</button></p>
      )}
      {error && <p role="alert">{error}</p>}
      <section>
        <h2>{siu ? "Flagged claims (read only)" : "Assigned claims"}</h2>
        <ul>
          {claims.map((claim) => (
            <li key={claim.claim_id}>
              <button onClick={() => setSelected(claim.claim_id)}>{claim.claim_id} — {claim.incident_type}</button>
            </li>
          ))}
        </ul>
      </section>
      {detail && creds && (
        <section>
          <h2>Claim detail</h2>
          <p><strong>Claim:</strong> {field(detail.claim, "claim_id")}</p>
          <p><strong>Current status (claims system):</strong> {field(detail.claim, "claim_status")}</p>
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
          <Review creds={creds} claimId={selected!} claim={detail.claim} canDecide={!readOnly} />
        </section>
      )}
    </main>
  );
}
