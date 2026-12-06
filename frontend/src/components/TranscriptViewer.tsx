import React, { useEffect, useRef, useState } from "react";
import { ExportFormat, TranscriptSegment } from "../types/transcription";
import {
  buildTranscriptExport,
  triggerArtifactDownload,
} from "../services/transcriptExport";
import { formatDuration } from "./StatusIndicator";

interface TranscriptViewerProps {
  finalSegments: TranscriptSegment[];
  partialSegment: TranscriptSegment | null;
  isCatchingUp: boolean;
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

export const TranscriptViewer: React.FC<TranscriptViewerProps> = ({
  finalSegments,
  partialSegment,
  isCatchingUp,
  statusText = "Ready",
  meetingTitle = "Meeting Transcript",
  isCompleted = true,
  onStatusChange,
  onClearTranscript,
}) => {
  const [autoScroll, setAutoScroll] = useState(true);
  const [copied, setCopied] = useState(false);
  const [confirmClear, setConfirmClear] = useState(false);
  const [exportFormat, setExportFormat] = useState<ExportFormat>("txt");
  const [exportError, setExportError] = useState<string | null>(null);
  const [exportWarning, setExportWarning] = useState<string | null>(null);
  const scrollContainerRef = useRef<HTMLDivElement | null>(null);

  const hasContent =
    finalSegments.length > 0 || Boolean(partialSegment && partialSegment.text.trim());

  useEffect(() => {
    if (autoScroll && scrollContainerRef.current) {
      const el = scrollContainerRef.current;
      el.scrollTop = el.scrollHeight;
    }
  }, [finalSegments, partialSegment, autoScroll]);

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
          <div className="transcript-list">
            {finalSegments.map((seg, idx) => {
              const prev = idx > 0 ? finalSegments[idx - 1] : null;
              const sameSpeakerContinuation =
                Boolean(seg.speaker && prev?.speaker && seg.speaker === prev.speaker && !seg.timestampLabel);
              const showTime = seg.hasTimestamp !== false && !sameSpeakerContinuation;
              const showSpeaker = Boolean(seg.speaker) && !sameSpeakerContinuation;
              const hasHeader = Boolean(showSpeaker || showTime || seg.language);
              return (
                <article
                  key={seg.segmentId}
                  className={`transcript-turn transcript-final${sameSpeakerContinuation ? " continuation" : ""}`}
                >
                  {hasHeader && (
                    <header className="transcript-turn-header">
                      {showSpeaker && (
                        <span className="transcript-speaker">{seg.speaker}</span>
                      )}
                      {showTime && (
                        <span
                          className="transcript-time"
                          title={
                            seg.timestampLabel
                              ? seg.timestampLabel
                              : `${seg.startTime.toFixed(1)}s - ${seg.endTime.toFixed(1)}s`
                          }
                        >
                          {seg.timestampLabel || formatDuration(seg.startTime)}
                        </span>
                      )}
                      {seg.language && <span className="lang-tag">{seg.language}</span>}
                    </header>
                  )}
                  <p className="transcript-turn-text">{seg.text}</p>
                </article>
              );
            })}

            {partialSegment && partialSegment.text.trim() && (
              <article className="transcript-turn transcript-partial" aria-live="polite">
                <header className="transcript-turn-header">
                  {partialSegment.speaker && (
                    <span className="transcript-speaker">{partialSegment.speaker}</span>
                  )}
                  <span className="transcript-time">
                    {partialSegment.timestampLabel || formatDuration(partialSegment.startTime)}
                  </span>
                  <span className="provisional-tag">Provisional</span>
                </header>
                <p className="transcript-turn-text">{partialSegment.text}</p>
              </article>
            )}
          </div>
        )}
      </div>
    </section>
  );
};
