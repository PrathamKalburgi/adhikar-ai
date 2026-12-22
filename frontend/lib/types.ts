export type ReviewStatus = "pending" | "verified" | "rejected";

export type ComplianceStatus =
  | "pending_review"
  | "verified"
  | "in_progress"
  | "complied"
  | "overdue"
  | "rejected";

export type UrgencyLevel =
  | "overdue"
  | "critical"
  | "upcoming"
  | "on_track"
  | "frozen"
  | "none";

export interface HealthStatus {
  status: "ok" | "degraded";
  database: "connected" | "unavailable";
  database_dialect: "sqlite" | "postgresql";
  gemini_configured: boolean;
  gemini_model: string;
  gemini_plan_model?: string;
  gemini_fallback_models?: string[];
  gemini_extraction_thinking_level?: string;
  gemini_plan_thinking_level?: string;
  email_configured: boolean;
}

export interface MockCaseItem {
  id: string;
  court: string;
  date: string;
  filename: string;
  page_count: number | null;
  imported: boolean;
  case_db_id: number | null;
  case_status: string | null;
}

export interface MockCasesResponse {
  total: number;
  cases: MockCaseItem[];
}

export interface CaseSummary {
  id: number;
  case_number: string;
  court_name: string | null;
  date_of_order: string | null;
  pdf_filename: string | null;
  pdf_url: string | null;
  page_count: number | null;
  source: string;
  status: string;
  total_directives: number;
  pending_count: number;
  verified_count: number;
  rejected_count: number;
  created_at: string | null;
}

export interface CasesResponse {
  total: number;
  cases: CaseSummary[];
}

export type GroundingStatus = "verified" | "relocated" | "ungrounded" | "skipped" | null;

export type JobStatus =
  | "queued"
  | "running"
  | "completed"
  | "completed_with_warnings"
  | "failed";

export type JobStage =
  | "queued"
  | "reading_pdf"
  | "extracting"
  | "normalizing"
  | "verifying_quotes"
  | "repairing"
  | "planning"
  | "saving"
  | "completed"
  | "failed";

export interface IngestionJob {
  id: string;
  source: string;
  source_ref: string | null;
  pdf_filename: string | null;
  pdf_sha256?: string | null;
  case_id: number | null;
  status: JobStatus;
  stage: JobStage;
  progress_pct: number;
  message: string | null;
  error_message: string | null;
  model_used: string | null;
  extraction_mode: string | null;
  directives_found: number;
  quotes_verified: number;
  quotes_relocated: number;
  quotes_ungrounded: number;
  fallback_plans?: number;
  repaired_directives?: number;
  warnings_count?: number;
  truncated: boolean;
  tokens_in: number;
  tokens_out: number;
  duration_seconds: number | null;
  created_at: string | null;
  updated_at: string | null;
  completed_at: string | null;
}

export interface JobsResponse {
  total: number;
  jobs: IngestionJob[];
}

export interface IngestionResponse {
  message: string;
  job_id?: string;
  case_id?: number;
  case_number?: string;
  status: "queued" | "completed" | "already_exists" | "already_queued";
  stage?: JobStage;
  progress_pct?: number;
  model_used?: string | null;
  directives_count?: number;
  pdf_filename?: string | null;
  page_count?: number | null;
}

export interface BackendActionPlan {
  status: string;
  action: string | null;
  department: string | null;
  timeline_days: number | null;
  nature: string | null;
  appeal_consideration: string | null;
  compliance_steps: string[];
  generation_source: string;
  model_used?: string | null;
  tokens_in?: number;
  tokens_out?: number;
  generation_time_seconds: number;
}

export interface ReviewLogEntry {
  id: number;
  directive_id: number;
  reviewer_id: string;
  action: string;
  original_value: Record<string, unknown>;
  corrected_value: Record<string, unknown> | null;
  rejection_reason: string | null;
  timestamp: string | null;
}

export interface BackendDirective {
  id: number;
  directive_code: string;
  directive_text: string;
  responsible_entity: string | null;
  responsible_entity_raw: string | null;
  responsible_entities?: string[] | null;
  directive_kind?: string | null;
  deadline: string | null;
  deadline_raw: string | null;
  deadline_anchor?: string | null;
  appeal_flag: boolean;
  ambiguity_flag: boolean;
  ambiguity_reason: string | null;
  directive_confidence_score: number | null;
  source_page: number | null;
  source_quote: string | null;
  grounding_status: GroundingStatus;
  grounding_note: string | null;
  status: ReviewStatus;
  confidence_fields: Record<string, number>;
  action_plan: BackendActionPlan | null;
  review_logs: ReviewLogEntry[];
}

export interface BackendCaseData {
  case_id: number;
  case_number: string;
  court_name: string | null;
  date_of_order: string | null;
  pdf_filename: string | null;
  pdf_url: string | null;
  page_count: number | null;
  truncated?: boolean;
  source: string;
  status: string;
  total: number;
  reviewed: number;
  verified: number;
  rejected: number;
  pending: number;
  directives: BackendDirective[];
}

export interface DirectiveEditState {
  status: ReviewStatus;
  edited: boolean;
  directive_text: string;
  responsible_entity: string;
  deadline: string;
  deadline_raw: string;
  appeal_flag: boolean;
}

export interface DashboardRow {
  id: number;
  directive_code: string;
  case_id: number;
  case_number: string;
  court: string;
  directive_summary: string;
  directive_text: string;
  department: string | null;
  deadline: string | null;
  deadline_raw: string | null;
  days_left: number | null;
  days_left_label: string;
  urgency: UrgencyLevel;
  status: ComplianceStatus;
  effective_status: ComplianceStatus;
  appeal_flag: boolean;
  confidence_score: number | null;
  source_page: number | null;
  action_summary: string | null;
  nature: string | null;
}

export interface DashboardSummary {
  total: number;
  overdue: number;
  critical: number;
  upcoming: number;
  frozen: number;
  complied: number;
  compliance_rate: number;
  pending_review_cases: number;
  next_pending_case_id: number | null;
}

export interface DashboardResponse {
  total: number;
  directives: DashboardRow[];
  facets: {
    courts: string[];
    departments: string[];
  };
  summary: DashboardSummary;
}

export interface AlertLogItem {
  id: number;
  directive_id: number;
  directive_code: string | null;
  case_id: number | null;
  case_number: string | null;
  department: string | null;
  officer_email: string | null;
  deadline: string | null;
  sent_at: string | null;
  status: string;
}

export interface AlertsResponse {
  total: number;
  alerts: AlertLogItem[];
}

export interface AlertRunResponse {
  message: string;
  alerts_sent: number;
  alerts_simulated: number;
  alerts_failed: number;
  skipped_already_sent: number;
  targets_found: number;
  window_days: number;
}
