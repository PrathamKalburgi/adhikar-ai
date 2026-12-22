import type {
  AlertLogItem,
  AlertRunResponse,
  AlertsResponse,
  BackendCaseData,
  CasesResponse,
  DashboardResponse,
  HealthStatus,
  IngestionJob,
  IngestionResponse,
  JobsResponse,
  MockCasesResponse,
} from "./types";

const rawBase = process.env.NEXT_PUBLIC_API_URL || "http://127.0.0.1:8001";
export const API_BASE = rawBase.replace(/\/+$/, "");

export class ApiError extends Error {
  status: number;
  constructor(message: string, status: number) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

async function requestJson<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${API_BASE}${path}`, {
    ...init,
    cache: "no-store",
  });

  if (!res.ok) {
    let detail = `Request failed (${res.status})`;
    try {
      const payload = await res.json();
      if (typeof payload?.detail === "string") {
        detail = payload.detail;
      } else if (Array.isArray(payload?.detail)) {
        detail = payload.detail.map((e: { msg?: string }) => e.msg || "").filter(Boolean).join("; ") || detail;
      }
    } catch {
      // keep fallback detail
    }
    throw new ApiError(detail, res.status);
  }

  return res.json() as Promise<T>;
}

export function getPdfUrl(pdfPath: string | null): string | null {
  if (!pdfPath) return null;
  if (pdfPath.startsWith("http://") || pdfPath.startsWith("https://")) return pdfPath;
  return `${API_BASE}${pdfPath.startsWith("/") ? "" : "/"}${pdfPath}`;
}

export const getHealth = () => requestJson<HealthStatus>("/api/health");

export const listMockCases = () => requestJson<MockCasesResponse>("/api/mock-cis/cases");

export const listCases = () => requestJson<CasesResponse>("/api/cases");

export const deleteCase = (caseId: number) =>
  requestJson<{ message: string; case_id: number }>(`/api/cases/${caseId}`, {
    method: "DELETE",
  });

export const extractMockCase = (caseId: string, force = false) =>
  requestJson<IngestionResponse>(
    `/api/extract/${encodeURIComponent(caseId)}${force ? "?force=true" : ""}`,
    { method: "POST" }
  );

export async function uploadCasePdf(file: File): Promise<IngestionResponse> {
  const formData = new FormData();
  formData.append("file", file);
  return requestJson<IngestionResponse>("/api/cases/upload", {
    method: "POST",
    body: formData,
  });
}

export const getCaseReview = (caseId: string | number) =>
  requestJson<BackendCaseData>(`/api/review/${caseId}`);

export const listJobs = (limit = 10) =>
  requestJson<JobsResponse>(`/api/jobs?limit=${limit}`);

export const getJob = (jobId: string) =>
  requestJson<IngestionJob>(`/api/jobs/${encodeURIComponent(jobId)}`);

export const approveDirective = (directiveId: number, reviewerId = "reviewer") =>
  requestJson<{ message: string; directive_id: number; status: string }>(
    `/api/review/${directiveId}/approve`,
    {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ reviewer_id: reviewerId }),
    }
  );

export const editAndApproveDirective = (
  directiveId: number,
  correctedValue: {
    directive_text: string;
    responsible_entity: string;
    deadline: string | null;
    deadline_raw: string;
    appeal_flag: boolean;
  },
  reviewerId = "reviewer"
) =>
  requestJson<{ message: string; directive_id: number; status: string }>(
    `/api/review/${directiveId}/edit`,
    {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        reviewer_id: reviewerId,
        corrected_value: correctedValue,
      }),
    }
  );

export const rejectDirective = (
  directiveId: number,
  rejectionReason: string,
  reviewerId = "reviewer"
) =>
  requestJson<{ message: string; directive_id: number; status: string }>(
    `/api/review/${directiveId}/reject`,
    {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        reviewer_id: reviewerId,
        rejection_reason: rejectionReason,
      }),
    }
  );

export const resetDirective = (directiveId: number, reviewerId = "reviewer") =>
  requestJson<{ message: string; directive_id: number; status: string }>(
    `/api/review/${directiveId}/reset`,
    {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ reviewer_id: reviewerId }),
    }
  );

export interface DashboardQuery {
  search?: string;
  court?: string;
  department?: string;
  status?: string;
  urgency?: string;
  sort_by?: "days_left" | "case_number" | "confidence_score";
  sort_dir?: "asc" | "desc";
}

export function getDashboard(query: DashboardQuery = {}) {
  const params = new URLSearchParams();
  if (query.search?.trim()) params.set("search", query.search.trim());
  if (query.court && query.court !== "all") params.set("court", query.court);
  if (query.department && query.department !== "all") params.set("department", query.department);
  if (query.status && query.status !== "all") params.set("status", query.status);
  if (query.urgency && query.urgency !== "all") params.set("urgency", query.urgency);
  if (query.sort_by) params.set("sort_by", query.sort_by);
  if (query.sort_dir) params.set("sort_dir", query.sort_dir);
  const qs = params.toString();
  return requestJson<DashboardResponse>(`/api/dashboard${qs ? `?${qs}` : ""}`);
}

export const updateComplianceStatus = (
  directiveId: number,
  status: "verified" | "in_progress" | "complied" | "overdue",
  reviewerId = "compliance_officer"
) =>
  requestJson<{ message: string; directive_id: number; status: string }>(
    `/api/dashboard/${directiveId}/status`,
    {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ status, reviewer_id: reviewerId }),
    }
  );

export const getAlerts = () => requestJson<AlertsResponse>("/api/alerts");

export const runAlerts = () =>
  requestJson<AlertRunResponse>("/api/alerts/run", { method: "POST" });

export type { AlertLogItem };
