import { useCallback, useEffect, useState } from "react";
import {
  ApiError, getHistory, getRecommendation, newKey, recordDecision, requestDocuments, startRun, waitForRun,
  type CurrentRecommendation, type Credentials, type Decision, type Outcome,
} from "./api";

const RANK: Record<Outcome, number> = { APPROVE: 0, ROUTE: 1, FLAG: 2, DENY: 3 };
const OUTCOMES: Outcome[] = ["APPROVE", "ROUTE", "FLAG", "DENY"];
const ROUTES = ["total_loss_desk", "bodily_injury_desk", "liability_desk", "coverage_review", "documents_outstanding", "manual_review"];
const CATEGORIES = ["missed_fraud_signal", "wrong_coverage", "documents_insufficient", "other"];
const AGENTS = ["file_reader", "coverage", "risk", "drafter", "none"];
const MIN_NOTE = 30;

export default function Review({ creds, claimId, canDecide }: { creds: Credentials; claimId: string; canDecide: boolean }) {
  const [current, setCurrent] = useState<CurrentRecommendation | null>(null);
  const [history, setHistory] = useState<Decision[]>([]);
  const [asOf, setAsOf] = useState("2024-12-31");
  const [progress, setProgress] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [overriding, setOverriding] = useState(false);
  const [outcome, setOutcome] = useState<Outcome>("FLAG");
  const [route, setRoute] = useState("manual_review");
  const [category, setCategory] = useState("other");
  const [agent, setAgent] = useState("none");
  const [note, setNote] = useState("");
  const [decisionKey, setDecisionKey] = useState(newKey());

  const load = useCallback(async () => {
    try {
      setCurrent(await getRecommendation(creds, claimId));
      setHistory(await getHistory(creds, claimId));
    } catch (error) {
      setMessage((error as Error).message);
    }
  }, [creds, claimId]);

  useEffect(() => { setMessage(null); setOverriding(false); setCurrent(null); void load(); }, [load]);

  const rec = current?.recommendation?.payload ?? null;
  const decided = current?.decision ?? null;
  const fallback = rec?.generated_by === "deterministic_fallback";
  const floor = rec?.floor_outcome ?? rec?.outcome ?? null;
  const belowFloor = overriding && floor !== null && RANK[outcome] < RANK[floor];

  async function draft() {
    setBusy(true); setMessage(null); setProgress("Starting");
    try {
      const { run_id } = await startRun(creds, claimId, asOf);
      const done = await waitForRun(creds, run_id, (run) =>
        setProgress(`${run.status}: ${run.steps.map((s) => `${s.step} ${s.status}`).join(", ") || "queued"}`));
      if (done.status === "error") setMessage(`The draft did not complete (${done.error ?? "error"}). Try again.`);
      await load();
    } catch (error) { setMessage((error as Error).message); } finally { setBusy(false); setProgress(null); }
  }

  async function decide(action: "confirm" | "override") {
    if (!current?.recommendation || !rec) return;
    setBusy(true); setMessage(null);
    const finalOutcome = action === "confirm" ? rec.outcome : outcome;
    const target = finalOutcome === "ROUTE" ? (action === "confirm" ? rec.route_target : route) : null;
    try {
      const result = await recordDecision(creds, claimId, {
        recommendation_id: current.recommendation.recommendation_id, action, final_outcome: finalOutcome,
        route_target: target, expected_claim_version: current.claim_version,
        ...(action === "override" ? { note: note.trim(), override_category: category, agent_at_fault: agent } : {}),
      }, decisionKey);
      setMessage(`Recorded. Current status (claims system) is now ${result.new_claim_status}.${result.below_floor ? " This went below the system's minimum outcome and is flagged for review." : ""}`);
      setDecisionKey(newKey()); setOverriding(false); setNote("");
      await load();
    } catch (error) {
      if (error instanceof ApiError && error.status >= 409) await load();      // show what changed
      setMessage((error as Error).message);
    } finally { setBusy(false); }
  }

  async function askForDocuments() {
    if (!rec) return;
    setBusy(true); setMessage(null);
    try {
      const done = await requestDocuments(creds, claimId, rec.facts.documents_missing, newKey());
      setMessage(`Drafted requests (not sent): ${done.requests.map((r) => r.document_type).join(", ")}.`);
    } catch (error) { setMessage((error as Error).message); } finally { setBusy(false); }
  }

  const noteOk = note.trim().length >= MIN_NOTE;

  return (
    <section aria-label="Recommendation">
      <h2>Recommendation</h2>
      {message && <p role="status">{message}</p>}
      {current && (
        <div aria-label="Current status">
          <p><strong>Current status (claims system):</strong> {current.claim_status}</p>
          <p><small>{decided
            ? `Set by ${decided.adjuster_id}'s recorded decision.`
            : "No decision has been recorded in ClaimSense for this draft. This value comes from the claims system and may be an older label; it is not the AI's draft or an adjuster's decision."}</small></p>
        </div>
      )}
      {canDecide && (
        <p>
          <label>As of <input type="date" value={asOf} onChange={(e) => setAsOf(e.target.value)} /></label>{" "}
          <button disabled={busy} onClick={draft}>{rec ? "Draft again" : "Draft recommendation"}</button>
          {progress && <span> {progress}</span>}
        </p>
      )}
      {!rec && !progress && <p>No draft yet.</p>}
      {rec && (
        <div>
          {fallback && (
            <p role="note"><strong>Automated drafting did not complete.</strong> This is a fallback, not a judgment: it can
              only be overridden, not confirmed. Partial results below are labelled and are not a decision.</p>
          )}
          {rec.generated_by === "code" && (
            <p role="note"><strong>AI agents unavailable; decided from code facts.</strong> The outcome below is the minimum code
              sets from the claim, policy and document records. It carries no model judgment. You can confirm or change it.</p>
          )}
          <p><strong>AI draft (not a decision):</strong> {rec.outcome}{rec.route_target ? ` (${rec.route_target})` : ""} — {fallback ? "fallback" : rec.generated_by === "code" ? "code floor" : "model draft"}.
            {" "}A licensed adjuster must confirm or change it.</p>
          {floor && <p>Minimum outcome set by code: {floor}</p>}
          <p>{rec.reasoning}</p>
          {rec.payout && <p><strong>Payout (computed by code):</strong> net ${rec.payout.net_usd} (gross ${rec.payout.gross_usd}, deductible ${rec.payout.deductible_usd})</p>}
          {rec.validator_notes.length > 0 && (<details><summary>Checks that fired</summary><ul>{rec.validator_notes.map((n, i) => <li key={i}>{n}</li>)}</ul></details>)}
          {rec.generated_by !== "model" && rec.partial_outputs.length > 0 && (
            <details open><summary>Partial: fallback run, not a decision</summary>
              <ul>{rec.partial_outputs.map((p) => <li key={p.step}>{p.step}: {p.status === "ok" ? "finished" : `failed (${p.error_class ?? "error"})`}</li>)}</ul>
            </details>
          )}
          {rec.facts.documents_missing.length > 0 && (
            <p>Missing documents: {rec.facts.documents_missing.join(", ")}{" "}
              {canDecide && !decided && <button disabled={busy} onClick={askForDocuments}>Draft document requests</button>}</p>
          )}
          {decided ? (
            <p role="status"><strong>Decided:</strong> {decided.action} → {decided.final_outcome} by {decided.adjuster_id}
              {decided.below_floor ? " (below the minimum outcome, flagged)" : ""}. Status set: {decided.new_claim_status}.</p>
          ) : canDecide ? (
            <div>
              {!overriding && <>
                <button disabled={busy || fallback} onClick={() => decide("confirm")}>Confirm {rec.outcome}</button>{" "}
                <button disabled={busy} onClick={() => setOverriding(true)}>Override…</button>
              </>}
              {overriding && (
                <form onSubmit={(e) => { e.preventDefault(); void decide("override"); }}>
                  <label>New outcome <select value={outcome} onChange={(e) => setOutcome(e.target.value as Outcome)}>{OUTCOMES.map((o) => <option key={o}>{o}</option>)}</select></label>
                  {outcome === "ROUTE" && <label> Route to <select value={route} onChange={(e) => setRoute(e.target.value)}>{ROUTES.map((o) => <option key={o}>{o}</option>)}</select></label>}
                  <label> Why <select value={category} onChange={(e) => setCategory(e.target.value)}>{CATEGORIES.map((o) => <option key={o}>{o}</option>)}</select></label>
                  <label> Which agent got it wrong <select value={agent} onChange={(e) => setAgent(e.target.value)}>{AGENTS.map((o) => <option key={o}>{o}</option>)}</select></label>
                  <label>Note (at least {MIN_NOTE} characters)<textarea value={note} onChange={(e) => setNote(e.target.value)} /></label>
                  {belowFloor && <p role="alert">This is below the minimum outcome ({floor}). It will be recorded and flagged for review.</p>}
                  <button type="submit" disabled={busy || !noteOk}>Record override</button>{" "}
                  <button type="button" onClick={() => setOverriding(false)}>Cancel</button>
                </form>
              )}
            </div>
          ) : <p>Read only: you can view this claim but not decide it.</p>}
        </div>
      )}
      {history.length > 0 && (
        <details><summary>Decision history ({history.length})</summary>
          <ul>{history.map((h) => <li key={h.decision_id}>{h.decided_at}: {h.adjuster_id} {h.action} → {h.final_outcome}{h.override_category ? ` (${h.override_category})` : ""}</li>)}</ul>
        </details>
      )}
    </section>
  );
}
