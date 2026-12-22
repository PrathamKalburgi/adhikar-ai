"use client";

import { useState, useEffect, useCallback, useMemo } from "react";
import Link from "next/link";
import {
  AlertCircle,
  Loader2,
  Search,
  SortAsc,
  SortDesc,
} from "lucide-react";
import clsx from "clsx";

import Navbar from "@/components/Navbar";
import { ConfidenceBadge } from "@/components/ConfidenceBar";
import { getDashboard, updateComplianceStatus } from "@/lib/api";
import type { DashboardResponse, DashboardRow, UrgencyLevel } from "@/lib/types";
import {
  formatShortDate,
  getComplianceStatusConfig,
  getUrgencyConfig,
} from "@/lib/ui-config";

type SortField = "days_left" | "case_number" | "confidence_score";
type SortDir = "asc" | "desc";
type EditableStatus = "verified" | "in_progress" | "complied" | "overdue";

const URGENCY_OPTIONS: { value: UrgencyLevel | "all"; label: string }[] = [
  { value: "all", label: "All deadlines" },
  { value: "overdue", label: "Overdue" },
  { value: "critical", label: "Due in 3 days" },
  { value: "upcoming", label: "Due in 4–7 days" },
  { value: "on_track", label: "On track" },
  { value: "frozen", label: "Frozen by appeal" },
  { value: "none", label: "No deadline" },
];

