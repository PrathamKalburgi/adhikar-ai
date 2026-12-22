"use client";

import { useState, useEffect, useRef, useCallback } from "react";
import {
  ChevronLeft,
  ChevronRight,
  ZoomIn,
  ZoomOut,
  Maximize2,
  Minimize2,
  Loader2,
  AlertCircle,
  Crosshair,
} from "lucide-react";
import type { BackendCaseData, BackendDirective } from "@/lib/types";
import { getPdfUrl } from "@/lib/api";

interface PdfViewerProps {
  extraction: BackendCaseData;
  activeDirective: BackendDirective | null;
}

interface HighlightBox {
  leftPct: number;
  topPct: number;
  widthPct: number;
  heightPct: number;
}

type PdfDocumentProxy = import("pdfjs-dist").PDFDocumentProxy;

function normalizeForMatch(text: string): string {
  return text.toLowerCase().replace(/[^a-z0-9]+/g, " ").trim();
}

export default function PdfViewer({ extraction, activeDirective }: PdfViewerProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const renderTaskRef = useRef<{ cancel: () => void } | null>(null);

  const [pdfDoc, setPdfDoc] = useState<PdfDocumentProxy | null>(null);
  const [totalPages, setTotalPages] = useState<number>(extraction.page_count || 1);
  const [currentPage, setCurrentPage] = useState<number>(activeDirective?.source_page || 1);
  const [pageDraft, setPageDraft] = useState<string>(String(activeDirective?.source_page || 1));
  const [zoom, setZoom] = useState<number>(1.05);
  const [expanded, setExpanded] = useState(false);

  const [loadingPdf, setLoadingPdf] = useState(true);
  const [renderingPage, setRenderingPage] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [highlights, setHighlights] = useState<HighlightBox[]>([]);
  const [matchFound, setMatchFound] = useState(false);

  const pdfUrl = getPdfUrl(extraction.pdf_url);

  useEffect(() => {
    setPageDraft(String(currentPage));
  }, [currentPage]);

  useEffect(() => {
    let cancelled = false;
    let activeDoc: PdfDocumentProxy | null = null;

    async function load() {
      if (!pdfUrl) {
        setLoadingPdf(false);
        setLoadError("No PDF file is attached to this case.");
        return;
      }

      setLoadingPdf(true);
      setLoadError(null);
      setPdfDoc(null);

      try {
        const pdfjs = await import("pdfjs-dist");
        pdfjs.GlobalWorkerOptions.workerSrc = "/pdf.worker.min.mjs";

        const doc = await pdfjs.getDocument({ url: pdfUrl }).promise;
        if (cancelled) {
          await doc.destroy();
          return;
        }
        activeDoc = doc;
        setPdfDoc(doc);
        setTotalPages(doc.numPages);
        setCurrentPage((prev) => {
          const target = activeDirective?.source_page || prev || 1;
          return Math.min(Math.max(1, target), doc.numPages);
        });
      } catch (err) {
        if (!cancelled) {
          setLoadError(
            err instanceof Error
              ? `Could not load PDF: ${err.message}`
              : "Could not load judgment PDF."
          );
        }
      } finally {
        if (!cancelled) setLoadingPdf(false);
      }
    }

    load();
    return () => {
      cancelled = true;
      if (renderTaskRef.current) {
        renderTaskRef.current.cancel();
        renderTaskRef.current = null;
      }
      if (activeDoc) {
        activeDoc.destroy().catch(() => undefined);
      }
    };
    // Keyed strictly on pdfUrl so switching directives keeps the loaded document in memory
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [pdfUrl]);

  useEffect(() => {
    if (activeDirective?.source_page && totalPages >= 1) {
      setCurrentPage(Math.min(Math.max(1, activeDirective.source_page), totalPages));
    }
  }, [activeDirective?.id, activeDirective?.source_page, totalPages]);

  const computeTextHighlights = useCallback(
    async (
      page: import("pdfjs-dist").PDFPageProxy,
      viewport: import("pdfjs-dist").PageViewport
    ) => {
      if (!activeDirective || currentPage !== activeDirective.source_page) {
        setHighlights([]);
        setMatchFound(false);
        return;
      }

      const rawNeedle = activeDirective.source_quote || activeDirective.directive_text || "";
      const needleTokens = normalizeForMatch(rawNeedle).split(" ").filter((t) => t.length >= 4);
      if (needleTokens.length === 0) {
        setHighlights([]);
        setMatchFound(false);
        return;
      }

      const uniqueTokens = new Set(needleTokens.slice(0, 14));
      const textContent = await page.getTextContent();
      const boxes: HighlightBox[] = [];

      for (const item of textContent.items) {
        if (!("str" in item) || !item.str.trim()) continue;
        const itemNorm = normalizeForMatch(item.str);
        if (!itemNorm) continue;

        const words = itemNorm.split(" ");
        const hitCount = words.filter((w) => w.length >= 4 && uniqueTokens.has(w)).length;
        if (
          hitCount >= 2 ||
          (itemNorm.length >= 16 && normalizeForMatch(rawNeedle).includes(itemNorm))
        ) {
          const [x, y] = viewport.convertToViewportPoint(item.transform[4], item.transform[5]);
          const itemHeight = Math.max(10, Math.abs(item.height || 10) * viewport.scale);
          const itemWidth = Math.max(20, (item.width || 60) * viewport.scale);

          boxes.push({
            leftPct: Math.max(0, (x / viewport.width) * 100),
            topPct: Math.max(0, ((y - itemHeight) / viewport.height) * 100),
            widthPct: Math.min(100, (itemWidth / viewport.width) * 100),
            heightPct: Math.min(100, ((itemHeight * 1.28) / viewport.height) * 100),
          });
        }
      }

      setHighlights(boxes);
      setMatchFound(boxes.length > 0);
    },
    [activeDirective, currentPage]
  );

  useEffect(() => {
    let cancelled = false;

    async function render() {
      if (!pdfDoc || !canvasRef.current) return;

      if (renderTaskRef.current) {
        renderTaskRef.current.cancel();
        renderTaskRef.current = null;
      }

      setRenderingPage(true);
      try {
        const page = await pdfDoc.getPage(currentPage);
        if (cancelled || !canvasRef.current) return;

        const baseViewport = page.getViewport({ scale: 1 });
        const containerWidth = containerRef.current
          ? Math.max(300, containerRef.current.clientWidth - 48)
          : 560;
        const fitScale = Math.min(1.5, containerWidth / baseViewport.width);
        const viewport = page.getViewport({ scale: fitScale * zoom });

        const dpr = typeof window !== "undefined" ? window.devicePixelRatio || 1 : 1;
        const canvas = canvasRef.current;
        canvas.width = Math.floor(viewport.width * dpr);
        canvas.height = Math.floor(viewport.height * dpr);
        canvas.style.width = `${Math.floor(viewport.width)}px`;
        canvas.style.height = `${Math.floor(viewport.height)}px`;

        const ctx = canvas.getContext("2d");
        if (!ctx) return;
        ctx.setTransform(dpr, 0, 0, dpr, 0, 0);

        const task = page.render({ canvas, canvasContext: ctx, viewport });
        renderTaskRef.current = task;
        await task.promise;
        if (!cancelled) {
          await computeTextHighlights(page, viewport);
        }
      } catch (err) {
        const name = (err as { name?: string })?.name;
        if (name !== "RenderingCancelledException" && !cancelled) {
          setLoadError("Could not render this page.");
        }
      } finally {
        if (!cancelled) setRenderingPage(false);
      }
    }

    render();
    return () => {
      cancelled = true;
    };
  }, [pdfDoc, currentPage, zoom, expanded, computeTextHighlights]);

  const handlePageSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    const parsed = Number(pageDraft);
    if (!Number.isNaN(parsed) && parsed >= 1) {
      setCurrentPage(Math.min(totalPages, Math.max(1, Math.round(parsed))));
    } else {
      setPageDraft(String(currentPage));
    }
  };

  const onSourcePage =
    Boolean(activeDirective?.source_page) && currentPage === activeDirective?.source_page;

  return (
    <div
      className={
        expanded
          ? "fixed inset-0 z-50 flex flex-col bg-[#06080b]"
          : "flex flex-col h-full bg-[#06080b]"
      }
    >
      {/* Quiet toolbar */}
      <div className="flex items-center justify-between gap-3 px-4 h-11 border-b border-bg-border bg-bg-secondary flex-shrink-0">
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={() => setCurrentPage((p) => Math.max(1, p - 1))}
            disabled={currentPage <= 1 || loadingPdf}
            className="p-1.5 rounded text-ink-secondary hover:text-ink-primary hover:bg-bg-elevated disabled:opacity-30 transition-colors"
            aria-label="Previous page"
          >
            <ChevronLeft size={14} />
          </button>

          <form onSubmit={handlePageSubmit} className="inline-flex items-center gap-1.5 text-[12px] text-ink-secondary tabular-nums">
            <input
              type="text"
              inputMode="numeric"
              value={pageDraft}
              onChange={(e) => setPageDraft(e.target.value)}
              onBlur={handlePageSubmit}
              aria-label="Jump to page number"
              className="w-10 h-6 text-center rounded bg-bg-elevated border border-bg-border text-ink-primary text-[12px] tabular-nums"
            />
            <span className="text-ink-muted">of {totalPages}</span>
          </form>

          <button
            type="button"
            onClick={() => setCurrentPage((p) => Math.min(totalPages, p + 1))}
            disabled={currentPage >= totalPages || loadingPdf}
            className="p-1.5 rounded text-ink-secondary hover:text-ink-primary hover:bg-bg-elevated disabled:opacity-30 transition-colors"
            aria-label="Next page"
          >
            <ChevronRight size={14} />
          </button>
        </div>

        <div className="flex items-center gap-1">
          <button
            type="button"
            onClick={() => setZoom((z) => Math.max(0.6, Number((z - 0.15).toFixed(2))))}
            className="p-1.5 rounded text-ink-secondary hover:text-ink-primary hover:bg-bg-elevated transition-colors"
            aria-label="Zoom out"
          >
            <ZoomOut size={14} />
          </button>
          <button
            type="button"
            onClick={() => setZoom(1.05)}
            className="text-[12px] text-ink-secondary hover:text-ink-primary px-1.5 tabular-nums min-w-[46px]"
            title="Reset zoom"
          >
            {Math.round(zoom * 100)}%
          </button>
          <button
            type="button"
            onClick={() => setZoom((z) => Math.min(2.2, Number((z + 0.15).toFixed(2))))}
            className="p-1.5 rounded text-ink-secondary hover:text-ink-primary hover:bg-bg-elevated transition-colors"
            aria-label="Zoom in"
          >
            <ZoomIn size={14} />
          </button>
          <span className="w-px h-4 bg-bg-border mx-1.5" />
          <button
            type="button"
            onClick={() => setExpanded((e) => !e)}
            className="p-1.5 rounded text-ink-secondary hover:text-ink-primary hover:bg-bg-elevated transition-colors"
            aria-label={expanded ? "Exit full screen" : "Expand PDF"}
          >
            {expanded ? <Minimize2 size={14} /> : <Maximize2 size={14} />}
          </button>
        </div>
      </div>

      {/* Document stage */}
      <div ref={containerRef} className="flex-1 overflow-auto p-6 flex justify-center items-start">
        {loadingPdf ? (
          <div className="w-full max-w-[540px] h-[680px] rounded shimmer flex flex-col items-center justify-center gap-3">
            <Loader2 size={22} className="animate-spin text-amber-glow" />
            <span className="text-[13px] text-ink-secondary">Loading source PDF...</span>
          </div>
        ) : loadError ? (
          <div className="max-w-sm my-auto text-center space-y-3 p-6">
            <AlertCircle size={22} className="text-verdict-red mx-auto" />
            <p className="text-[14px] font-medium text-ink-primary">PDF preview unavailable</p>
            <p className="text-[13px] text-ink-secondary">{loadError}</p>
            {pdfUrl && (
              <a
                href={pdfUrl}
                target="_blank"
                rel="noopener noreferrer"
                className="ts-button-secondary mt-1"
              >
                Open PDF in new tab
              </a>
            )}
          </div>
        ) : (
          <div className="relative bg-white rounded-[2px] shadow-[0_6px_14px_rgba(0,0,0,0.45),0_26px_60px_rgba(0,0,0,0.5)]">
            <canvas ref={canvasRef} className="block rounded-[2px]" />

            {onSourcePage &&
              highlights.map((box, idx) => (
                <div
                  key={idx}
                  aria-hidden="true"
                  className="pointer-events-none absolute"
                  style={{
                    left: `${box.leftPct}%`,
                    top: `${box.topPct}%`,
                    width: `${box.widthPct}%`,
                    height: `${box.heightPct}%`,
                    backgroundColor: "rgba(232, 157, 36, 0.28)",
                    borderBottom: "2px solid rgba(232, 157, 36, 0.9)",
                  }}
                />
              ))}

            {renderingPage && (
              <div className="absolute inset-0 bg-black/15 flex items-center justify-center pointer-events-none">
                <Loader2 size={20} className="animate-spin text-amber-glow" />
              </div>
            )}
          </div>
        )}
      </div>

      {/* Footer source link */}
      <div className="px-4 h-10 border-t border-bg-border bg-bg-secondary flex items-center justify-between gap-3 flex-shrink-0 text-[12px]">
        <div className="flex items-center gap-3 min-w-0">
          {activeDirective?.source_page ? (
            <button
              type="button"
              onClick={() =>
                setCurrentPage(Math.min(Math.max(1, activeDirective.source_page || 1), totalPages))
              }
              className="inline-flex items-center gap-1.5 text-amber-glow hover:underline font-medium tabular-nums flex-shrink-0"
            >
              <Crosshair size={13} />
              Jump to page {activeDirective.source_page}
            </button>
          ) : (
            <span className="text-ink-muted">No source page mapped</span>
          )}

          {onSourcePage && (
            <span className="text-ink-secondary truncate">
              {matchFound
                ? `${highlights.length} highlight${highlights.length !== 1 ? "s" : ""} matched for ${activeDirective?.directive_code}`
                : `Showing source page for ${activeDirective?.directive_code}`}
            </span>
          )}
        </div>

        {pdfUrl && (
          <a
            href={pdfUrl}
            target="_blank"
            rel="noopener noreferrer"
            className="text-ink-secondary hover:text-ink-primary transition-colors flex-shrink-0"
          >
            Open original
          </a>
        )}
      </div>
    </div>
  );
}
