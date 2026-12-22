"use client";

import { getConfidenceConfig } from "@/lib/ui-config";

interface ConfidenceBarProps {
  score: number | null | undefined;
  label?: string;
  showLabel?: boolean;
}

export default function ConfidenceBar({
  score,
  label,
  showLabel = true,
}: ConfidenceBarProps) {
  const valid = typeof score === "number" && !Number.isNaN(score);
  const clamped = valid ? Math.max(0, Math.min(1, score)) : 0;
  const cfg = getConfidenceConfig(score);
  const pct = Math.round(clamped * 100);

  return (
    <div className="space-y-1.5">
      {showLabel && (
        <div className="flex items-center justify-between gap-3 text-[12px]">
          <span className="text-ink-secondary">{label ?? cfg.label}</span>
          <span className="tabular-nums font-medium text-ink-primary">
            {valid ? `${pct}%` : "—"}
          </span>
        </div>
      )}
      <div className="h-[3px] bg-bg-elevated rounded-full overflow-hidden">
        <div
          className="h-full rounded-full transition-[width] duration-300 ease-out"
          style={{
            width: valid ? `${pct}%` : "0%",
            backgroundColor: cfg.color,
          }}
        />
      </div>
    </div>
  );
}

export function ConfidenceBadge({ score }: { score: number | null | undefined }) {
  const valid = typeof score === "number" && !Number.isNaN(score);
  const cfg = getConfidenceConfig(score);
  const pct = valid ? `${Math.round(score * 100)}%` : "—";

  return (
    <span
      className="inline-flex items-center gap-1.5 text-[13px] font-medium tabular-nums"
      style={{ color: valid ? "#e8ecf2" : "#6f7989" }}
      title={`AI extraction confidence: ${cfg.label}`}
    >
      <span
        aria-hidden="true"
        className="w-1.5 h-1.5 rounded-full flex-shrink-0"
        style={{ backgroundColor: cfg.color }}
      />
      {pct}
    </span>
  );
}