export default function Dashboard() {
  const [data, setData] = useState<DashboardResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [updatingId, setUpdatingId] = useState<number | null>(null);

  const [search, setSearch] = useState("");
  const [courtFilter, setCourtFilter] = useState("all");
  const [departmentFilter, setDepartmentFilter] = useState("all");
  const [statusFilter, setStatusFilter] = useState("all");
  const [urgencyFilter, setUrgencyFilter] = useState<UrgencyLevel | "all">("all");
  const [sortField, setSortField] = useState<SortField>("days_left");
  const [sortDir, setSortDir] = useState<SortDir>("asc");

  const hasActiveFilter =
    Boolean(search.trim()) ||
    courtFilter !== "all" ||
    departmentFilter !== "all" ||
    statusFilter !== "all" ||
    urgencyFilter !== "all";

  const loadDashboard = useCallback(
    async (initialLoad = false) => {
      if (initialLoad) setLoading(true);
      else setRefreshing(true);
      try {
        const res = await getDashboard({
          search,
          court: courtFilter,
          department: departmentFilter,
          status: statusFilter,
          urgency: urgencyFilter,
          sort_by: sortField,
          sort_dir: sortDir,
        });
        setData(res);
        setError(null);
      } catch (err) {
        setError(err instanceof Error ? err.message : "Could not load dashboard data.");
      } finally {
        setLoading(false);
        setRefreshing(false);
      }
    },
    [search, courtFilter, departmentFilter, statusFilter, urgencyFilter, sortField, sortDir]
  );

  useEffect(() => {
    const timer = window.setTimeout(() => {
      loadDashboard(data === null);
    }, 120);
    return () => window.clearTimeout(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [loadDashboard]);

  async function handleStatusChange(row: DashboardRow, nextStatus: EditableStatus) {
    setUpdatingId(row.id);
    setError(null);
    try {
      await updateComplianceStatus(row.id, nextStatus);
      await loadDashboard(false);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not update compliance status.");
    } finally {
      setUpdatingId(null);
    }
  }

  function clearFilters() {
    setSearch("");
    setCourtFilter("all");
    setDepartmentFilter("all");
    setStatusFilter("all");
    setUrgencyFilter("all");
  }

  function toggleSort(field: SortField) {
    if (sortField === field) {
      setSortDir((d) => (d === "asc" ? "desc" : "asc"));
    } else {
      setSortField(field);
      setSortDir("asc");
    }
  }

  const SortIcon = ({ field }: { field: SortField }) =>
    sortField === field ? (
      sortDir === "asc" ? <SortAsc size={12} /> : <SortDesc size={12} />
    ) : (
      <SortAsc size={12} className="opacity-30" />
    );

  const summary = data?.summary;
  const rows = useMemo(() => data?.directives ?? [], [data?.directives]);
  const courts = data?.facets.courts ?? [];
  const departments = data?.facets.departments ?? [];

  // Reconcile filtered compliance rate cleanly from filtered rows (no stale denominators)
  const filteredComplied = useMemo(
    () => rows.filter((r) => r.status === "complied").length,
    [rows]
  );
  const filteredRate = rows.length ? Math.round((filteredComplied / rows.length) * 100) : 0;

  return (
    <div className="min-h-screen bg-bg-primary text-ink-primary flex flex-col">
      <Navbar overdueCount={(summary?.overdue ?? 0) + (summary?.critical ?? 0)} />

      <main className="flex-1 w-full max-w-[1280px] mx-auto px-5 sm:px-7 py-10 space-y-8">
        {/* Header */}
        <div className="flex flex-wrap items-end justify-between gap-4 border-b border-bg-border pb-6">
          <div className="space-y-1.5">
            <h1 className="text-[28px] font-semibold tracking-[-0.025em] leading-tight text-ink-primary">
              Verified compliance
            </h1>
            <p className="text-[14px] text-ink-secondary">
              Only directives approved in human review appear here. Urgency is computed from real
              court deadlines, separate from AI confidence.
            </p>
          </div>
          <Link href="/" className="ts-button-secondary">
            Ingest new case
          </Link>
        </div>

        {/* Pending review callout */}
        {summary && summary.pending_review_cases > 0 && (
          <div className="border-l-2 border-amber-glow pl-4 py-1 flex flex-wrap items-center justify-between gap-3 text-[14px]">
            <span className="text-ink-secondary">
              <strong className="text-ink-primary font-medium tabular-nums">
                {summary.pending_review_cases} case{summary.pending_review_cases !== 1 ? "s" : ""}
              </strong>{" "}
              still waiting for human review. Unverified directives stay hidden until approved.
            </span>
            <Link
              href={summary.next_pending_case_id ? `/review/${summary.next_pending_case_id}` : "/cases"}
              className="text-amber-glow font-medium hover:underline flex-shrink-0"
            >
              Review pending cases
            </Link>
          </div>
        )}

        {/* Open metric strip — hairline separated, zero card boxes */}
        <section
          aria-label="Compliance summary"
          className="grid grid-cols-2 lg:grid-cols-4 gap-y-6 border-b border-bg-border pb-8 tabular-nums"
        >
          <div className="pr-6">
            <div className="text-[32px] font-semibold leading-none tracking-[-0.03em] text-ink-primary">
              {summary?.total ?? 0}
            </div>
            <div className="text-[13px] font-medium text-ink-secondary mt-2">
              Verified directives
            </div>
            <div className="text-[12px] text-ink-muted mt-0.5">
              {summary?.frozen ?? 0} frozen under appeal
            </div>
          </div>

          <div className="lg:border-l lg:border-bg-border lg:pl-6 pr-6">
            <div className="text-[32px] font-semibold leading-none tracking-[-0.03em] text-verdict-red">
              {summary?.overdue ?? 0}
            </div>
            <div className="text-[13px] font-medium text-ink-secondary mt-2">Overdue</div>
            <div className="text-[12px] text-ink-muted mt-0.5">Past court due date</div>
          </div>

          <div className="lg:border-l lg:border-bg-border lg:pl-6 pr-6">
            <div className="text-[32px] font-semibold leading-none tracking-[-0.03em] text-[#f59e5b]">
              {summary?.critical ?? 0}
            </div>
            <div className="text-[13px] font-medium text-ink-secondary mt-2">Due in 3 days</div>
            <div className="text-[12px] text-ink-muted mt-0.5">
              {summary?.upcoming ?? 0} more due in 4–7 days
            </div>
          </div>

          <div className="lg:border-l lg:border-bg-border lg:pl-6">
            <div className="text-[32px] font-semibold leading-none tracking-[-0.03em] text-verdict-green">
              {summary?.compliance_rate ?? 0}%
            </div>
            <div className="text-[13px] font-medium text-ink-secondary mt-2">Compliance rate</div>
            <div className="text-[12px] text-ink-muted mt-0.5">
              {summary?.complied ?? 0} of {summary?.total ?? 0} complied
            </div>
          </div>
        </section>

        {/* Shared filter controls in one row */}
        <div className="flex flex-wrap items-center gap-2.5">
          <div className="relative flex-1 min-w-[200px] max-w-xs">
            <Search size={14} className="absolute left-3 top-1/2 -translate-y-1/2 text-ink-muted" />
            <input
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Search case, department, or text"
              className="field-control w-full h-9 pl-9 pr-3 placeholder:text-ink-muted"
            />
          </div>

          <select
            value={courtFilter}
            onChange={(e) => setCourtFilter(e.target.value)}
            aria-label="Filter by court"
            className="field-control h-9"
          >
            <option value="all">All courts</option>
            {courts.map((c) => (
              <option key={c} value={c}>
                {c}
              </option>
            ))}
          </select>

          <select
            value={departmentFilter}
            onChange={(e) => setDepartmentFilter(e.target.value)}
            aria-label="Filter by department"
            className="field-control h-9 max-w-[220px]"
          >
            <option value="all">All departments</option>
            {departments.map((d) => (
              <option key={d} value={d}>
                {d}
              </option>
            ))}
          </select>

          <select
            value={statusFilter}
            onChange={(e) => setStatusFilter(e.target.value)}
            aria-label="Filter by compliance status"
            className="field-control h-9"
          >
            <option value="all">All statuses</option>
            <option value="verified">Verified</option>
            <option value="in_progress">In progress</option>
            <option value="complied">Complied</option>
            <option value="overdue">Overdue</option>
          </select>

          <select
            value={urgencyFilter}
            onChange={(e) => setUrgencyFilter(e.target.value as UrgencyLevel | "all")}
            aria-label="Filter by deadline urgency"
            className="field-control h-9"
          >
            {URGENCY_OPTIONS.map((opt) => (
              <option key={opt.value} value={opt.value}>
                {opt.label}
              </option>
            ))}
          </select>

          <div className="ml-auto flex items-center gap-3 text-[13px] text-ink-muted tabular-nums">
            {refreshing && <Loader2 size={13} className="animate-spin text-amber-glow" />}
            <span>
              {rows.length} of {summary?.total ?? 0}
              {hasActiveFilter && rows.length > 0 ? ` · ${filteredRate}% complied` : ""}
            </span>
            {hasActiveFilter && (
              <button
                type="button"
                onClick={clearFilters}
                className="text-amber-glow hover:underline font-medium"
              >
                Clear
              </button>
            )}
          </div>
        </div>

        {error && (
          <div role="alert" className="border-l-2 border-verdict-red pl-4 py-1 flex items-center gap-2 text-[14px] text-verdict-red">
            <AlertCircle size={15} />
            <span>{error}</span>
          </div>
        )}

        {/* Borderless ledger table */}
        <div className="overflow-x-auto">
          {loading ? (
            <div className="py-16 flex items-center justify-center gap-2.5 text-[14px] text-ink-secondary">
              <Loader2 size={16} className="animate-spin text-amber-glow" />
              Loading verified directives...
            </div>
          ) : rows.length === 0 ? (
            <div className="border-t border-bg-border py-16 text-center space-y-2.5">
              <p className="text-[15px] font-medium text-ink-primary">
                {summary && summary.total === 0
                  ? "No verified directives yet"
                  : "No verified directives match these filters"}
              </p>
              <p className="text-[13px] text-ink-secondary max-w-md mx-auto">
                {summary && summary.total === 0
                  ? "Approve extracted directives in Cases to populate this dashboard."
                  : "Clear or widen your filters to view other verified directives."}
              </p>
              {hasActiveFilter && (
                <button type="button" onClick={clearFilters} className="ts-button-secondary mt-2">
                  Clear filters
                </button>
              )}
            </div>
          ) : (
            <table className="w-full text-[13px] min-w-[940px] border-collapse">
              <thead>
                <tr className="border-b border-bg-border-light text-[12px] font-medium text-ink-muted">
                  <th
                    onClick={() => toggleSort("case_number")}
                    className="text-left py-3 pr-4 cursor-pointer hover:text-ink-primary w-[145px]"
                  >
                    <span className="inline-flex items-center gap-1">
                      Case <SortIcon field="case_number" />
                    </span>
                  </th>
                  <th className="text-left py-3 px-4 w-[200px]">Department and court</th>
                  <th className="text-left py-3 px-4">Directive</th>
                  <th
                    onClick={() => toggleSort("confidence_score")}
                    className="text-left py-3 px-4 cursor-pointer hover:text-ink-primary w-[105px]"
                    title="AI extraction confidence — separate from deadline urgency"
                  >
                    <span className="inline-flex items-center gap-1">
                      Confidence <SortIcon field="confidence_score" />
                    </span>
                  </th>
                  <th
                    onClick={() => toggleSort("days_left")}
                    className="text-left py-3 px-4 cursor-pointer hover:text-ink-primary w-[155px]"
                  >
                    <span className="inline-flex items-center gap-1">
                      Deadline <SortIcon field="days_left" />
                    </span>
                  </th>
                  <th className="text-left py-3 px-4 w-[145px]">Status</th>
                  <th className="text-right py-3 pl-4 w-[90px]">Source</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-bg-border">
                {rows.map((row) => {
                  const urgCfg = getUrgencyConfig(row.urgency);
                  const statusCfg = getComplianceStatusConfig(row.effective_status);
                  const isComplied = row.status === "complied";
                  const isUpdating = updatingId === row.id;

                  return (
                    <tr
                      key={row.id}
                      className={clsx(
                        "hover:bg-bg-surface/65 transition-colors align-top",
                        isComplied && "opacity-65"
                      )}
                    >
                      <td className="py-4 pr-4 whitespace-nowrap">
                        <div className="font-mono text-[13px] font-medium text-ink-primary">
                          {row.case_number}
                        </div>
                        <div className="font-mono text-[11px] text-ink-muted mt-0.5">
                          {row.directive_code}
                        </div>
                      </td>

                      <td className="py-4 px-4">
                        <div className="text-ink-primary font-medium truncate max-w-[190px]" title={row.department || "Unassigned"}>
                          {row.department || "Unassigned"}
                        </div>
                        <div className="text-[12px] text-ink-muted truncate max-w-[190px] mt-0.5" title={row.court}>
                          {row.court}
                        </div>
                      </td>

                      <td className="py-4 px-4">
                        <p className="text-ink-secondary leading-relaxed max-w-[440px]">
                          {row.directive_summary}
                        </p>
                      </td>

                      <td className="py-4 px-4 whitespace-nowrap">
                        <ConfidenceBadge score={row.confidence_score} />
                      </td>

                      <td className="py-4 px-4 whitespace-nowrap tabular-nums">
                        <div className="inline-flex items-center gap-1.5 font-medium" style={{ color: urgCfg.color }}>
                          <span
                            aria-hidden="true"
                            className="w-1.5 h-1.5 rounded-full flex-shrink-0"
                            style={{ backgroundColor: urgCfg.color }}
                          />
                          {row.days_left_label}
                        </div>
                        {row.deadline && (
                          <div className="text-[12px] text-ink-muted mt-0.5">
                            {formatShortDate(row.deadline)}
                          </div>
                        )}
                      </td>

                      <td className="py-4 px-4 whitespace-nowrap">
                        <div className="inline-flex items-center gap-2">
                          <select
                            value={
                              row.status === "verified" ||
                              row.status === "in_progress" ||
                              row.status === "complied" ||
                              row.status === "overdue"
                                ? row.status
                                : "verified"
                            }
                            disabled={isUpdating}
                            onChange={(e) =>
                              handleStatusChange(row, e.target.value as EditableStatus)
                            }
                            aria-label={`Compliance status for ${row.directive_code}`}
                            className={clsx(
                              "field-control h-8 text-[12px] font-medium cursor-pointer disabled:opacity-50",
                              statusCfg.text
                            )}
                          >
                            <option value="verified">Verified</option>
                            <option value="in_progress">In progress</option>
                            <option value="complied">Complied</option>
                            <option value="overdue">Overdue</option>
                          </select>
                          {isUpdating && <Loader2 size={13} className="animate-spin text-amber-glow" />}
                        </div>
                      </td>

                      <td className="py-4 pl-4 text-right whitespace-nowrap">
                        <Link
                          href={`/review/${row.case_id}`}
                          className="text-[13px] text-amber-glow hover:underline font-medium"
                        >
                          Inspect
                        </Link>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          )}
        </div>
      </main>
    </div>
  );
}
