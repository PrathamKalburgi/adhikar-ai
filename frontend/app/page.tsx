"use client";

import { useState, useEffect, useCallback, useRef } from "react";
import { useRouter } from "next/navigation";
import Link from "next/link";
import {
  UploadCloud,
  Loader2,
  AlertCircle,
  CheckCircle2,
  AlertTriangle,
  XCircle,
} from "lucide-react";
import clsx from "clsx";

import Navbar from "@/components/Navbar";
import {
  extractMockCase,
  getHealth,
  getJob,
  listCases,
  listJobs,
  listMockCases,
  uploadCasePdf,
} from "@/lib/api";
import type {
  CaseSummary,
  HealthStatus,
  IngestionJob,
  JobStage,
  JobStatus,
  MockCaseItem,
} from "@/lib/types";
import { formatShortDate, getCaseStatusConfig } from "@/lib/ui-config";

const MAX_CLIENT_UPLOAD_MB = 25;

const PIPELINE_STEPS: { key: JobStage; label: string }[] = [
  { key: "queued", label: "Queued" },
  { key: "reading_pdf", label: "Reading PDF" },
  { key: "extracting", label: "Extracting" },
  { key: "normalizing", label: "Normalizing" },
  { key: "verifying_quotes", label: "Checking quotes" },
  { key: "repairing", label: "Repairing" },
  { key: "planning", label: "Action plans" },
  { key: "saving", label: "Saving" },
  { key: "completed", label: "Ready" },
];

function isJobComplete(status: JobStatus): boolean {
  return status === "completed" || status === "completed_with_warnings";
}

function stageIndex(stage: JobStage): number {
  const idx = PIPELINE_STEPS.findIndex((s) => s.key === stage);
  return idx === -1 ? 0 : idx;
}

