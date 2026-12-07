import React, { useEffect, useRef, useState } from "react";
import { ExportFormat, TranscriptSegment } from "../types/transcription";
import {
  buildTranscriptExport,
  triggerArtifactDownload,
} from "../services/transcriptExport";
import { renderRichText } from "../services/richText";
import { formatDuration } from "./StatusIndicator";

interface TranscriptViewerProps {
  finalSegments: TranscriptSegment[];
  partialSegment: TranscriptSegment | null;
  isCatchingUp: boolean;
  viewMode?: "grab" | "live";
  statusText?: string;
  meetingTitle?: string;
  isCompleted?: boolean;
  onStatusChange?: (status: string) => void;
  onClearTranscript: () => void;
}

export function formatTranscriptForExport(
  finalSegments: TranscriptSegment[],
  partialSegment: TranscriptSegment | null
): string {
  const formatLine = (seg: TranscriptSegment): string => {
    const showTs = seg.hasTimestamp !== false;
    const ts = showTs
      ? seg.timestampLabel ||
        `${formatDuration(seg.startTime)} - ${formatDuration(seg.endTime)}`
      : null;
    const tsPart = ts ? `[${ts}] ` : "";
    const speakerPart = seg.speaker ? `${seg.speaker}: ` : "";
    return `${tsPart}${speakerPart}${seg.text}`;
  };
  const lines = finalSegments.map(formatLine);
  if (partialSegment && partialSegment.text.trim()) {
    lines.push(formatLine(partialSegment));
  }
  return lines.join("\n");
}

function segmentTime(seg: TranscriptSegment): string | null {
  return seg.hasTimestamp !== false
    ? seg.timestampLabel || formatDuration(seg.startTime)
    : null;
}

function speakerColor(name: string): string {
  const palette = ["#5b5fc7", "#0f766e", "#b45309", "#be185d", "#1d4ed8", "#7c3aed", "#15803d", "#c2410c"];
  let h = 0;
  for (let i = 0; i < name.length; i += 1) h = (h * 31 + name.charCodeAt(i)) >>> 0;
  return palette[h % palette.length];
}

function groupBySpeakerAndTime(segs: TranscriptSegment[]) {
  const groups: {
    speaker: string | null;
    time: string | null;
    items: TranscriptSegment[];
  }[] = [];
  for (const seg of segs) {
    const speaker = seg.speaker ?? null;
    const time = segmentTime(seg);
    const last = groups[groups.length - 1];
    if (last && last.speaker === speaker && last.time === time) {
      last.items.push(seg);
    } else {
      groups.push({ speaker, time, items: [seg] });
    }
  }
  return groups;
}

function speakerInitials(name: string): string {
  const parts = name.replace(/[^\p{L}\p{N}\s]/gu, "").trim().split(/\s+/).filter(Boolean);
  if (parts.length === 0) return "?";
  if (parts.length === 1) return parts[0].slice(0, 2).toUpperCase();
  return (parts[0][0] + parts[parts.length - 1][0]).toUpperCase();
}

