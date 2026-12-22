"use client";

import { useState, useEffect, useCallback, useRef } from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import {
  Scale,
  Bell,
  Loader2,
  Play,
  CheckCircle2,
  AlertTriangle,
  X,
} from "lucide-react";
import clsx from "clsx";

import { getAlerts, runAlerts, type AlertLogItem } from "@/lib/api";
import type { AlertRunResponse } from "@/lib/types";
import { formatDateTime } from "@/lib/ui-config";

interface NavbarProps {
  overdueCount?: number;
  rightSlot?: React.ReactNode;
}

export default function Navbar({ overdueCount = 0, rightSlot }: NavbarProps) {
  const pathname = usePathname();
  const [alertsOpen, setAlertsOpen] = useState(false);
  const [alerts, setAlerts] = useState<AlertLogItem[]>([]);
  const [loadingAlerts, setLoadingAlerts] = useState(false);
  const [runningAlerts, setRunningAlerts] = useState(false);
  const [runResult, setRunResult] = useState<AlertRunResponse | null>(null);
  const [alertError, setAlertError] = useState<string | null>(null);
  const popoverRef = useRef<HTMLDivElement | null>(null);

  const navItems = [
    { href: "/", label: "Ingest" },
    { href: "/cases", label: "Cases" },
    { href: "/dashboard", label: "Dashboard" },
  ];

  const loadAlerts = useCallback(async () => {
    setLoadingAlerts(true);
    setAlertError(null);
    try {
      const data = await getAlerts();
      setAlerts(data.alerts);
    } catch (err) {
      setAlertError(err instanceof Error ? err.message : "Could not load alert log.");
    } finally {
      setLoadingAlerts(false);
    }
  }, []);

  useEffect(() => {
    if (alertsOpen) loadAlerts();
  }, [alertsOpen, loadAlerts]);

  useEffect(() => {
    function handleOutside(event: MouseEvent) {
      if (popoverRef.current && !popoverRef.current.contains(event.target as Node)) {
        setAlertsOpen(false);
      }
    }
    function handleKey(event: KeyboardEvent) {
      if (event.key === "Escape") setAlertsOpen(false);
    }
    if (alertsOpen) {
      document.addEventListener("mousedown", handleOutside);
      document.addEventListener("keydown", handleKey);
    }
    return () => {
      document.removeEventListener("mousedown", handleOutside);
      document.removeEventListener("keydown", handleKey);
    };
  }, [alertsOpen]);

  async function handleRunAlerts() {
    setRunningAlerts(true);
    setAlertError(null);
    setRunResult(null);
    try {
      const result = await runAlerts();
      setRunResult(result);
      await loadAlerts();
    } catch (err) {
      setAlertError(err instanceof Error ? err.message : "Alert check failed.");
    } finally {
      setRunningAlerts(false);
    }
  }

  return (
    <header className="h-14 border-b border-bg-border bg-bg-secondary/95 backdrop-blur-md sticky top-0 z-50 px-3 sm:px-7 flex items-center gap-2 sm:gap-6">
      <Link href="/" className="flex items-center gap-1.5 sm:gap-2 text-ink-primary flex-shrink-0">
        <Scale size={16} strokeWidth={1.8} className="text-amber-glow" />
        <span className="text-[14px] sm:text-[15px] font-semibold tracking-[-0.02em]">
          AdhikarAI
        </span>
      </Link>

      <nav className="flex items-center h-full gap-0.5 sm:gap-1 min-w-0" aria-label="Primary navigation">
        {navItems.map(({ href, label }) => {
          const isActive =
            href === "/"
              ? pathname === "/"
              : pathname === href || pathname.startsWith(`${href}/`);
          return (
            <Link
              key={href}
              href={href}
              className={clsx(
                "relative h-full px-2 sm:px-3 flex items-center text-[13px] sm:text-[14px] font-medium transition-colors whitespace-nowrap",
                isActive ? "text-ink-primary" : "text-ink-secondary hover:text-ink-primary"
              )}
            >
              {label}
              {isActive && (
                <span
                  aria-hidden="true"
                  className="absolute bottom-0 left-2 right-2 sm:left-3 sm:right-3 h-[2px] bg-amber-glow"
                />
              )}
            </Link>
          );
        })}
      </nav>

      <div className="ml-auto flex items-center gap-1.5 sm:gap-3 flex-shrink-0">
        {rightSlot}

        <div className="relative" ref={popoverRef}>
          <button
            type="button"
            onClick={() => setAlertsOpen((open) => !open)}
            className={clsx(
              "relative h-9 px-2 sm:px-2.5 rounded-lg inline-flex items-center gap-1.5 text-[13px] font-medium transition-colors border flex-shrink-0",
              alertsOpen
                ? "bg-bg-elevated border-bg-border-light text-ink-primary"
                : "border-transparent text-ink-secondary hover:text-ink-primary hover:bg-bg-elevated/70"
            )}
            aria-label="Open deadline alerts"
            aria-expanded={alertsOpen}
          >
            <Bell size={15} strokeWidth={1.8} />
            <span className="hidden sm:inline">Alerts</span>
            {overdueCount > 0 && (
              <span className="tabular-nums text-[12px] font-semibold text-verdict-red">
                {overdueCount}
              </span>
            )}
          </button>

          {alertsOpen && (
            <div
              className="absolute right-0 mt-2 w-[360px] max-w-[calc(100vw-2rem)] bg-bg-surface border border-bg-border-light rounded-xl shadow-[0_24px_60px_rgba(0,0,0,0.55)] overflow-hidden z-50 animate-fade-in"
              role="dialog"
              aria-label="Deadline alerts"
            >
              <div className="flex items-start justify-between px-4 py-3.5 border-b border-bg-border">
                <div>
                  <h2 className="text-[14px] font-semibold text-ink-primary">Deadline alerts</h2>
                  <p className="text-[12px] text-ink-secondary mt-0.5">
                    Verified directives due within 7 days (appealed orders skipped).
                  </p>
                </div>
                <button
                  type="button"
                  onClick={() => setAlertsOpen(false)}
                  className="p-1 text-ink-muted hover:text-ink-primary rounded"
                  aria-label="Close alerts"
                >
                  <X size={15} />
                </button>
              </div>

              <div className="p-3.5 border-b border-bg-border space-y-2.5">
                <button
                  type="button"
                  onClick={handleRunAlerts}
                  disabled={runningAlerts}
                  className="ts-button w-full"
                >
                  {runningAlerts ? <Loader2 size={14} className="animate-spin" /> : <Play size={13} />}
                  {runningAlerts ? "Checking deadlines..." : "Run alert check"}
                </button>

                {runResult && (
                  <div className="text-[12px] text-ink-secondary flex items-start gap-2 pt-0.5">
                    <CheckCircle2 size={14} className="text-verdict-green flex-shrink-0 mt-0.5" />
                    <div className="tabular-nums">
                      <span className="text-ink-primary font-medium">
                        {runResult.targets_found} eligible
                      </span>
                      {" · "}
                      {runResult.alerts_sent} sent, {runResult.alerts_simulated} simulated,{" "}
                      {runResult.alerts_failed} failed, {runResult.skipped_already_sent} skipped
                    </div>
                  </div>
                )}

                {alertError && (
                  <div className="text-[12px] text-verdict-red flex items-start gap-1.5">
                    <AlertTriangle size={14} className="flex-shrink-0 mt-0.5" />
                    <span>{alertError}</span>
                  </div>
                )}
              </div>

              <div className="max-h-64 overflow-y-auto divide-y divide-bg-border">
                {loadingAlerts ? (
                  <div className="py-8 flex items-center justify-center text-ink-secondary text-[13px] gap-2">
                    <Loader2 size={14} className="animate-spin" />
                    Loading alert log...
                  </div>
                ) : alerts.length === 0 ? (
                  <div className="py-8 text-center text-ink-muted text-[13px]">
                    No alerts sent yet.
                  </div>
                ) : (
                  alerts.slice(0, 12).map((alert) => (
                    <div key={alert.id} className="px-4 py-3 text-[12px] space-y-0.5">
                      <div className="flex items-center justify-between gap-2">
                        <span className="font-mono text-ink-primary truncate">
                          {alert.case_number || "Case"} · {alert.directive_code || `DIR-${alert.directive_id}`}
                        </span>
                        <span
                          className={clsx(
                            "text-[11px] font-medium capitalize flex-shrink-0",
                            alert.status === "sent"
                              ? "text-verdict-green"
                              : alert.status === "failed"
                                ? "text-verdict-red"
                                : "text-amber-glow"
                          )}
                        >
                          {alert.status}
                        </span>
                      </div>
                      <div className="text-ink-secondary truncate tabular-nums">
                        {alert.department || "Unassigned"} · due {alert.deadline || "not set"}
                      </div>
                      <div className="text-ink-muted text-[11px] tabular-nums">
                        {formatDateTime(alert.sent_at)}
                      </div>
                    </div>
                  ))
                )}
              </div>
            </div>
          )}
        </div>
      </div>
    </header>
  );
}
