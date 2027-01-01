export type ClaimListItem = {
  claim_id: string;
  policy_id: string;
  incident_date: string;
  incident_type: string;
  claim_status: string;
  assigned_adjuster: string;
};

export type ClaimDetail = {
  claim: Record<string, unknown>;
  policy: Record<string, unknown>;
  vehicle: Record<string, unknown>;
  documents: Array<Record<string, unknown>>;
};

export type PartialOutput = { step: string; status: "ok" | "failed"; error_class: string | null };

export type Recommendation = {
  claim_id: string;
  run_id: string;
  generated_by: "model" | "deterministic_fallback" | "code";
  outcome: Outcome;
  route_target: string | null;
  coverage_line: string | null;
  reasoning: string;
  payout: { basis: string; gross_usd: string; deductible_usd: string; net_usd: string } | null;
  validator_notes: string[];
  judgments: Array<{ topic?: string; finding?: string; confidence?: string; citations?: Array<{ source: string; ref: string; quote?: string | null }> }>;
  responding_clauses?: string[];
  facts: { documents_missing: string[] } & Record<string, unknown>;
  floor_outcome: Outcome | null;
  floor_route_target: string | null;
  partial_outputs: PartialOutput[];
};

export type Outcome = "APPROVE" | "FLAG" | "ROUTE" | "DENY";

export type Decision = {
  decision_id: string;
  action: "confirm" | "override";
  final_outcome: Outcome;
  route_target: string | null;
  note: string | null;
  override_category: string | null;
  below_floor: boolean;
  new_claim_status: string;
  adjuster_id: string;
  decided_at: string;
};

export type CurrentRecommendation = {
  claim_version: number;
  claim_status: string;
  recommendation: { recommendation_id: string; payload: Recommendation; status: string } | null;
  decision: Decision | null;
};

export type RunStatus = {
  run_id: string;
  status: "queued" | "running" | "succeeded" | "fallback" | "error";
  steps: Array<{ step: string; status: string }>;
  recommendation_id: string | null;
  error: string | null;
};

export type DecisionInput = {
  recommendation_id: string;
  action: "confirm" | "override";
  final_outcome: Outcome;
  route_target: string | null;
  expected_claim_version: number;
  note?: string;
  override_category?: string;
  agent_at_fault?: string;
};

/** How the next request proves who is calling: an Entra token, or (npm run dev only) the development header. */
export type Credentials = { kind: "token"; token: () => Promise<string> } | { kind: "dev"; user: string };

/** Unset: the local API. "/": the same address the page came from (deployed, behind one load balancer). */
export function apiUrl(value: string | undefined = import.meta.env.VITE_API_URL): string {
  return (value || "http://localhost:8000").replace(/\/+$/, "");
}

export const API_URL: string = apiUrl();

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

const MESSAGES: Record<number, string> = {
  401: "Please sign in again.",
  403: "That claim is not available to you.",
  409: "This was already decided or changed. Reload.",
  412: "The claim changed since you opened it. Reload and review again.",
  422: "Some of what you entered is not valid.",
  429: "The system is busy drafting other claims. Try again in a moment.",
  503: "The service is temporarily unavailable. Try again.",
};

async function request<T>(creds: Credentials, path: string, init: { method?: string; body?: unknown; key?: string } = {}): Promise<T> {
  const headers: Record<string, string> = {};
  if (creds.kind === "dev") headers["X-Dev-User"] = creds.user;
  else headers["Authorization"] = `Bearer ${await creds.token()}`;
  if (init.body !== undefined) headers["Content-Type"] = "application/json";
  if (init.key) headers["Idempotency-Key"] = init.key;
  const response = await fetch(`${API_URL}${path}`, {
    method: init.method ?? "GET",
    headers,
    body: init.body === undefined ? undefined : JSON.stringify(init.body),
  });
  if (!response.ok) throw new ApiError(response.status, MESSAGES[response.status] ?? `Request failed: ${response.status}`);
  return response.json() as Promise<T>;
}

/** One key per user intent: a retry of the same click reuses it, so the server replays instead of repeating. */
export function newKey(): string {
  return `ui-${crypto.randomUUID()}`;
}

export const getMe = (c: Credentials) => request<{ user_id: string; roles: string[] }>(c, "/me");
export const listClaims = (c: Credentials) => request<ClaimListItem[]>(c, "/claims");
export const getClaim = (c: Credentials, id: string) => request<ClaimDetail>(c, `/claims/${id}`);
export const getRecommendation = (c: Credentials, id: string) => request<CurrentRecommendation>(c, `/claims/${id}/recommendation`);
export const getHistory = (c: Credentials, id: string) => request<Decision[]>(c, `/claims/${id}/history`);
export const startRun = (c: Credentials, id: string, asOf: string) =>
  request<{ run_id: string; status: string }>(c, `/claims/${id}/recommendation?as_of=${encodeURIComponent(asOf)}`, { method: "POST" });
export const getRun = (c: Credentials, runId: string) => request<RunStatus>(c, `/runs/${runId}`);
export const recordDecision = (c: Credentials, id: string, body: DecisionInput, key: string) =>
  request<{ new_claim_status: string; below_floor: boolean }>(c, `/claims/${id}/decision`, { method: "POST", body, key });
export const requestDocuments = (c: Credentials, id: string, types: string[], key: string) =>
  request<{ requests: Array<{ document_type: string; state: string }> }>(c, `/claims/${id}/document-requests`, { method: "POST", body: { document_types: types }, key });
export const listFlagged = (c: Credentials) => request<ClaimListItem[]>(c, "/siu/claims");
export const reviewQueue = (c: Credentials) => request<Array<{ claim_id: string; outcome: Outcome; partial: boolean }>>(c, "/review-queue");

/** Poll a run until it ends. 2 s apart, up to `maxMs`. */
export async function waitForRun(c: Credentials, runId: string, onTick: (r: RunStatus) => void, maxMs = 240000, everyMs = 2000): Promise<RunStatus> {
  const stop = Date.now() + maxMs;
  for (;;) {
    const run = await getRun(c, runId);
    onTick(run);
    if (run.status !== "queued" && run.status !== "running") return run;
    if (Date.now() > stop) throw new ApiError(503, "The draft is taking too long. Check again shortly.");
    await new Promise((resolve) => setTimeout(resolve, everyMs));
  }
}
