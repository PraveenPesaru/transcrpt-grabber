import { describe, expect, it } from "vitest";
import {
  buildTranscriptExport,
  parseTimestampToSeconds,
  sanitizeFilenameBase,
} from "../services/transcriptExport";
import { ExtractedTranscriptEntry } from "../types/transcription";

describe("transcriptExport", () => {
  const sampleEntries: ExtractedTranscriptEntry[] = [
    {
      speaker: "Alice <Lead>",
      timestamp: "00:05",
      text: "Hello & welcome --> let's start.",
    },
    {
      speaker: "Bob",
      timestamp: "00:12",
      text: "Sounds good!",
    },
  ];

  it("parses MM:SS and HH:MM:SS.mmm timestamps", () => {
    expect(parseTimestampToSeconds("00:05")).toBe(5);
    expect(parseTimestampToSeconds("01:02:03.500")).toBe(3723.5);
    expect(parseTimestampToSeconds("invalid")).toBeNull();
    expect(parseTimestampToSeconds(null)).toBeNull();
  });

  it("exports valid TXT without mutating source entries", () => {
    const snapshot = JSON.stringify(sampleEntries);
    const artifact = buildTranscriptExport({
      format: "txt",
      entries: sampleEntries,
      meetingTitle: "Sprint Planning",
      extractedAt: "2026-12-06T12:00:00Z",
    });

    expect(artifact.filename).toBe("sprint-planning-2026-12-06.txt");
    expect(artifact.content).toContain("[00:05] Alice <Lead>: Hello & welcome --> let's start.");
    expect(artifact.content).toContain("[00:12] Bob: Sounds good!");
    expect(JSON.stringify(sampleEntries)).toBe(snapshot);
  });

  it("exports valid WebVTT with escaped cue text", () => {
    const artifact = buildTranscriptExport({
      format: "vtt",
      entries: sampleEntries,
      meetingTitle: "Architecture Sync",
      extractedAt: "2026-12-06T12:00:00Z",
    });

    expect(artifact.content.startsWith("WEBVTT\n\n")).toBe(true);
    expect(artifact.content).toContain("00:00:05.000 --> 00:00:12.000");
    expect(artifact.content).toContain(
      "<v Alice &lt;Lead&gt;>Hello &amp; welcome --&gt; let's start.</v>"
    );
    expect(artifact.content).toContain("00:00:12.000 --> 00:00:15.000");
  });

  it("exports valid SRT with sequential indices and comma millis", () => {
    const artifact = buildTranscriptExport({
      format: "srt",
      entries: sampleEntries,
      meetingTitle: "Architecture Sync",
      extractedAt: "2026-12-06T12:00:00Z",
    });

    expect(artifact.content).toContain("1\n00:00:05,000 --> 00:00:12,000");
    expect(artifact.content).toContain("2\n00:00:12,000 --> 00:00:15,000\nBob: Sounds good!");
  });

  it("exports structured JSON preserving null fields when unavailable", () => {
    const artifact = buildTranscriptExport({
      format: "json",
      entries: [{ speaker: null, timestamp: null, text: "Unattributed line" }],
      meetingTitle: "Ad-hoc Call",
      extractedAt: "2026-12-06T12:00:00Z",
      sourceUrl: "https://teams.microsoft.com/l/meetup-join/123",
      completed: true,
    });

    const parsed = JSON.parse(artifact.content);
    expect(parsed.entryCount).toBe(1);
    expect(parsed.entries[0]).toEqual({
      speaker: null,
      timestamp: null,
      startTime: null,
      endTime: null,
      text: "Unattributed line",
    });
    expect(parsed.source.completed).toBe(true);
  });

  it("refuses to invent timestamps for VTT/SRT when none exist", () => {
    expect(() =>
      buildTranscriptExport({
        format: "vtt",
        entries: [{ speaker: "Alice", timestamp: null, text: "No timing here" }],
      })
    ).toThrow(/does not contain timestamps/i);
  });

  it("sanitizes filenames", () => {
    expect(sanitizeFilenameBase("Q4 Review: Teams / AI!", "2026-12-06T10:00:00Z")).toBe(
      "q4-review-teams-ai-2026-12-06"
    );
  });
});
