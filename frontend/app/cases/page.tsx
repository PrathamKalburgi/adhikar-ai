"use client";

import { useState, useEffect, useCallback, useMemo } from "react";
import Link from "next/link";
import { Loader2, AlertCircle, Search } from "lucide-react";
import clsx from "clsx";

import Navbar from "@/components/Navbar";
import { deleteCase, listCases } from "@/lib/api";
import type { CaseSummary } from "@/lib/types";
import { formatShortDate, getCaseStatusConfig } from "@/lib/ui-config";

export default function CasesPage() {
  const [cases, setCases] = useState<CaseSummary[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [search, setSearch] = useState("");
  const [statusFilter, setStatusFilter] = useState("all");
  const [deletingId, setDeletingId] = useState<number | null>(null);
  const [confirmId, setConfirmId] = useState<number | null>(null);

  const loadCases = useCallback(async () => {
    setLoading(true);
    try {
      const data = await listCases();
      setCases(data.cases);
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not load ingested cases.");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadCases();
  }, [loadCases]);

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    return cases.filter((c) => {
      if (statusFilter !== "all" && c.status !== statusFilter) return false;
      if (!q) return true;
      return (
        c.case_number.toLowerCase().includes(q) ||
        (c.court_name || "").toLowerCase().includes(q) ||
        (c.pdf_filename || "").toLowerCase().includes(q)
      );
    });
  }, [cases, search, statusFilter]);

  const totals = useMemo(() => {
    const directives = filtered.reduce((sum, c) => sum + c.total_directives, 0);
    const verified = filtered.reduce((sum, c) => sum + c.verified_count, 0);
    const pending = filtered.reduce((sum, c) => sum + c.pending_count, 0);
    return { directives, verified, pending };
  }, [filtered]);

  async function handleDelete(caseId: number) {
    setDeletingId(caseId);
    setError(null);
    try {
      await deleteCase(caseId);
      setCases((prev) => prev.filter((c) => c.id !== caseId));
      setConfirmId(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not delete this case.");
    } finally {
      setDeletingId(null);
    }
  }

  return (
    <div className="min-h-screen bg-bg-primary text-ink-primary flex flex-col">
      <Navbar />

      <main className="flex-1 w-full max-w-[1160px] mx-auto px-5 sm:px-7 py-10 space-y-7">
        <div className="flex flex-wrap items-end justify-between gap-4 border-b border-bg-border pb-6">
          <div className="space-y-1.5">
            <h1 className="text-[28px] font-semibold tracking-[-0.025em] leading-tight text-ink-primary">
              Cases
            </h1>
            <p className="text-[14px] text-ink-secondary tabular-nums">
              Showing {filtered.length} of {cases.length} cases · {totals.verified} verified,{" "}
              {totals.pending} pending out of {totals.directives} directives
            </p>
          </div>
          <Link href="/" className="ts-button">
            Ingest new case
          </Link>
        </div>

        {/* Shared controls in one row */}
        <div className="flex flex-wrap items-center gap-3">
          <div className="relative flex-1 min-w-[220px] max-w-sm">
            <Search size={14} className="absolute left-3 top-1/2 -translate-y-1/2 text-ink-muted" />
            <input
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Search case number, court, or filename"
              className="field-control w-full h-9 pl-9 pr-3 placeholder:text-ink-muted"
            />
          </div>
          <select
            value={statusFilter}
            onChange={(e) => setStatusFilter(e.target.value)}
            aria-label="Filter cases by status"
            className="field-control h-9"
          >
            <option value="all">All statuses</option>
            <option value="pending_review">Pending review</option>
            <option value="partially_reviewed">In review</option>
            <option value="verified">Verified</option>
            <option value="rejected">All rejected</option>
          </select>
          {(search || statusFilter !== "all") && (
            <button
              type="button"
              onClick={() => {
                setSearch("");
                setStatusFilter("all");
              }}
              className="text-[13px] text-amber-glow hover:underline px-1"
            >
              Clear filters
            </button>
          )}
        </div>

        {error && (
          <div role="alert" className="border-l-2 border-verdict-red pl-4 py-1 flex items-center gap-2 text-[14px] text-verdict-red">
            <AlertCircle size={15} />
            <span>{error}</span>
          </div>
        )}

        {loading ? (
          <div className="py-16 flex items-center justify-center gap-2.5 text-[14px] text-ink-secondary">
            <Loader2 size={16} className="animate-spin text-amber-glow" />
            Loading cases...
          </div>
        ) : filtered.length === 0 ? (
          <div className="border-t border-bg-border py-16 text-center space-y-3">
            <p className="text-[15px] text-ink-primary font-medium">
              {cases.length === 0 ? "No cases ingested yet" : "No cases match these filters"}
            </p>
            <p className="text-[13px] text-ink-secondary">
              {cases.length === 0
                ? "Upload a court judgment PDF or extract a sample High Court CIS order."
                : "Adjust your search query or status filter to see more cases."}
            </p>
            {cases.length === 0 && (
              <div className="pt-1">
                <Link href="/" className="text-[13px] text-amber-glow hover:underline font-medium">
                  Go to ingestion
                </Link>
              </div>
            )}
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-[13px] min-w-[780px] border-collapse">
              <thead>
                <tr className="border-b border-bg-border-light text-[12px] font-medium text-ink-muted">
                  <th className="text-left py-3 pr-4">Case</th>
                  <th className="text-left py-3 px-4">Order date</th>
                  <th className="text-left py-3 px-4">Source</th>
                  <th className="text-left py-3 px-4 w-[210px]">Review progress</th>
                  <th className="text-left py-3 px-4">Status</th>
                  <th className="text-right py-3 pl-4">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-bg-border">
                {filtered.map((c) => {
                  const status = getCaseStatusConfig(c.status);
                  const reviewed = c.verified_count + c.rejected_count;
                  const pct = c.total_directives ? Math.round((reviewed / c.total_directives) * 100) : 0;
                  const isConfirming = confirmId === c.id;
                  const isDeleting = deletingId === c.id;

                  return (
                    <tr key={c.id} className="hover:bg-bg-surface/60 transition-colors">
                      <td className="py-4 pr-4">
                        <div className="font-mono text-[13px] font-medium text-ink-primary">
                          {c.case_number}
                        </div>
                        <div className="text-[12px] text-ink-secondary mt-0.5 truncate max-w-[260px]">
                          {c.court_name || "Unknown court"}
                        </div>
                      </td>

                      <td className="py-4 px-4 text-ink-secondary tabular-nums whitespace-nowrap">
                        {formatShortDate(c.date_of_order)}
                        {c.page_count ? (
                          <div className="text-[12px] text-ink-muted">{c.page_count} pages</div>
                        ) : null}
                      </td>

                      <td className="py-4 px-4 text-ink-secondary">
                        {c.source === "mock_api" ? "Sample CIS" : "Uploaded PDF"}
                      </td>

                      <td className="py-4 px-4">
                        <div className="space-y-1.5 tabular-nums">
                          <div className="flex items-center justify-between text-[12px]">
                            <span className="text-ink-secondary">
                              {reviewed} of {c.total_directives} reviewed
                            </span>
                            <span className="text-ink-muted">{pct}%</span>
                          </div>
                          <div className="h-[3px] rounded-full bg-bg-elevated overflow-hidden">
                            <div
                              className="h-full rounded-full transition-[width] duration-300"
                              style={{
                                width: `${pct}%`,
                                backgroundColor:
                                  c.pending_count === 0 && c.total_directives > 0
                                    ? "#2dd4bf"
                                    : "#e89d24",
                              }}
                            />
                          </div>
                          <div className="text-[11px] text-ink-muted">
                            {c.verified_count} verified · {c.pending_count} pending · {c.rejected_count} rejected
                          </div>
                        </div>
                      </td>

                      <td className="py-4 px-4 whitespace-nowrap">
                        <span className={clsx("inline-flex items-center gap-1.5 font-medium", status.text)}>
                          <span
                            aria-hidden="true"
                            className="w-1.5 h-1.5 rounded-full"
                            style={{ backgroundColor: status.dot }}
                          />
                          {status.label}
                        </span>
                      </td>

                      <td className="py-4 pl-4 text-right whitespace-nowrap">
                        <div className="inline-flex items-center gap-2">
                          <Link href={`/review/${c.id}`} className="ts-button-secondary">
                            Open review
                          </Link>

                          {isConfirming ? (
                            <>
                              <button
                                type="button"
                                onClick={() => handleDelete(c.id)}
                                disabled={isDeleting}
                                className="ts-button-danger"
                              >
                                {isDeleting ? <Loader2 size={13} className="animate-spin" /> : "Confirm delete"}
                              </button>
                              <button
                                type="button"
                                onClick={() => setConfirmId(null)}
                                className="text-[13px] text-ink-secondary hover:text-ink-primary px-1.5"
                              >
                                Keep
                              </button>
                            </>
                          ) : (
                            <button
                              type="button"
                              onClick={() => setConfirmId(c.id)}
                              className="text-[13px] text-ink-muted hover:text-verdict-red px-2 py-1.5 transition-colors"
                              aria-label={`Delete ${c.case_number}`}
                            >
                              Delete
                            </button>
                          )}
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </main>
    </div>
  );
}
