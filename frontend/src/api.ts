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

const API_URL = "http://127.0.0.1:8000";

async function apiRequest<T>(path: string, user: string): Promise<T> {
  const response = await fetch(`${API_URL}${path}`, {
    headers: { "X-Dev-User": user },
  });
  if (!response.ok) {
    throw new Error(`Request failed: ${response.status}`);
  }
  return response.json() as Promise<T>;
}

export function listClaims(user: string) {
  return apiRequest<ClaimListItem[]>("/claims", user);
}

export function getClaim(user: string, claimId: string) {
  return apiRequest<ClaimDetail>(`/claims/${claimId}`, user);
}
