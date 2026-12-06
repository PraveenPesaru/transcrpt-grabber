import { ExportFormat, ExtractedTranscriptEntry } from "../types/transcription";

export interface ExportOptions {
  format: ExportFormat;
  entries: ReadonlyArray<ExtractedTranscriptEntry>;
  meetingTitle?: string;
  extractedAt?: string;
  sourceUrl?: string;
  sourceType?: string;
  completed?: boolean;
}

export interface ExportArtifact {
  content: string;
  mimeType: string;
  extension: ExportFormat;
  filename: string;
  warnings: string[];
}

/**
 * Parse a timestamp string ("MM:SS", "HH:MM:SS", "HH:MM:SS.mmm", "HH:MM:SS,mmm")
 * into seconds. Returns null if invalid or absent.
 */
export function parseTimestampToSeconds(value: string | null | undefined): number | null {
  if (!value) {
    return null;
  }
  const trimmed = value.trim();
  const match = trimmed.match(/^(?:(\d{1,2}):)?(\d{1,2}):(\d{2})(?:[.,](\d{1,3}))?$/);
  if (!match) {
    return null;
  }
  const hours = match[1] !== undefined ? Number(match[1]) : 0;
  const minutes = Number(match[2]);
  const seconds = Number(match[3]);
  const millis = match[4] ? Number(match[4].padEnd(3, "0")) : 0;

  if (
    Number.isNaN(hours) ||
    Number.isNaN(minutes) ||
    Number.isNaN(seconds) ||
    minutes >= 60 ||
    seconds >= 60
  ) {
    return null;
  }
  return hours * 3600 + minutes * 60 + seconds + millis / 1000;
}

export function formatCueTimestamp(totalSeconds: number, decimalSep: "." | ","): string {
  const safeMs = Math.max(0, Math.round(totalSeconds * 1000));
  const hours = Math.floor(safeMs / 3600000);
  const minutes = Math.floor((safeMs % 3600000) / 60000);
  const seconds = Math.floor((safeMs % 60000) / 1000);
  const millis = safeMs % 1000;

  const hh = String(hours).padStart(2, "0");
  const mm = String(minutes).padStart(2, "0");
  const ss = String(seconds).padStart(2, "0");
  const mmm = String(millis).padStart(3, "0");
  return `${hh}:${mm}:${ss}${decimalSep}${mmm}`;
}

export function sanitizeFilenameBase(title: string | undefined, isoDate?: string): string {
  const base = (title || "teams-transcript")
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "")
    .slice(0, 60);
  const datePart = (isoDate || new Date().toISOString()).slice(0, 10);
  return `${base || "teams-transcript"}-${datePart}`;
}

function escapeVttText(text: string): string {
  return text
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/-->/g, "--&gt;");
}

function escapeSrtText(text: string): string {
  return text.replace(/-->/g, "->");
}

function resolveStartSeconds(entry: ExtractedTranscriptEntry): number | null {
  if (typeof entry.startTime === "number" && Number.isFinite(entry.startTime) && entry.startTime >= 0) {
    return entry.startTime;
  }
  return parseTimestampToSeconds(entry.timestamp);
}

function resolveEndSeconds(
  entry: ExtractedTranscriptEntry,
  startSec: number,
  nextStartSec: number | null
): number {
  if (
    typeof entry.endTime === "number" &&
    Number.isFinite(entry.endTime) &&
    entry.endTime > startSec
  ) {
    return entry.endTime;
  }
  if (nextStartSec !== null && nextStartSec > startSec) {
    return nextStartSec;
  }
  return startSec + 3.0;
}