export const TranscriptViewer: React.FC<TranscriptViewerProps> = ({
  finalSegments,
  partialSegment,
  isCatchingUp,
  viewMode = "live",
  statusText = "Ready",
  meetingTitle = "Meeting Transcript",
  isCompleted = true,
  onStatusChange,
  onClearTranscript,
}) => {
  const [autoScroll, setAutoScroll] = useState(viewMode !== "grab");
  const [copied, setCopied] = useState(false);
  const [confirmClear, setConfirmClear] = useState(false);
  const [exportFormat, setExportFormat] = useState<ExportFormat>("txt");
  const [exportError, setExportError] = useState<string | null>(null);
  const [exportWarning, setExportWarning] = useState<string | null>(null);
  const scrollContainerRef = useRef<HTMLDivElement | null>(null);
  const prevViewModeRef = useRef(viewMode);

  const hasContent =
    finalSegments.length > 0 || Boolean(partialSegment && partialSegment.text.trim());

  useEffect(() => {
    if (viewMode === "grab") {
      setAutoScroll(false);
      if (scrollContainerRef.current) {
        scrollContainerRef.current.scrollTop = 0;
      }
    } else {
      setAutoScroll(true);
    }
  }, [viewMode]);

  useEffect(() => {
    const el = scrollContainerRef.current;
    if (!el) return;

    if (viewMode === "grab" && !autoScroll) {
      el.scrollTop = 0;
    } else if (autoScroll && (viewMode === "live" || prevViewModeRef.current === "grab")) {
      el.scrollTop = el.scrollHeight;
    }
    prevViewModeRef.current = viewMode;
  }, [finalSegments, partialSegment, autoScroll, viewMode]);

  const handleCopy = async () => {
    const text = formatTranscriptForExport(finalSegments, partialSegment);
    if (!text) {
      return;
    }
    try {
      await navigator.clipboard.writeText(text);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 2000);
    } catch {
      // Fallback for non-HTTPS contexts
      const textarea = document.createElement("textarea");
      textarea.value = text;
      document.body.appendChild(textarea);
      textarea.select();
      document.execCommand("copy");
      document.body.removeChild(textarea);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 2000);
    }
  };

  const handleDownload = () => {
    setExportError(null);
    setExportWarning(null);
    const segmentsToExport =
      partialSegment && partialSegment.text.trim()
        ? [...finalSegments, partialSegment]
        : finalSegments;
    if (segmentsToExport.length === 0) {
      setExportError("No transcript segments are available to download yet.");
      return;
    }

    try {
      const artifact = buildTranscriptExport({
        format: exportFormat,
        entries: segmentsToExport.map((seg) => ({
          speaker: seg.speaker ?? null,
          timestamp: seg.timestampLabel || formatDuration(seg.startTime),
          startTime: seg.startTime,
          endTime: seg.endTime,
          text: seg.text,
        })),
        meetingTitle: meetingTitle || "Meeting Transcript",
        extractedAt: new Date().toISOString(),
        sourceType: "transcript_capture",
        completed: isCompleted,
      });
      if (artifact.warnings.length > 0) {
        setExportWarning(artifact.warnings.join(" "));
      }
      triggerArtifactDownload(artifact);
      onStatusChange?.(`Downloaded ${artifact.filename}`);
    } catch (err) {
      setExportError(
        err instanceof Error ? err.message : "Failed to export transcript."
      );
    }
  };

  const handleConfirmClear = () => {
    setConfirmClear(false);
    setExportError(null);
    setExportWarning(null);
    onClearTranscript();
  };

  return (
    <section className="transcript-panel" aria-label="Transcript">
      <div className="transcript-toolbar">
        <div className="transcript-title-group">
          <h2>Transcript</h2>
          <span className="segment-count">
            {finalSegments.length} {finalSegments.length === 1 ? "segment" : "segments"}
          </span>
          <div className="teams-status-pill" role="status">
            <span className="status-label">Status:</span>{" "}
            <strong>{statusText}</strong>
          </div>
          {isCatchingUp && (
            <span className="catching-up-inline">Processing buffered audio...</span>
          )}
        </div>

        <div className="transcript-controls">
          <label className="autoscroll-toggle">
            <input
              type="checkbox"
              checked={autoScroll}
              onChange={(e) => setAutoScroll(e.target.checked)}
            />
            Auto-scroll
          </label>

          <button
            type="button"
            className="btn btn-secondary"
            onClick={() => void handleCopy()}
            disabled={!hasContent}
          >
            {copied ? "Copied!" : "Copy"}
          </button>

          <select
            value={exportFormat}
            onChange={(e) => setExportFormat(e.target.value as ExportFormat)}
            aria-label="Download Format"
            className="format-select"
          >
            <option value="txt">TXT (.txt)</option>
            <option value="vtt">WebVTT (.vtt)</option>
            <option value="srt">SubRip (.srt)</option>
            <option value="json">JSON (.json)</option>
          </select>

          <button
            type="button"
            className="btn btn-secondary"
            onClick={handleDownload}
            disabled={!hasContent}
          >
            Download Transcript
          </button>

          {!confirmClear ? (
            <button
              type="button"
              className="btn btn-ghost"
              onClick={() => setConfirmClear(true)}
              disabled={!hasContent}
            >
              Clear
            </button>
          ) : (
            <div className="confirm-clear-group">
              <span className="confirm-label">Clear all?</span>
              <button
                type="button"
                className="btn btn-danger btn-sm"
                onClick={handleConfirmClear}
              >
                Confirm
              </button>
              <button
                type="button"
                className="btn btn-ghost btn-sm"
                onClick={() => setConfirmClear(false)}
              >
                Cancel
              </button>
            </div>
          )}
        </div>
      </div>

      {exportError && (
        <div className="alert alert-error" role="alert" style={{ margin: "10px 18px 0" }}>
          <strong>Error:</strong> {exportError}
        </div>
      )}

      {exportWarning && (
        <div className="alert alert-warning" role="status" style={{ margin: "10px 18px 0" }}>
          {exportWarning}
        </div>
      )}

      <div className="transcript-body" ref={scrollContainerRef}>
        {!hasContent ? (
          <div className="transcript-empty">
            <p>Transcript will appear here in real time once meeting audio is captured.</p>
          </div>
        ) : (
          viewMode === "grab" ? (
            <div className="transcript-list teams-style">
              {groupBySpeakerAndTime(finalSegments).map((group) => {
                const accent = group.speaker ? speakerColor(group.speaker) : "#2563eb";
                const combinedText = group.items
                  .map((seg) => seg.text.trim())
                  .filter(Boolean)
                  .join("\n\n");
                return (
                  <article key={group.items[0].segmentId} className="teams-block">
                    {group.speaker ? (
                      <span
                        className="teams-avatar"
                        style={{ background: accent }}
                        aria-hidden="true"
                      >
                        {speakerInitials(group.speaker)}
                      </span>
                    ) : (
                      <span className="teams-avatar-spacer" />
                    )}
                    <div className="teams-block-body">
                      {(group.speaker || group.time) && (
                        <header className="teams-entry-header">
                          {group.speaker && (
                            <span
                              className="speaker-highlight-badge"
                              style={{
                                color: accent,
                                borderColor: `${accent}40`,
                                backgroundColor: `${accent}14`,
                              }}
                            >
                              <strong className="teams-speaker">{group.speaker}</strong>
                            </span>
                          )}
                          {group.time && (
                            <strong className="timestamp-highlight-badge">
                              {group.time}
                            </strong>
                          )}
                        </header>
                      )}
                      <div
                        className="transcript-content-box"
                        style={{ borderLeftColor: accent }}
                      >
                        <div className="teams-text">{renderRichText(combinedText)}</div>
                      </div>
                    </div>
                  </article>
                );
              })}
            </div>
          ) : (
            <div className="transcript-list live-style">
              {groupBySpeakerAndTime(
                finalSegments.map((seg) => ({
                  ...seg,
                  timestampLabel: formatDuration(seg.startTime),
                  hasTimestamp: true,
                }))
              ).map((group) => {
                const combinedText = group.items
                  .map((seg) => seg.text.trim())
                  .filter(Boolean)
                  .join("\n\n");
                const firstSeg = group.items[0];
                const lastSeg = group.items[group.items.length - 1];
                return (
                  <article key={firstSeg.segmentId} className="live-card">
                    <header className="live-entry-header">
                      <div className="live-entry-meta">
                        {group.speaker && (
                          <span className="speaker-highlight-badge">
                            <strong className="teams-speaker">{group.speaker}</strong>
                          </span>
                        )}
                        <strong
                          className="timestamp-highlight-badge"
                          title={`${firstSeg.startTime.toFixed(1)}s - ${lastSeg.endTime.toFixed(1)}s`}
                        >
                          {group.time}
                        </strong>
                      </div>
                      {firstSeg.language && (
                        <span className="lang-tag">{firstSeg.language}</span>
                      )}
                    </header>
                    <div className="transcript-content-box">
                      <div className="live-text">{renderRichText(combinedText)}</div>
                    </div>
                  </article>
                );
              })}

              {partialSegment && partialSegment.text.trim() && (
                <article className="live-card live-partial" aria-live="polite">
                  <header className="live-entry-header">
                    <div className="live-entry-meta">
                      {partialSegment.speaker && (
                        <span className="speaker-highlight-badge">
                          <strong className="teams-speaker">
                            {partialSegment.speaker}
                          </strong>
                        </span>
                      )}
                      <strong className="timestamp-highlight-badge partial">
                        <span className="live-dot" aria-hidden="true" />
                        {formatDuration(partialSegment.startTime)}
                      </strong>
                    </div>
                    <span className="provisional-tag">Live</span>
                  </header>
                  <div className="transcript-content-box partial">
                    <div className="live-text">
                      {renderRichText(partialSegment.text)}
                    </div>
                  </div>
                </article>
              )}
            </div>
          )
        )}
      </div>
    </section>
  );
};