export default function Home() {
  const router = useRouter();

  const [mockCases, setMockCases] = useState<MockCaseItem[]>([]);
  const [recentCases, setRecentCases] = useState<CaseSummary[]>([]);
  const [health, setHealth] = useState<HealthStatus | null>(null);
  const [loading, setLoading] = useState(true);

  const [activeJob, setActiveJob] = useState<IngestionJob | null>(null);
  const [processingId, setProcessingId] = useState<string | null>(null);
  const [uploading, setUploading] = useState(false);
  const [dragActive, setDragActive] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const pollTimerRef = useRef<number | null>(null);

  const stopPolling = useCallback(() => {
    if (pollTimerRef.current !== null) {
      window.clearInterval(pollTimerRef.current);
      pollTimerRef.current = null;
    }
  }, []);

  const loadWorkspace = useCallback(async () => {
    setLoading(true);
    try {
      const [healthData, mockData, casesData, jobsData] = await Promise.all([
        getHealth().catch(() => null),
        listMockCases(),
        listCases().catch(() => ({ total: 0, cases: [] })),
        listJobs(5).catch(() => ({ total: 0, jobs: [] })),
      ]);
      setHealth(healthData);
      setMockCases(mockData.cases);
      setRecentCases(casesData.cases.slice(0, 5));
      const inFlight = jobsData.jobs.find((j) => j.status === "queued" || j.status === "running");
      if (inFlight) setActiveJob(inFlight);
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not connect to the AdhikarAI API.");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadWorkspace();
    return () => stopPolling();
  }, [loadWorkspace, stopPolling]);

  useEffect(() => {
    if (!activeJob) return;
    if (isJobComplete(activeJob.status) || activeJob.status === "failed") {
      stopPolling();
      setUploading(false);
      setProcessingId(null);
      return;
    }

    stopPolling();
    pollTimerRef.current = window.setInterval(async () => {
      try {
        const updated = await getJob(activeJob.id);
        setActiveJob(updated);
        if (isJobComplete(updated.status)) {
          stopPolling();
          setUploading(false);
          setProcessingId(null);
          await loadWorkspace();
        } else if (updated.status === "failed") {
          stopPolling();
          setUploading(false);
          setProcessingId(null);
          setError(updated.error_message || "The extraction pipeline failed.");
        }
      } catch (err) {
        stopPolling();
        setUploading(false);
        setProcessingId(null);
        setError(err instanceof Error ? err.message : "Lost connection while checking job progress.");
      }
    }, 750);

    return () => stopPolling();
  }, [activeJob, stopPolling, loadWorkspace]);

  const handleExtractMockCase = async (item: MockCaseItem) => {
    if (item.imported && item.case_db_id) {
      router.push(`/review/${item.case_db_id}`);
      return;
    }

    setProcessingId(item.id);
    setError(null);
    try {
      const result = await extractMockCase(item.id);
      if (result.status === "already_exists" && result.case_id) {
        router.push(`/review/${result.case_id}`);
        return;
      }
      if (result.status === "already_queued" && result.job_id) {
        setActiveJob(await getJob(result.job_id));
        setProcessingId(null);
        return;
      }
      if (result.job_id) {
        setActiveJob(await getJob(result.job_id));
      } else if (result.case_id) {
        router.push(`/review/${result.case_id}`);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not queue extraction for this order.");
      setProcessingId(null);
    }
  };

  const processFile = async (file: File) => {
    if (!file.name.toLowerCase().endsWith(".pdf")) {
      setError("Only PDF files are supported.");
      return;
    }
    if (file.size > MAX_CLIENT_UPLOAD_MB * 1024 * 1024) {
      setError(`This PDF exceeds the ${MAX_CLIENT_UPLOAD_MB} MB limit.`);
      return;
    }

    setUploading(true);
    setError(null);
    try {
      const result = await uploadCasePdf(file);
      if (result.status === "already_exists" && result.case_id) {
        router.push(`/review/${result.case_id}`);
        return;
      }
      if (result.status === "already_queued" && result.job_id) {
        setActiveJob(await getJob(result.job_id));
        setUploading(false);
        return;
      }
      if (result.job_id) {
        setActiveJob(await getJob(result.job_id));
      } else if (result.case_id) {
        router.push(`/review/${result.case_id}`);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Upload failed. Check that the file is a valid PDF.");
      setUploading(false);
    }
  };

  const handleFileChange = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (file) await processFile(file);
    e.target.value = "";
  };

  const handleDrop = async (e: React.DragEvent<HTMLDivElement>) => {
    e.preventDefault();
    e.stopPropagation();
    setDragActive(false);
    if (isBusy) return;
    const file = e.dataTransfer.files?.[0];
    if (file) await processFile(file);
  };

  const jobRunning = activeJob?.status === "queued" || activeJob?.status === "running";
  const isBusy = uploading || processingId !== null || Boolean(jobRunning);

  return (
    <div className="min-h-screen bg-bg-primary text-ink-primary flex flex-col">
      <Navbar />

      <main className="flex-1 w-full max-w-[1160px] mx-auto px-5 sm:px-7 py-10 space-y-12">
        {/* Direct task header — no marketing hero chrome */}
        <section className="flex flex-col sm:flex-row sm:items-end justify-between gap-4 border-b border-bg-border pb-7">
          <div className="space-y-2 max-w-2xl">
            <h1 className="text-[28px] sm:text-[32px] font-semibold tracking-[-0.025em] leading-[1.15] text-ink-primary">
              Ingest a court judgment
            </h1>
            <p className="text-[15px] text-ink-secondary leading-relaxed">
              Upload a judgment PDF or select a High Court CIS order. Extracted directives wait in
              human review before appearing on the dashboard or sending alerts.
            </p>
          </div>
          {health && (
            <div className="inline-flex items-center gap-2 text-[13px] text-ink-secondary tabular-nums flex-shrink-0">
              <span
                aria-hidden="true"
                className={clsx(
                  "w-1.5 h-1.5 rounded-full",
                  health.database === "connected" ? "bg-verdict-green" : "bg-verdict-red"
                )}
              />
              <span>{health.gemini_model}</span>
              <span className="text-ink-muted">·</span>
              <span>{health.database_dialect === "postgresql" ? "PostgreSQL" : "SQLite"}</span>
            </div>
          )}
        </section>

        {/* Configuration notice (only shown when missing key) */}
        {health && !health.gemini_configured && (
          <div className="border-l-2 border-amber-glow pl-4 py-1 flex items-start gap-3 text-[14px] text-ink-secondary">
            <AlertTriangle size={16} className="text-amber-glow flex-shrink-0 mt-0.5" />
            <div>
              <span className="text-ink-primary font-medium">API key not configured.</span> Add{" "}
              <code className="font-mono text-[13px] text-ink-primary">GEMINI_API_KEY</code> to{" "}
              <code className="font-mono text-[13px] text-ink-primary">backend/.env</code> to run
              new extractions. Existing cases remain available in Review and Dashboard.
            </div>
          </div>
        )}

        {error && (
          <div
            role="alert"
            className="border-l-2 border-verdict-red pl-4 py-1 flex items-start gap-2.5 text-[14px] text-verdict-red animate-fade-in"
          >
            <AlertCircle size={16} className="flex-shrink-0 mt-0.5" />
            <span>{error}</span>
          </div>
        )}

        {/* Live pipeline run strip */}
        {activeJob && (
          <section
            aria-live="polite"
            className="bg-bg-surface border border-bg-border-light rounded-xl p-5 sm:p-6 space-y-5 animate-fade-in"
          >
            <div className="flex flex-wrap items-start justify-between gap-4">
              <div className="flex items-start gap-3 min-w-0">
                {activeJob.status === "completed" ? (
                  <CheckCircle2 size={18} className="text-verdict-green flex-shrink-0 mt-0.5" />
                ) : activeJob.status === "completed_with_warnings" ? (
                  <AlertTriangle size={18} className="text-amber-glow flex-shrink-0 mt-0.5" />
                ) : activeJob.status === "failed" ? (
                  <XCircle size={18} className="text-verdict-red flex-shrink-0 mt-0.5" />
                ) : (
                  <Loader2 size={18} className="text-amber-glow animate-spin flex-shrink-0 mt-0.5" />
                )}
                <div className="min-w-0 space-y-0.5">
                  <div className="flex items-baseline gap-2.5 flex-wrap">
                    <h2 className="text-[16px] font-semibold text-ink-primary truncate">
                      {activeJob.source_ref || activeJob.pdf_filename || "Judgment run"}
                    </h2>
                    <span className="text-[13px] text-ink-muted tabular-nums">
                      {activeJob.model_used || health?.gemini_model || "gemini-helium"}
                      {activeJob.extraction_mode === "native_pdf" ? " · scanned vision" : ""}
                    </span>
                  </div>
                  <p className="text-[14px] text-ink-secondary">
                    {activeJob.message || "Processing order..."}
                  </p>
                </div>
              </div>

              <div className="flex items-center gap-3 flex-shrink-0">
                <span className="text-[14px] font-medium tabular-nums text-ink-primary">
                  {activeJob.progress_pct}%
                </span>
                {isJobComplete(activeJob.status) && activeJob.case_id && (
                  <Link href={`/review/${activeJob.case_id}`} className="ts-button ts-button-verify">
                    Open review
                  </Link>
                )}
                {(isJobComplete(activeJob.status) || activeJob.status === "failed") && (
                  <button
                    type="button"
                    onClick={() => setActiveJob(null)}
                    className="ts-button-secondary"
                  >
                    Dismiss
                  </button>
                )}
              </div>
            </div>

            <div className="space-y-3">
              <div className="h-[3px] bg-bg-elevated rounded-full overflow-hidden">
                <div
                  className="h-full rounded-full transition-[width] duration-300 ease-out"
                  style={{
                    width: `${activeJob.progress_pct}%`,
                    backgroundColor:
                      activeJob.status === "failed"
                        ? "#f27474"
                        : activeJob.status === "completed"
                          ? "#2dd4bf"
                          : "#e89d24",
                  }}
                />
              </div>

              <ol className="flex flex-wrap items-center gap-x-5 gap-y-1.5 text-[12px]">
                {PIPELINE_STEPS.map((step, idx) => {
                  const currentIdx = stageIndex(activeJob.stage);
                  const complete = isJobComplete(activeJob.status);
                  const done =
                    complete ||
                    (activeJob.status !== "failed" && idx < currentIdx);
                  const active =
                    !complete &&
                    activeJob.status !== "failed" &&
                    idx === currentIdx;
                  return (
                    <li
                      key={step.key}
                      className={clsx(
                        "inline-flex items-center gap-1.5",
                        done
                          ? "text-verdict-green"
                          : active
                            ? "text-ink-primary font-medium"
                            : "text-ink-muted"
                      )}
                    >
                      <span
                        aria-hidden="true"
                        className={clsx(
                          "w-1.5 h-1.5 rounded-full",
                          done
                            ? "bg-verdict-green"
                            : active
                              ? "bg-amber-glow"
                              : "bg-ink-dim"
                        )}
                      />
                      {step.label}
                    </li>
                  );
                })}
              </ol>
            </div>

            {isJobComplete(activeJob.status) && (
              <div className="flex flex-wrap items-center gap-x-6 gap-y-1 pt-3 border-t border-bg-border text-[13px] text-ink-secondary tabular-nums">
                <span>
                  <strong className="text-ink-primary font-medium">{activeJob.directives_found}</strong>{" "}
                  directives extracted
                </span>
                <span>
                  <strong className="text-verdict-green font-medium">{activeJob.quotes_verified}</strong>{" "}
                  verified in PDF
                </span>
                {activeJob.quotes_relocated > 0 && (
                  <span>
                    <strong className="text-verdict-blue font-medium">{activeJob.quotes_relocated}</strong>{" "}
                    page corrected
                  </span>
                )}
                {activeJob.quotes_ungrounded > 0 && (
                  <span>
                    <strong className="text-verdict-red font-medium">{activeJob.quotes_ungrounded}</strong>{" "}
                    ungrounded
                  </span>
                )}
                {(activeJob.repaired_directives ?? 0) > 0 && (
                  <span>
                    <strong className="text-verdict-blue font-medium">
                      {activeJob.repaired_directives}
                    </strong>{" "}
                    repaired
                  </span>
                )}
                {(activeJob.fallback_plans ?? 0) > 0 && (
                  <span>
                    <strong className="text-amber-glow font-medium">
                      {activeJob.fallback_plans}
                    </strong>{" "}
                    fallback plans
                  </span>
                )}
                {(activeJob.warnings_count ?? 0) > 0 && (
                  <span>
                    <strong className="text-amber-glow font-medium">
                      {activeJob.warnings_count}
                    </strong>{" "}
                    warnings
                  </span>
                )}
                {activeJob.truncated && (
                  <span className="text-amber-glow">Truncated PDF</span>
                )}
                <span className="text-ink-muted">
                  {activeJob.tokens_in.toLocaleString()} in / {activeJob.tokens_out.toLocaleString()} out tokens
                  {activeJob.duration_seconds !== null ? ` · ${activeJob.duration_seconds}s` : ""}
                </span>
              </div>
            )}
          </section>
        )}

        {/* Primary two-column worktop */}
        <div className="grid lg:grid-cols-12 gap-10 lg:gap-12 items-start">
          {/* Left: PDF Upload surface */}
          <section className="lg:col-span-5 space-y-4">
            <h2 className="text-[16px] font-semibold text-ink-primary">Upload judgment PDF</h2>
            <div
              onDragOver={(e) => {
                e.preventDefault();
                setDragActive(true);
              }}
              onDragLeave={() => setDragActive(false)}
              onDrop={handleDrop}
              className={clsx(
                "rounded-xl border border-dashed p-8 transition-colors space-y-5 bg-bg-surface",
                dragActive ? "border-amber-glow bg-amber-subtle" : "border-bg-border-light"
              )}
            >
              <UploadCloud
                size={24}
                strokeWidth={1.6}
                className={dragActive ? "text-amber-glow" : "text-ink-secondary"}
              />
              <div className="space-y-1.5">
                <p className="text-[15px] font-medium text-ink-primary">
                  Drop a court order here, or choose a file
                </p>
                <p className="text-[13px] text-ink-secondary leading-relaxed">
                  Supports digital text and scanned PDFs up to {MAX_CLIENT_UPLOAD_MB} MB. Long
                  judgments up to 120 pages are processed in one pass.
                </p>
              </div>
              <label
                className={clsx(
                  "ts-button",
                  isBusy && "opacity-45 pointer-events-none"
                )}
              >
                {uploading && <Loader2 size={14} className="animate-spin" />}
                <span>{uploading ? "Uploading PDF..." : "Choose PDF file"}</span>
                <input
                  type="file"
                  accept=".pdf,application/pdf"
                  className="hidden"
                  onChange={handleFileChange}
                  disabled={isBusy}
                />
              </label>
            </div>
          </section>

          {/* Right: Mock High Court CIS index */}
          <section className="lg:col-span-7 space-y-4">
            <div className="flex items-baseline justify-between gap-4">
              <h2 className="text-[16px] font-semibold text-ink-primary">
                High Court CIS queue (sample orders)
              </h2>
              <span className="text-[13px] text-ink-muted tabular-nums">
                {mockCases.length} orders
              </span>
            </div>

            {loading ? (
              <div className="border-t border-bg-border py-12 flex items-center justify-center gap-2 text-[13px] text-ink-secondary">
                <Loader2 size={15} className="animate-spin text-amber-glow" />
                Loading sample court orders...
              </div>
            ) : mockCases.length === 0 ? (
              <div className="border-t border-bg-border py-12 text-[14px] text-ink-muted">
                No PDF files found in <code className="font-mono">backend/mock_pdfs</code>.
              </div>
            ) : (
              <div className="border-t border-bg-border divide-y divide-bg-border">
                {mockCases.map((item) => {
                  const isProcessing = processingId === item.id;
                  return (
                    <div
                      key={item.id}
                      className="py-4 flex flex-wrap sm:flex-nowrap items-center justify-between gap-4"
                    >
                      <div className="min-w-0 space-y-1">
                        <div className="flex items-center gap-3 flex-wrap">
                          <span className="font-mono text-[14px] font-medium text-ink-primary">
                            {item.id}
                          </span>
                          {item.imported && (
                            <span className="inline-flex items-center gap-1.5 text-[12px] text-verdict-green">
                              <span className="w-1.5 h-1.5 rounded-full bg-verdict-green" />
                              Imported
                            </span>
                          )}
                        </div>
                        <div className="text-[13px] text-ink-secondary tabular-nums">
                          {item.court} · {formatShortDate(item.date)}
                          {item.page_count ? ` · ${item.page_count} pages` : ""}
                        </div>
                      </div>

                      <button
                        type="button"
                        onClick={() => handleExtractMockCase(item)}
                        disabled={isBusy && !item.imported}
                        className="ts-button-secondary flex-shrink-0 hover:border-amber-muted hover:text-amber-glow"
                      >
                        {isProcessing ? (
                          <>
                            <Loader2 size={14} className="animate-spin" />
                            Starting...
                          </>
                        ) : item.imported ? (
                          "Open review"
                        ) : (
                          "Extract order"
                        )}
                      </button>
                    </div>
                  );
                })}
              </div>
            )}
          </section>
        </div>

        {/* Recent cases directory */}
        {recentCases.length > 0 && (
          <section className="space-y-4 pt-2">
            <div className="flex items-baseline justify-between gap-4">
              <h2 className="text-[16px] font-semibold text-ink-primary">Recent cases</h2>
              <Link href="/cases" className="text-[13px] text-amber-glow hover:underline">
                View all cases
              </Link>
            </div>
            <div className="border-t border-bg-border divide-y divide-bg-border">
              {recentCases.map((c) => {
                const status = getCaseStatusConfig(c.status);
                return (
                  <Link
                    key={c.id}
                    href={`/review/${c.id}`}
                    className="py-3.5 flex flex-wrap items-center justify-between gap-4 hover:bg-bg-surface/70 px-2 -mx-2 rounded-lg transition-colors"
                  >
                    <div className="flex items-baseline gap-4 min-w-0 flex-wrap">
                      <span className="font-mono text-[13px] font-medium text-ink-primary w-[140px] flex-shrink-0">
                        {c.case_number}
                      </span>
                      <span className="text-[13px] text-ink-secondary truncate">
                        {c.court_name || "Unknown court"}
                      </span>
                    </div>
                    <div className="flex items-center gap-6 text-[13px] tabular-nums flex-shrink-0">
                      <span className="text-ink-muted">
                        {c.verified_count} of {c.total_directives} verified
                      </span>
                      <span className={clsx("inline-flex items-center gap-1.5 w-[125px] justify-end", status.text)}>
                        <span
                          aria-hidden="true"
                          className="w-1.5 h-1.5 rounded-full"
                          style={{ backgroundColor: status.dot }}
                        />
                        {status.label}
                      </span>
                    </div>
                  </Link>
                );
              })}
            </div>
          </section>
        )}
      </main>
    </div>
  );
}