export function buildTranscriptExport(options: ExportOptions): ExportArtifact {
  const { format, entries, meetingTitle, extractedAt, sourceUrl, sourceType, completed } = options;
  if (!entries || entries.length === 0) {
    throw new Error("No transcript entries are available to export.");
  }

  const baseName = sanitizeFilenameBase(meetingTitle, extractedAt);
  const filename = `${baseName}.${format}`;
  const warnings: string[] = [];

  if (format === "txt") {
    const lines = entries.map((entry) => {
      const parts: string[] = [];
      if (entry.timestamp) {
        parts.push(`[${entry.timestamp}]`);
      } else if (typeof entry.startTime === "number") {
        parts.push(`[${formatCueTimestamp(entry.startTime, ".").slice(0, 8)}]`);
      }
      if (entry.speaker) {
        parts.push(`${entry.speaker}:`);
      }
      parts.push(entry.text);
      return parts.join(" ");
    });
    return {
      content: lines.join("\n"),
      mimeType: "text/plain",
      extension: "txt",
      filename,
      warnings,
    };
  }

  if (format === "json") {
    const payload = {
      meetingTitle: meetingTitle || null,
      extractedAt: extractedAt || null,
      source: {
        type: sourceType || "teams_transcript",
        url: sourceUrl || null,
        completed: completed ?? null,
      },
      entryCount: entries.length,
      entries: entries.map((entry) => ({
        speaker: entry.speaker ?? null,
        timestamp: entry.timestamp ?? null,
        startTime: entry.startTime ?? null,
        endTime: entry.endTime ?? null,
        text: entry.text,
      })),
    };
    return {
      content: JSON.stringify(payload, null, 2),
      mimeType: "application/json",
      extension: "json",
      filename,
      warnings,
    };
  }

  // VTT and SRT require valid cue timestamps; never invent timestamps when absent.
  const resolvedStarts = entries.map((entry) => resolveStartSeconds(entry));
  const timedIndices = resolvedStarts
    .map((val, idx) => (val !== null ? idx : -1))
    .filter((idx) => idx >= 0);

  if (timedIndices.length === 0) {
    throw new Error(
      `Cannot export to ${format.toUpperCase()} because the extracted transcript does not contain timestamps.`
    );
  }
  if (timedIndices.length < entries.length) {
    warnings.push(
      `Skipped ${entries.length - timedIndices.length} entries without valid timestamps in ${format.toUpperCase()} export.`
    );
  }

  if (format === "vtt") {
    const blocks: string[] = ["WEBVTT"];
    for (let pos = 0; pos < timedIndices.length; pos += 1) {
      const idx = timedIndices[pos];
      const entry = entries[idx];
      const startSec = resolvedStarts[idx]!;
      const nextStartSec =
        pos + 1 < timedIndices.length ? resolvedStarts[timedIndices[pos + 1]] : null;
      const endSec = resolveEndSeconds(entry, startSec, nextStartSec);
      const cueHeader = `${formatCueTimestamp(startSec, ".")} --> ${formatCueTimestamp(endSec, ".")}`;
      const escapedText = escapeVttText(entry.text);
      const cueBody = entry.speaker
        ? `<v ${escapeVttText(entry.speaker)}>${escapedText}</v>`
        : escapedText;
      blocks.push(`${cueHeader}\n${cueBody}`);
    }
    return {
      content: `${blocks.join("\n\n")}\n`,
      mimeType: "text/vtt",
      extension: "vtt",
      filename,
      warnings,
    };
  }

  // SRT
  const srtBlocks: string[] = [];
  for (let pos = 0; pos < timedIndices.length; pos += 1) {
    const idx = timedIndices[pos];
    const entry = entries[idx];
    const startSec = resolvedStarts[idx]!;
    const nextStartSec =
      pos + 1 < timedIndices.length ? resolvedStarts[timedIndices[pos + 1]] : null;
    const endSec = resolveEndSeconds(entry, startSec, nextStartSec);
    const cueHeader = `${formatCueTimestamp(startSec, ",")} --> ${formatCueTimestamp(endSec, ",")}`;
    const bodyText = entry.speaker
      ? `${escapeSrtText(entry.speaker)}: ${escapeSrtText(entry.text)}`
      : escapeSrtText(entry.text);
    srtBlocks.push(`${pos + 1}\n${cueHeader}\n${bodyText}`);
  }

  return {
    content: `${srtBlocks.join("\n\n")}\n`,
    mimeType: "application/x-subrip",
    extension: "srt",
    filename,
    warnings,
  };
}

export function triggerArtifactDownload(artifact: ExportArtifact): void {
  const blob = new Blob([artifact.content], {
    type: `${artifact.mimeType};charset=utf-8`,
  });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = artifact.filename;
  document.body.appendChild(link);
  link.click();
  document.body.removeChild(link);
  URL.revokeObjectURL(url);
}
