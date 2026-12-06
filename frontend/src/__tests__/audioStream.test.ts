import { describe, expect, it } from "vitest";
import {
  computeRmsLevel,
  downsampleFloat32,
  float32ToPcm16Bytes,
  uint8ToBase64,
} from "../services/audioStream";
import { formatDuration } from "../components/StatusIndicator";
import { formatTranscriptForExport } from "../components/TranscriptViewer";

describe("audioStream helpers", () => {
  it("downsamples 48kHz to 16kHz by 3x", () => {
    const input = new Float32Array(480).fill(0.5);
    const out = downsampleFloat32(input, 48000, 16000);
    expect(out.length).toBe(160);
    expect(out[0]).toBeCloseTo(0.5, 4);
  });

  it("converts Float32 samples to little-endian PCM16 bytes", () => {
    const input = new Float32Array([0, 1, -1]);
    const bytes = float32ToPcm16Bytes(input);
    expect(bytes.length).toBe(6);
    const view = new DataView(bytes.buffer);
    expect(view.getInt16(0, true)).toBe(0);
    expect(view.getInt16(2, true)).toBe(32767);
    expect(view.getInt16(4, true)).toBe(-32768);
  });

  it("computes RMS level clamped to [0, 1]", () => {
    const silence = new Float32Array(100);
    expect(computeRmsLevel(silence)).toBe(0);
    const loud = new Float32Array(100).fill(1.0);
    expect(computeRmsLevel(loud)).toBe(1);
  });

  it("encodes Uint8Array to base64", () => {
    const bytes = new Uint8Array([72, 101, 108, 108, 111]);
    expect(uint8ToBase64(bytes)).toBe("SGVsbG8=");
  });
});

describe("formatting helpers", () => {
  it("formats durations cleanly", () => {
    expect(formatDuration(0)).toBe("00:00");
    expect(formatDuration(65)).toBe("01:05");
    expect(formatDuration(3661)).toBe("01:01:01");
  });

  it("formats finalized and provisional segments for export", () => {
    const text = formatTranscriptForExport(
      [
        {
          segmentId: "s1",
          startTime: 2,
          endTime: 6,
          text: "Welcome everyone.",
          isFinal: true,
        },
      ],
      {
        segmentId: "p1",
        startTime: 7,
        endTime: 9,
        text: "Let's start",
        isFinal: false,
      }
    );
    expect(text).toBe("[00:02 - 00:06] Welcome everyone.\n[00:07 - 00:09] Let's start");
  });
});
