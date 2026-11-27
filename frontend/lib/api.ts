import { currentToken, useAuth } from "./auth-store";
import type {
  CausalGraph,
  EvidencePlan,
  EvidenceRequestRecord,
  FailureMap,
  FileLines,
  Incident,
  IncidentDetail,
  Investigation,
  LogEvent,
  Page,
  ReplayResult,
  StressResult,
  Study,
  TokenResponse,
  UploadedFile,
  UploadResult,
  User,
  Workspace,
  WorkspaceReliability,
} from "./types";

export const API_BASE = process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://localhost:8000";

export class ApiError extends Error {
  constructor(
    public status: number,
    public code: string,
    message: string,
    public requestId?: string,
  ) {
    super(message);
  }
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  const token = currentToken();
  if (token) headers.set("Authorization", `Bearer ${token}`);
  if (init.body && !(init.body instanceof FormData)) headers.set("Content-Type", "application/json");

  let res: Response;
  try {
    res = await fetch(`${API_BASE}${path}`, { ...init, headers });
  } catch {
    throw new ApiError(0, "network_error", `Cannot reach the FailTrace API at ${API_BASE}`);
  }
  if (res.status === 204) return undefined as T;
  const body = await res.json().catch(() => null);
  if (!res.ok) {
    if (res.status === 401) useAuth.getState().clear();
    const err = body?.error;
    // Validation errors carry per-field details; surface the first one so users can act on it.
    const detail: { loc?: string[]; msg?: string } | undefined = err?.details?.[0];
    const field = detail?.loc?.filter((p) => p !== "body").join(".");
    const message = detail?.msg ? `${field ? `${field}: ` : ""}${detail.msg}` : (err?.message ?? res.statusText);
    throw new ApiError(res.status, err?.code ?? "http_error", message, err?.request_id);
  }
  return body as T;
}

const json = (data: unknown) => JSON.stringify(data);

/** Resolve "nothing yet" responses (404, or 409 where a prerequisite is missing) to null. */
async function orNull<T>(p: Promise<T>, statuses: number[] = [404]): Promise<T | null> {
  try {
    return await p;
  } catch (e) {
    if (e instanceof ApiError && statuses.includes(e.status)) return null;
    throw e;
  }
}

/** Authenticated download of a non-JSON resource (e.g. GraphML) as a Blob. */
async function requestBlob(path: string): Promise<Blob> {
  const token = currentToken();
  const res = await fetch(`${API_BASE}${path}`, { headers: token ? { Authorization: `Bearer ${token}` } : {} });
  if (!res.ok) {
    const body = await res.json().catch(() => null);
    throw new ApiError(res.status, body?.error?.code ?? "http_error", body?.error?.message ?? res.statusText);
  }
  return res.blob();
}

export function saveBlob(blob: Blob, filename: string) {
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  a.click();
  URL.revokeObjectURL(url);
}

export const api = {
  register: (email: string, password: string) =>
    request<TokenResponse>("/api/v1/auth/register", { method: "POST", body: json({ email, password }) }),
  login: (email: string, password: string) =>
    request<TokenResponse>("/api/v1/auth/login", { method: "POST", body: json({ email, password }) }),
  me: () => request<User>("/api/v1/auth/me"),

  workspaces: () => request<Workspace[]>("/api/v1/workspaces"),
  workspaceReliability: (workspaceId: string) =>
    request<WorkspaceReliability>(`/api/v1/workspaces/${workspaceId}/reliability`),
  setRiskTarget: (workspaceId: string, riskTarget: number) =>
    request<WorkspaceReliability>(`/api/v1/workspaces/${workspaceId}/settings`, {
      method: "PATCH",
      body: json({ reliability_risk_target: riskTarget }),
    }),

  incidents: (workspaceId: string, limit = 50, offset = 0) =>
    request<Page<Incident>>(
      `/api/v1/incidents?${new URLSearchParams({ workspace_id: workspaceId, limit: `${limit}`, offset: `${offset}` })}`,
    ),
  incident: (id: string) => request<IncidentDetail>(`/api/v1/incidents/${id}`),
  createIncident: (workspaceId: string, title: string, description?: string) =>
    request<Incident>("/api/v1/incidents", {
      method: "POST",
      body: json({ workspace_id: workspaceId, title, description: description || null }),
    }),
  deleteIncident: (id: string) => request<void>(`/api/v1/incidents/${id}`, { method: "DELETE" }),

  uploadFile: (incidentId: string, file: File) => {
    const form = new FormData();
    form.append("file", file);
    return request<UploadResult>(`/api/v1/incidents/${incidentId}/files`, { method: "POST", body: form });
  },
  files: (incidentId: string) => request<UploadedFile[]>(`/api/v1/incidents/${incidentId}/files`),
  fileLines: (incidentId: string, fileId: string, start: number, end: number) =>
    request<FileLines>(
      `/api/v1/incidents/${incidentId}/files/${fileId}/lines?${new URLSearchParams({ start: `${start}`, end: `${end}` })}`,
    ),
  investigate: (incidentId: string) =>
    request<Investigation>(`/api/v1/incidents/${incidentId}/investigate`, {
      method: "POST",
      headers: { "Idempotency-Key": crypto.randomUUID() },
    }),
  latestInvestigation: async (incidentId: string): Promise<Investigation | null> => {
    try {
      return await request<Investigation>(`/api/v1/incidents/${incidentId}/investigation`);
    } catch (e) {
      if (e instanceof ApiError && e.status === 404) return null;
      throw e;
    }
  },
  startReplay: (incidentId: string) =>
    request<Study<ReplayResult>>(`/api/v1/incidents/${incidentId}/replay`, { method: "POST" }),
  latestReplay: (incidentId: string) => orNull(request<Study<ReplayResult>>(`/api/v1/incidents/${incidentId}/replay`)),
  startStress: (incidentId: string, extended = false) =>
    request<Study<StressResult>>(`/api/v1/incidents/${incidentId}/stress?extended=${extended}`, { method: "POST" }),
  latestStress: (incidentId: string) => orNull(request<Study<StressResult>>(`/api/v1/incidents/${incidentId}/stress`)),
  evidencePlan: (incidentId: string) => orNull(request<EvidencePlan>(`/api/v1/incidents/${incidentId}/evidence-plan`), [404, 409]),
  requestEvidence: (incidentId: string, artifact: string) =>
    request<EvidenceRequestRecord>(`/api/v1/incidents/${incidentId}/evidence-requests`, {
      method: "POST",
      body: json({ artifact }),
    }),
  updateEvidenceRequest: (incidentId: string, requestId: string, status: "answered" | "declined") =>
    request<EvidenceRequestRecord>(`/api/v1/incidents/${incidentId}/evidence-requests/${requestId}`, {
      method: "PATCH",
      body: json({ status }),
    }),
  failureMap: (incidentId: string) => request<FailureMap>(`/api/v1/incidents/${incidentId}/failure-map`),
  graph: (incidentId: string) => request<CausalGraph>(`/api/v1/incidents/${incidentId}/graph`),
  graphml: (incidentId: string) => requestBlob(`/api/v1/incidents/${incidentId}/graph.graphml`),
  events: (incidentId: string, params: { severity?: string; q?: string; limit?: number; offset?: number }) => {
    const qs = new URLSearchParams();
    if (params.severity) qs.set("severity", params.severity);
    if (params.q) qs.set("q", params.q);
    qs.set("limit", `${params.limit ?? 500}`);
    qs.set("offset", `${params.offset ?? 0}`);
    return request<Page<LogEvent>>(`/api/v1/incidents/${incidentId}/events?${qs}`);
  },
};
