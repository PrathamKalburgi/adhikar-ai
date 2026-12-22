"use client";

import { useState, useEffect, useCallback } from "react";
import { useParams, useRouter } from "next/navigation";
import Link from "next/link";
import {
  CheckCircle2,
  XCircle,
  AlertTriangle,
  ChevronLeft,
  ChevronRight,
  Loader2,
  RotateCcw,
  History,
  X,
} from "lucide-react";
import clsx from "clsx";

import PdfViewer from "@/components/PdfViewer";
import ConfidenceBar, { ConfidenceBadge } from "@/components/ConfidenceBar";
import {
  approveDirective,
  editAndApproveDirective,
  getCaseReview,
  rejectDirective,
  resetDirective,
} from "@/lib/api";
import type { BackendCaseData, DirectiveEditState, ReviewStatus } from "@/lib/types";
import {
  calculateDaysLeft,
  formatDateTime,
  formatShortDate,
  getDaysLeftConfig,
} from "@/lib/ui-config";

export default function ReviewPortal() {
  const params = useParams<{ id: string }>();
  const caseIdParam = params.id;
  const router = useRouter();

  const [caseData, setCaseData] = useState<BackendCaseData | null>(null);
  const [loading, setLoading] = useState(true);
  const [fetchError, setFetchError] = useState<string | null>(null);

  const [activeIdx, setActiveIdx] = useState(0);
  const [states, setStates] = useState<Record<number, DirectiveEditState>>({});
  const [editMode, setEditMode] = useState(false);
  const [showRejectInput, setShowRejectInput] = useState(false);
  const [rejectReason, setRejectReason] = useState("");
  const [showAuditLogs, setShowAuditLogs] = useState(false);
  const [flash, setFlash] = useState<{ type: "success" | "error"; msg: string } | null>(null);
  const [saving, setSaving] = useState(false);

  const buildEditStates = (data: BackendCaseData): Record<number, DirectiveEditState> => {
    const map: Record<number, DirectiveEditState> = {};
    for (const d of data.directives) {
      map[d.id] = {
        status: d.status,
        edited: false,
        directive_text: d.directive_text,
        responsible_entity: d.responsible_entity || "",
        deadline: d.deadline || "",
        deadline_raw: d.deadline_raw || "",
        appeal_flag: d.appeal_flag,
      };
    }
    return map;
  };

  const loadData = useCallback(
    async (showLoading = false) => {
      if (showLoading) setLoading(true);
      try {
        const data = await getCaseReview(caseIdParam);
        setCaseData(data);
        setStates(buildEditStates(data));
        setActiveIdx((idx) =>
          data.directives.length === 0 ? 0 : Math.min(idx, data.directives.length - 1)
        );
        setFetchError(null);
      } catch (err) {
        setFetchError(err instanceof Error ? err.message : "Could not load case review data.");
      } finally {
        if (showLoading) setLoading(false);
      }
    },
    [caseIdParam]
  );

  useEffect(() => {
    loadData(true);
  }, [loadData]);

  // Keyboard navigation between directives (ignored while typing inside form inputs)
  useEffect(() => {
    function onKeyDown(e: KeyboardEvent) {
      const target = e.target as HTMLElement | null;
      const inField =
        target &&
        (target.tagName === "INPUT" ||
          target.tagName === "TEXTAREA" ||
          target.tagName === "SELECT");

      if (e.key === "Escape") {
        setEditMode(false);
        setShowRejectInput(false);
        return;
      }
      if (inField || !caseData || caseData.directives.length === 0) return;

      if (e.key === "j" || e.key === "]") {
        setActiveIdx((i) => Math.min(caseData.directives.length - 1, i + 1));
        setEditMode(false);
        setShowRejectInput(false);
      } else if (e.key === "k" || e.key === "[") {
        setActiveIdx((i) => Math.max(0, i - 1));
        setEditMode(false);
        setShowRejectInput(false);
      } else if (e.key === "e") {
        const current = caseData.directives[activeIdx];
        if (current && current.status === "pending") {
          setEditMode((v) => !v);
        }
      }
    }
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [caseData, activeIdx]);

  const triggerFlash = (type: "success" | "error", msg: string) => {
    setFlash({ type, msg });
    window.setTimeout(() => setFlash(null), 3500);
  };

  const findNextPendingIndex = (
    data: BackendCaseData,
    currentIdx: number,
    resolvedId: number
  ): number => {
    for (let offset = 1; offset < data.directives.length; offset++) {
      const idx = (currentIdx + offset) % data.directives.length;
      const d = data.directives[idx];
      if (d.id !== resolvedId && d.status === "pending") return idx;
    }
    return -1;
  };

  if (loading) {
    return (
      <div className="min-h-screen bg-bg-primary flex flex-col items-center justify-center gap-3">
        <Loader2 size={24} className="text-amber-glow animate-spin" />
        <p className="text-[13px] text-ink-secondary">Loading review workspace...</p>
      </div>
    );
  }

  if (fetchError || !caseData) {
    return (
      <div className="min-h-screen bg-bg-primary flex items-center justify-center p-6">
        <div className="max-w-md text-center space-y-4">
          <AlertTriangle size={24} className="text-verdict-red mx-auto" />
          <h1 className="text-[20px] font-semibold text-ink-primary">Could not open case</h1>
          <p className="text-[14px] text-ink-secondary">{fetchError || "Case not found."}</p>
          <div className="flex items-center justify-center gap-3 pt-1">
            <button type="button" onClick={() => router.push("/cases")} className="ts-button-secondary">
              Back to cases
            </button>
            <button type="button" onClick={() => router.push("/")} className="ts-button">
              Ingest new case
            </button>
          </div>
        </div>
      </div>
    );
  }

  const directives = caseData.directives;
  const activeDirective = directives[activeIdx] || null;
  const activeState = activeDirective ? states[activeDirective.id] : null;

  const verifiedCount = caseData.verified;
  const rejectedCount = caseData.rejected;
  const pendingCount = caseData.pending;
  const totalCount = directives.length;
  const allDone = totalCount > 0 && pendingCount === 0;
  const progress = totalCount ? Math.round(((verifiedCount + rejectedCount) / totalCount) * 100) : 0;

  async function handleApprove() {
    if (!activeDirective || !activeState || !caseData) return;
    setSaving(true);
    try {
      if (activeState.edited) {
        await editAndApproveDirective(activeDirective.id, {
          directive_text: activeState.directive_text,
          responsible_entity: activeState.responsible_entity,
          deadline: activeState.deadline.trim() ? activeState.deadline.trim() : null,
          deadline_raw: activeState.deadline_raw,
          appeal_flag: activeState.appeal_flag,
        });
      } else {
        await approveDirective(activeDirective.id);
      }

      setEditMode(false);
      setShowRejectInput(false);
      const nextIdx = findNextPendingIndex(caseData, activeIdx, activeDirective.id);
      await loadData(false);
      triggerFlash(
        "success",
        activeState.edited
          ? `${activeDirective.directive_code} saved and promoted to the dashboard.`
          : `${activeDirective.directive_code} approved and promoted to the dashboard.`
      );
      if (nextIdx !== -1) setActiveIdx(nextIdx);
    } catch (err) {
      triggerFlash("error", err instanceof Error ? err.message : "Could not approve directive.");
    } finally {
      setSaving(false);
    }
  }

  async function handleReject() {
    if (!activeDirective || !caseData) return;
    if (!rejectReason.trim()) {
      triggerFlash("error", "Enter a reason before rejecting this directive.");
      return;
    }

    setSaving(true);
    try {
      await rejectDirective(activeDirective.id, rejectReason.trim());
      setShowRejectInput(false);
      setRejectReason("");
      const nextIdx = findNextPendingIndex(caseData, activeIdx, activeDirective.id);
      await loadData(false);
      triggerFlash("success", `${activeDirective.directive_code} rejected and logged.`);
      if (nextIdx !== -1) setActiveIdx(nextIdx);
    } catch (err) {
      triggerFlash("error", err instanceof Error ? err.message : "Could not reject directive.");
    } finally {
      setSaving(false);
    }
  }

  async function handleReset() {
    if (!activeDirective) return;
    setSaving(true);
    try {
      await resetDirective(activeDirective.id);
      setEditMode(false);
      setShowRejectInput(false);
      await loadData(false);
      triggerFlash("success", `${activeDirective.directive_code} returned to pending review.`);
    } catch (err) {
      triggerFlash("error", err instanceof Error ? err.message : "Could not reset directive.");
    } finally {
      setSaving(false);
    }
  }

  function handleStageEdits() {
    if (!activeDirective || !activeState) return;
    if (!activeState.directive_text.trim()) {
      triggerFlash("error", "Directive text cannot be empty.");
      return;
    }
    setStates((prev) => ({
      ...prev,
      [activeDirective.id]: { ...prev[activeDirective.id], edited: true },
    }));
    setEditMode(false);
    triggerFlash("success", "Draft staged. Click Save and approve to commit.");
  }

  function handleFieldChange<K extends keyof DirectiveEditState>(
    field: K,
    value: DirectiveEditState[K]
  ) {
    if (!activeDirective) return;
    setStates((prev) => ({
      ...prev,
      [activeDirective.id]: { ...prev[activeDirective.id], [field]: value },
    }));
  }

  const statusDot = (s: ReviewStatus) =>
    s === "verified" ? "#2dd4bf" : s === "rejected" ? "#f27474" : "#e89d24";

  const groundingLabel = (status: string | null) => {
    if (status === "verified") return { text: "Quote matched in PDF", cls: "text-verdict-green" };
    if (status === "relocated") return { text: "Page auto-corrected from quote", cls: "text-verdict-blue" };
    if (status === "ungrounded") return { text: "Quote not found in PDF text", cls: "text-verdict-red" };
    if (status === "skipped") return { text: "Extracted via scanned PDF vision", cls: "text-ink-secondary" };
    return null;
  };

  const deadlineAnchorNote = (anchor: string | null | undefined): string | null => {
    switch (anchor) {
      case "receipt_of_copy":
        return "Runs from receipt of certified copy";
      case "next_hearing":
        return "Anchored to next court hearing";
      case "event_triggered":
        return "Event-triggered deadline";
      case "urgent_unspecified":
        return "Urgent deadline — no fixed date stated";
      default:
        return null;
    }
  };

  return (
    <div className="h-screen flex flex-col bg-bg-primary overflow-hidden">
      {/* Calm workspace header */}
      <header className="flex-shrink-0 h-14 border-b border-bg-border bg-bg-secondary px-4 sm:px-5 flex items-center gap-4 z-40">
        <Link
          href="/cases"
          className="inline-flex items-center gap-1 text-[13px] text-ink-secondary hover:text-ink-primary transition-colors flex-shrink-0"
        >
          <ChevronLeft size={15} />
          Cases
        </Link>

        <span className="w-px h-4 bg-bg-border" aria-hidden="true" />

        <div className="min-w-0 flex items-baseline gap-2.5">
          <h1 className="font-mono text-[14px] font-semibold text-ink-primary truncate">
            {caseData.case_number}
          </h1>
          {caseData.court_name && (
            <span className="hidden md:inline text-[13px] text-ink-secondary truncate">
              {caseData.court_name}
            </span>
          )}
          {caseData.date_of_order && (
            <span className="hidden xl:inline text-[12px] text-ink-muted tabular-nums">
              {formatShortDate(caseData.date_of_order)}
            </span>
          )}
        </div>

        <div className="ml-auto flex items-center gap-4 flex-shrink-0">
          <div className="hidden sm:flex items-center gap-3 text-[12px] tabular-nums">
            <span className="text-ink-secondary">
              {verifiedCount + rejectedCount} of {totalCount} reviewed
            </span>
            <div className="w-24 h-[3px] rounded-full bg-bg-elevated overflow-hidden">
              <div
                className="h-full rounded-full transition-[width] duration-300"
                style={{
                  width: `${progress}%`,
                  backgroundColor: allDone ? "#2dd4bf" : "#e89d24",
                }}
              />
            </div>
          </div>

          <Link
            href="/dashboard"
            className={allDone ? "ts-button ts-button-verify" : "ts-button-secondary"}
          >
            Dashboard
          </Link>
        </div>
      </header>

      {/* Non-blocking status toast */}
      {flash && (
        <div
          role="status"
          className={clsx(
            "fixed top-16 left-1/2 -translate-x-1/2 z-50 flex items-center gap-2 px-4 py-2 rounded-lg text-[13px] font-medium shadow-[0_12px_32px_rgba(0,0,0,0.5)] border animate-fade-in bg-bg-surface",
            flash.type === "success"
              ? "border-verdict-green/40 text-verdict-green"
              : "border-verdict-red/40 text-verdict-red"
          )}
        >
          {flash.type === "success" ? <CheckCircle2 size={14} /> : <XCircle size={14} />}
          <span>{flash.msg}</span>
        </div>
      )}

      {/* Split Audit Workspace */}
      <div className="flex-1 flex flex-col lg:flex-row overflow-hidden min-h-0">
        {/* LEFT: Real PDF Evidence */}
        <div className="lg:w-[49%] h-[40vh] lg:h-auto flex flex-col border-b lg:border-b-0 lg:border-r border-bg-border overflow-hidden flex-shrink-0">
          <PdfViewer extraction={caseData} activeDirective={activeDirective} />
        </div>

        {/* RIGHT: Field-aligned Audit Inspector */}
        <div className="lg:w-[51%] flex-1 flex flex-col overflow-hidden bg-bg-primary min-h-0">
          {directives.length === 0 ? (
            <div className="flex-1 flex flex-col items-center justify-center p-8 text-center space-y-3">
              <AlertTriangle size={24} className="text-amber-glow" />
              <h2 className="text-[16px] font-semibold text-ink-primary">
                No directives extracted
              </h2>
              <p className="text-[14px] text-ink-secondary max-w-sm">
                No actionable compliance directives were returned for this document. Check the
                original judgment on the left.
              </p>
              {caseData.truncated && (
                <div className="border-l-2 border-amber-glow pl-4 py-1 text-left text-[13px] max-w-sm space-y-0.5 mt-2">
                  <div className="font-medium text-amber-glow">
                    Document truncated during extraction
                  </div>
                  <p className="text-ink-secondary">
                    Only part of this PDF fit within the extraction budget. Check the remaining
                    pages on the left for additional directives.
                  </p>
                </div>
              )}
            </div>
          ) : (
            <>
              {/* Underlined directive selector bar */}
              <div className="flex-shrink-0 flex items-center justify-between border-b border-bg-border bg-bg-secondary/60 px-4 gap-2">
                <div className="flex items-center overflow-x-auto gap-1">
                  {directives.map((d, i) => {
                    const isActive = i === activeIdx;
                    return (
                      <button
                        type="button"
                        key={d.id}
                        onClick={() => {
                          setActiveIdx(i);
                          setEditMode(false);
                          setShowRejectInput(false);
                          setShowAuditLogs(false);
                        }}
                        className={clsx(
                          "relative flex-shrink-0 h-11 px-3 inline-flex items-center gap-2 text-[13px] font-mono transition-colors",
                          isActive ? "text-ink-primary font-medium" : "text-ink-muted hover:text-ink-secondary"
                        )}
                      >
                        <span
                          aria-hidden="true"
                          className="w-1.5 h-1.5 rounded-full"
                          style={{ backgroundColor: statusDot(d.status) }}
                        />
                        {d.directive_code}
                        {isActive && (
                          <span
                            aria-hidden="true"
                            className="absolute bottom-0 left-2 right-2 h-[2px] bg-amber-glow"
                          />
                        )}
                      </button>
                    );
                  })}
                </div>

                <div className="hidden sm:flex items-center gap-1 flex-shrink-0 text-[12px] text-ink-muted tabular-nums">
                  <button
                    type="button"
                    onClick={() => {
                      setActiveIdx((i) => Math.max(0, i - 1));
                      setEditMode(false);
                      setShowRejectInput(false);
                    }}
                    disabled={activeIdx === 0}
                    className="p-1 rounded hover:bg-bg-elevated text-ink-secondary disabled:opacity-30"
                    aria-label="Previous directive (k)"
                  >
                    <ChevronLeft size={14} />
                  </button>
                  <span>
                    {activeIdx + 1}/{directives.length}
                  </span>
                  <button
                    type="button"
                    onClick={() => {
                      setActiveIdx((i) => Math.min(directives.length - 1, i + 1));
                      setEditMode(false);
                      setShowRejectInput(false);
                    }}
                    disabled={activeIdx === directives.length - 1}
                    className="p-1 rounded hover:bg-bg-elevated text-ink-secondary disabled:opacity-30"
                    aria-label="Next directive (j)"
                  >
                    <ChevronRight size={14} />
                  </button>
                </div>
              </div>

              {/* Scrollable Audit Body */}
              {activeDirective && activeState && (
                <div className="flex-1 overflow-y-auto px-5 sm:px-7 py-6 space-y-8 min-h-0">
                  {/* Top summary row */}
                  <div className="flex flex-wrap items-center justify-between gap-3">
                    <div className="space-y-1">
                      <div className="flex items-center gap-3 flex-wrap">
                        <h2 className="font-mono text-[16px] font-semibold text-ink-primary">
                          {activeDirective.directive_code}
                        </h2>
                        <span
                          className={clsx(
                            "text-[13px] font-medium capitalize",
                            activeDirective.status === "verified"
                              ? "text-verdict-green"
                              : activeDirective.status === "rejected"
                                ? "text-verdict-red"
                                : "text-amber-glow"
                          )}
                        >
                          {activeState.edited && activeDirective.status === "pending"
                            ? "Draft edited"
                            : activeDirective.status === "pending"
                              ? "Pending review"
                              : activeDirective.status}
                        </span>
                        <ConfidenceBadge score={activeDirective.directive_confidence_score} />
                      </div>
                      {(() => {
                        const g = groundingLabel(activeDirective.grounding_status);
                        return g ? (
                          <p className={clsx("text-[12px]", g.cls)} title={activeDirective.grounding_note || undefined}>
                            {g.text}
                            {activeDirective.grounding_note ? ` — ${activeDirective.grounding_note}` : ""}
                          </p>
                        ) : null;
                      })()}
                    </div>

                    {activeDirective.status !== "pending" && (
                      <button
                        type="button"
                        onClick={handleReset}
                        disabled={saving}
                        className="ts-button-secondary"
                      >
                        <RotateCcw size={13} />
                        Reset to pending
                      </button>
                    )}
                  </div>

                  {/* Completion notice */}
                  {allDone && (
                    <div className="border-l-2 border-verdict-green pl-4 py-1 flex flex-wrap items-center justify-between gap-3 text-[13px]">
                      <span className="text-ink-primary">
                        All {totalCount} directives reviewed ({verifiedCount} verified, {rejectedCount} rejected).
                      </span>
                      <Link href="/dashboard" className="text-verdict-green font-medium hover:underline">
                        Open dashboard
                      </Link>
                    </div>
                  )}

                  {/* Truncated PDF warning */}
                  {caseData.truncated && (
                    <div className="border-l-2 border-amber-glow pl-4 py-1 text-[13px] space-y-0.5">
                      <div className="font-medium text-amber-glow">
                        Document truncated during extraction
                      </div>
                      <p className="text-ink-secondary">
                        Only part of this PDF fit within the extraction budget. Check the remaining
                        pages on the left for additional directives.
                      </p>
                    </div>
                  )}

                  {/* Ambiguity / verification warning */}
                  {activeDirective.ambiguity_flag && (
                    <div className="border-l-2 border-verdict-red pl-4 py-1 text-[13px] space-y-0.5">
                      <div className="font-medium text-verdict-red">Verify carefully against the PDF</div>
                      <p className="text-ink-secondary">
                        {activeDirective.ambiguity_reason ||
                          "Extraction marked this directive as ambiguous or incomplete."}
                      </p>
                    </div>
                  )}

                  {/* Aligned Field-by-Field Audit Table (Taste Skill `audit` pattern) */}
                  <section className="space-y-2">
                    <div className="hidden sm:grid sm:grid-cols-[140px_1fr_1.15fr] gap-4 pb-2 border-b border-bg-border-light text-[12px] font-medium text-ink-muted">
                      <span>Field</span>
                      <span>Original from PDF</span>
                      <span>Verified value</span>
                    </div>

                    <div className="divide-y divide-bg-border text-[13px]">
                      {/* Responsible entity */}
                      <div className="grid sm:grid-cols-[140px_1fr_1.15fr] gap-2 sm:gap-4 py-4 items-start">
                        <div className="text-ink-secondary font-medium">Department</div>
                        <div className="text-ink-muted">
                          {activeDirective.responsible_entity_raw || "Not stated"}
                        </div>
                        <div>
                          {editMode ? (
                            <input
                              value={activeState.responsible_entity}
                              onChange={(e) => handleFieldChange("responsible_entity", e.target.value)}
                              aria-label="Responsible department"
                              className="field-control w-full h-9 px-3 py-0"
                            />
                          ) : !activeState.edited &&
                            activeDirective.responsible_entities &&
                            activeDirective.responsible_entities.length > 1 ? (
                            <ul className="text-ink-primary font-medium space-y-0.5">
                              {activeDirective.responsible_entities.map((entity, idx) => (
                                <li key={`${entity}-${idx}`}>{entity}</li>
                              ))}
                            </ul>
                          ) : (
                            <div className="text-ink-primary font-medium">
                              {activeState.responsible_entity || "Unassigned"}
                            </div>
                          )}
                        </div>
                      </div>

                      {/* Directive text */}
                      <div className="grid sm:grid-cols-[140px_1fr_1.15fr] gap-2 sm:gap-4 py-4 items-start">
                        <div className="text-ink-secondary font-medium">Directive</div>
                        <div className="text-ink-muted leading-relaxed">
                          {activeDirective.source_quote ? (
                            <span>&ldquo;{activeDirective.source_quote}&rdquo;</span>
                          ) : (
                            "No verbatim quote saved"
                          )}
                        </div>
                        <div>
                          {editMode ? (
                            <textarea
                              value={activeState.directive_text}
                              onChange={(e) => handleFieldChange("directive_text", e.target.value)}
                              rows={4}
                              aria-label="Directive text"
                              className="field-control w-full px-3 py-2 leading-relaxed resize-y"
                            />
                          ) : (
                            <div className="text-ink-primary leading-relaxed">
                              {activeState.directive_text}
                            </div>
                          )}
                        </div>
                      </div>

                      {/* Deadline */}
                      <div className="grid sm:grid-cols-[140px_1fr_1.15fr] gap-2 sm:gap-4 py-4 items-start">
                        <div className="text-ink-secondary font-medium">Deadline</div>
                        <div className="text-ink-muted">
                          {activeDirective.deadline_raw || "No deadline wording"}
                        </div>
                        <div>
                          {editMode ? (
                            <div className="space-y-2">
                              <div className="flex items-center gap-1.5">
                                <input
                                  type="date"
                                  value={activeState.deadline}
                                  onChange={(e) => handleFieldChange("deadline", e.target.value)}
                                  aria-label="Resolved deadline date"
                                  className="field-control flex-1 px-3 py-1.5 font-mono tabular-nums"
                                />
                                {activeState.deadline && (
                                  <button
                                    type="button"
                                    onClick={() => handleFieldChange("deadline", "")}
                                    className="p-2 rounded border border-bg-border-light text-ink-muted hover:text-verdict-red"
                                    aria-label="Clear deadline"
                                  >
                                    <X size={13} />
                                  </button>
                                )}
                              </div>
                              <input
                                value={activeState.deadline_raw}
                                onChange={(e) => handleFieldChange("deadline_raw", e.target.value)}
                                placeholder="Raw wording from judgment"
                                aria-label="Raw deadline wording"
                                className="field-control w-full px-3 py-1.5 text-[12px]"
                              />
                            </div>
                          ) : (
                            (() => {
                              const days = calculateDaysLeft(activeState.deadline || null);
                              const dCfg = getDaysLeftConfig(days, activeState.appeal_flag);
                              const anchorNote = deadlineAnchorNote(activeDirective.deadline_anchor);
                              return (
                                <div className="tabular-nums space-y-0.5">
                                  <div className="font-mono text-ink-primary">
                                    {activeState.deadline || "No date set"}
                                  </div>
                                  <div className="text-[12px]" style={{ color: dCfg.color }}>
                                    {dCfg.label}
                                  </div>
                                  {anchorNote && (
                                    <div className="text-[12px] text-ink-muted">{anchorNote}</div>
                                  )}
                                </div>
                              );
                            })()
                          )}
                        </div>
                      </div>

                      {/* Appeal / Stay */}
                      <div className="grid sm:grid-cols-[140px_1fr_1.15fr] gap-2 sm:gap-4 py-4 items-start">
                        <div className="text-ink-secondary font-medium">Appeal status</div>
                        <div className="text-ink-muted">
                          {activeDirective.appeal_flag ? "Stay or appeal noted" : "No stay noted"}
                        </div>
                        <div>
                          {editMode ? (
                            <select
                              value={activeState.appeal_flag ? "true" : "false"}
                              onChange={(e) =>
                                handleFieldChange("appeal_flag", e.target.value === "true")
                              }
                              aria-label="Appeal status"
                              className="field-control w-full h-9"
                            >
                              <option value="false">Active (alerts enabled)</option>
                              <option value="true">Under appeal (freeze alerts)</option>
                            </select>
                          ) : (
                            <div className="space-y-0.5">
                              <div className={activeState.appeal_flag ? "text-verdict-blue font-medium" : "text-ink-primary"}>
                                {activeState.appeal_flag ? "Frozen under appeal" : "Active"}
                              </div>
                              <div className="text-[12px] text-ink-muted">
                                {activeState.appeal_flag
                                  ? "Deadline emails are paused while this appeal is active."
                                  : "Eligible for deadline alerts once verified."}
                              </div>
                            </div>
                          )}
                        </div>
                      </div>
                    </div>

                    {editMode && (
                      <div className="flex items-center justify-end gap-2 pt-3">
                        <button
                          type="button"
                          onClick={() => {
                            setStates(buildEditStates(caseData));
                            setEditMode(false);
                          }}
                          className="ts-button-secondary"
                        >
                          Cancel
                        </button>
                        <button type="button" onClick={handleStageEdits} className="ts-button">
                          Stage changes
                        </button>
                      </div>
                    )}
                  </section>

                  {/* AI confidence breakdown */}
                  <section className="space-y-3 pt-2 border-t border-bg-border">
                    <h3 className="text-[13px] font-semibold text-ink-primary">
                      Extraction confidence
                    </h3>
                    <div className="grid sm:grid-cols-2 gap-x-8 gap-y-3">
                      <ConfidenceBar score={activeDirective.directive_confidence_score} label="Overall" />
                      {Object.entries(activeDirective.confidence_fields || {})
                        .filter(([name]) => name !== "overall")
                        .map(([name, score]) => (
                          <ConfidenceBar
                            key={name}
                            score={score}
                            label={
                              name === "directive_text"
                                ? "Directive text"
                                : name === "responsible_entity"
                                  ? "Department"
                                  : name.charAt(0).toUpperCase() + name.slice(1).replace(/_/g, " ")
                            }
                          />
                        ))}
                    </div>
                  </section>

                  {/* Proposed compliance plan */}
                  {activeDirective.action_plan && (
                    <section className="space-y-3 pt-2 border-t border-bg-border">
                      <div className="flex flex-wrap items-baseline justify-between gap-2">
                        <h3 className="text-[13px] font-semibold text-ink-primary">
                          Proposed action plan
                        </h3>
                        <span className="text-[12px] text-ink-muted tabular-nums">
                          {activeDirective.action_plan.nature ? (
                            <span className="capitalize">{activeDirective.action_plan.nature} · </span>
                          ) : null}
                          {activeDirective.action_plan.timeline_days !== null
                            ? `${activeDirective.action_plan.timeline_days} day timeline · `
                            : ""}
                          {activeDirective.action_plan.generation_source === "frozen_rule"
                            ? "Frozen rule"
                            : activeDirective.action_plan.generation_source === "llm"
                              ? `${activeDirective.action_plan.model_used ? `${activeDirective.action_plan.model_used} · ` : ""}Generated in ${activeDirective.action_plan.generation_time_seconds}s`
                              : "Template fallback"}
                        </span>
                      </div>

                      <p className="text-[14px] text-ink-primary leading-relaxed">
                        {activeDirective.action_plan.action}
                      </p>

                      <ol className="space-y-2 text-[13px] text-ink-secondary list-decimal pl-5 leading-relaxed">
                        {activeDirective.action_plan.compliance_steps.map((step, idx) => (
                          <li key={idx}>{step}</li>
                        ))}
                      </ol>
                    </section>
                  )}

                  {/* Reject input drawer */}
                  {showRejectInput && activeDirective.status === "pending" && (
                    <section className="border-l-2 border-verdict-red pl-4 py-1 space-y-2.5 animate-fade-in">
                      <label htmlFor="reject-reason" className="text-[13px] font-medium text-verdict-red block">
                        Reason for rejection (recorded in audit trail)
                      </label>
                      <input
                        id="reject-reason"
                        autoFocus
                        value={rejectReason}
                        onChange={(e) => setRejectReason(e.target.value)}
                        placeholder="Describe what is inaccurate or non-actionable"
                        className="field-control w-full px-3 py-2"
                      />
                      <div className="flex items-center gap-2">
                        <button
                          type="button"
                          onClick={handleReject}
                          disabled={!rejectReason.trim() || saving}
                          className="ts-button-danger"
                        >
                          {saving && <Loader2 size={13} className="animate-spin" />}
                          Confirm rejection
                        </button>
                        <button
                          type="button"
                          onClick={() => setShowRejectInput(false)}
                          className="text-[13px] text-ink-secondary hover:text-ink-primary px-2"
                        >
                          Cancel
                        </button>
                      </div>
                    </section>
                  )}

                  {/* Audit history */}
                  <section className="pt-2 border-t border-bg-border">
                    <button
                      type="button"
                      onClick={() => setShowAuditLogs((v) => !v)}
                      className="w-full flex items-center justify-between text-[13px] text-ink-secondary hover:text-ink-primary py-1"
                    >
                      <span className="inline-flex items-center gap-2 font-medium">
                        <History size={14} />
                        Audit history ({activeDirective.review_logs.length})
                      </span>
                      <span className="text-[12px] text-ink-muted">
                        {showAuditLogs ? "Hide" : "Show"}
                      </span>
                    </button>

                    {showAuditLogs && (
                      <div className="mt-3 divide-y divide-bg-border border-t border-bg-border">
                        {activeDirective.review_logs.length === 0 ? (
                          <p className="py-3 text-[13px] text-ink-muted">
                            No decisions recorded for this directive yet.
                          </p>
                        ) : (
                          activeDirective.review_logs.map((log) => (
                            <div key={log.id} className="py-3 text-[12px] space-y-1">
                              <div className="flex items-center justify-between gap-2">
                                <span className="font-medium text-ink-primary">{log.action}</span>
                                <span className="text-ink-muted tabular-nums">
                                  {formatDateTime(log.timestamp)}
                                </span>
                              </div>
                              <div className="text-ink-secondary">Reviewer: {log.reviewer_id}</div>
                              {log.rejection_reason && (
                                <div className="text-verdict-red">Reason: {log.rejection_reason}</div>
                              )}
                              {log.corrected_value && (
                                <div className="font-mono text-[11px] text-ink-muted break-all">
                                  {JSON.stringify(log.corrected_value)}
                                </div>
                              )}
                            </div>
                          ))
                        )}
                      </div>
                    )}
                  </section>
                </div>
              )}

              {/* Sticky Bottom Decision Bar (always reachable without scrolling) */}
              {activeDirective && activeState && (
                <footer className="flex-shrink-0 border-t border-bg-border bg-bg-secondary px-5 sm:px-7 py-3 flex flex-wrap items-center justify-between gap-3">
                  <div className="text-[13px] text-ink-secondary tabular-nums">
                    <span className="text-ink-primary font-medium">{pendingCount}</span> remaining to
                    review
                    <span className="hidden xl:inline text-ink-muted"> · Keys: J/K step, E edit</span>
                  </div>

                  {activeDirective.status === "pending" && (
                    <div className="flex items-center gap-2.5">
                      <button
                        type="button"
                        onClick={() => {
                          setEditMode(false);
                          setShowRejectInput((v) => !v);
                        }}
                        disabled={saving || editMode}
                        className="ts-button-danger"
                      >
                        Reject
                      </button>
                      <button
                        type="button"
                        onClick={() => {
                          setShowRejectInput(false);
                          setEditMode((v) => !v);
                        }}
                        disabled={saving}
                        className="ts-button-secondary"
                      >
                        {editMode ? "Stop editing" : "Edit fields"}
                      </button>
                      <button
                        type="button"
                        onClick={handleApprove}
                        disabled={saving || editMode}
                        className="ts-button ts-button-verify"
                      >
                        {saving && <Loader2 size={14} className="animate-spin" />}
                        {activeState.edited ? "Save and approve" : "Approve directive"}
                      </button>
                    </div>
                  )}
                </footer>
              )}
            </>
          )}
        </div>
      </div>
    </div>
  );
}
