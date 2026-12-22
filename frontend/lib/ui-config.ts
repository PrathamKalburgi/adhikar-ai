import type { ComplianceStatus, UrgencyLevel } from "./types";

export function getConfidenceConfig(score: number | null | undefined) {
  if (score === null || score === undefined || Number.isNaN(score)) {
    return { color: "#6f7989", bg: "rgba(111,121,137,0.12)", label: "Unknown" };
  }
  if (score >= 0.85) {
    return { color: "#2dd4bf", bg: "rgba(45,212,191,0.10)", label: "High confidence" };
  }
  if (score >= 0.6) {
    return { color: "#e8b44c", bg: "rgba(232,180,76,0.10)", label: "Medium confidence" };
  }
  return { color: "#f27474", bg: "rgba(242,116,116,0.10)", label: "Low confidence" };
}

/**
 * Parse YYYY-MM-DD in local calendar time to avoid UTC off-by-one shifts.
 * Returns null when no deadline is set.
 */
export function calculateDaysLeft(deadlineIso: string | null | undefined): number | null {
  if (!deadlineIso) return null;
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(deadlineIso.trim());
  if (!match) return null;
  const target = new Date(Number(match[1]), Number(match[2]) - 1, Number(match[3]));
  if (Number.isNaN(target.getTime())) return null;

  const now = new Date();
  const todayLocal = new Date(now.getFullYear(), now.getMonth(), now.getDate());
  return Math.round((target.getTime() - todayLocal.getTime()) / (1000 * 60 * 60 * 24));
}

export function getUrgencyConfig(urgency: UrgencyLevel) {
  switch (urgency) {
    case "overdue":
      return {
        color: "#f27474",
        bg: "rgba(242,116,116,0.10)",
        border: "rgba(242,116,116,0.28)",
        label: "Overdue",
      };
    case "critical":
      return {
        color: "#f59e5b",
        bg: "rgba(245,158,91,0.10)",
        border: "rgba(245,158,91,0.28)",
        label: "Due within 3 days",
      };
    case "upcoming":
      return {
        color: "#e8b44c",
        bg: "rgba(232,180,76,0.10)",
        border: "rgba(232,180,76,0.26)",
        label: "Due within 7 days",
      };
    case "frozen":
      return {
        color: "#7ab8f5",
        bg: "rgba(122,184,245,0.10)",
        border: "rgba(122,184,245,0.28)",
        label: "Frozen by appeal",
      };
    case "on_track":
      return {
        color: "#2dd4bf",
        bg: "rgba(45,212,191,0.10)",
        border: "rgba(45,212,191,0.26)",
        label: "On track",
      };
    case "none":
    default:
      return {
        color: "#6f7989",
        bg: "rgba(111,121,137,0.08)",
        border: "rgba(111,121,137,0.22)",
        label: "No deadline",
      };
  }
}

export function getDaysLeftConfig(days: number | null, appealFlag = false) {
  if (appealFlag) return getUrgencyConfig("frozen");
  if (days === null) return getUrgencyConfig("none");
  if (days < 0) return { ...getUrgencyConfig("overdue"), label: `Overdue ${Math.abs(days)}d` };
  if (days === 0) return { ...getUrgencyConfig("critical"), label: "Due today" };
  if (days <= 3) return { ...getUrgencyConfig("critical"), label: `${days}d left` };
  if (days <= 7) return { ...getUrgencyConfig("upcoming"), label: `${days}d left` };
  return { ...getUrgencyConfig("on_track"), label: `${days}d left` };
}

export function getComplianceStatusConfig(status: ComplianceStatus | string) {
  switch (status) {
    case "complied":
      return { label: "Complied", dot: "#2dd4bf", text: "text-verdict-green" };
    case "in_progress":
      return { label: "In progress", dot: "#e89d24", text: "text-amber-glow" };
    case "verified":
      return { label: "Verified", dot: "#7ab8f5", text: "text-verdict-blue" };
    case "overdue":
      return { label: "Overdue", dot: "#f27474", text: "text-verdict-red" };
    case "rejected":
      return { label: "Rejected", dot: "#f27474", text: "text-verdict-red" };
    case "pending_review":
    default:
      return { label: "Pending review", dot: "#e8b44c", text: "text-verdict-yellow" };
  }
}

export function getCaseStatusConfig(status: string) {
  switch (status) {
    case "verified":
      return { label: "Verified", dot: "#2dd4bf", text: "text-verdict-green" };
    case "partially_reviewed":
      return { label: "In review", dot: "#e89d24", text: "text-amber-glow" };
    case "rejected":
      return { label: "All rejected", dot: "#f27474", text: "text-verdict-red" };
    case "pending_review":
    default:
      return { label: "Pending review", dot: "#e8b44c", text: "text-ink-secondary" };
  }
}

export function formatShortDate(iso: string | null | undefined): string {
  if (!iso) return "—";
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(iso.trim());
  const d = match
    ? new Date(Number(match[1]), Number(match[2]) - 1, Number(match[3]))
    : new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleDateString("en-IN", {
    day: "numeric",
    month: "short",
    year: "numeric",
  });
}

export function formatDateTime(iso: string | null | undefined): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString("en-IN", {
    day: "numeric",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
  });
}
