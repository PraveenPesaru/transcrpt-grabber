import { forwardRef, useEffect, useImperativeHandle, useRef } from "react";
import { CaptureStatus } from "../types/transcription";
import {
  computeRmsLevel,
  downsampleFloat32,
  float32ToPcm16Bytes,
} from "../services/audioStream";

export interface AudioCaptureHandle {
  start: () => Promise<void>;
  stop: () => Promise<void>;
}

interface AudioCaptureProps {
  captureStatus: CaptureStatus;
  liveEnabled?: boolean;
  headless?: boolean;
  targetSampleRate: number;
  chunkIntervalMs: number;
  onStartRequested: () => Promise<MediaStream | null>;
  onAudioChunk: (pcmBytes: Uint8Array) => void;
  onAudioLevel: (rms: number) => void;
  onStopRequested: () => Promise<void>;
  onUnexpectedStreamEnd: () => void;
  onCaptureError: (message: string) => void;
}

export const AudioCapture = forwardRef<AudioCaptureHandle, AudioCaptureProps>(({
  captureStatus,
  liveEnabled = true,
  headless = false,
  targetSampleRate,
  chunkIntervalMs,
  onStartRequested,
  onAudioChunk,
  onAudioLevel,
  onStopRequested,
  onUnexpectedStreamEnd,
  onCaptureError,
}, ref) => {
  const streamRef = useRef<MediaStream | null>(null);
  const audioCtxRef = useRef<AudioContext | null>(null);
  const sourceNodeRef = useRef<MediaStreamAudioSourceNode | null>(null);
  const processorNodeRef = useRef<ScriptProcessorNode | null>(null);
  const gainNodeRef = useRef<GainNode | null>(null);
  const pendingSamplesRef = useRef<Float32Array[]>([]);
  const flushTimerRef = useRef<number | null>(null);
  const stoppingRef = useRef(false);

  const flushBufferedAudio = () => {
    const chunks = pendingSamplesRef.current;
    if (chunks.length === 0) {
      return;
    }
    pendingSamplesRef.current = [];

    let totalLen = 0;
    for (const c of chunks) {
      totalLen += c.length;
    }
    if (totalLen === 0) {
      return;
    }

    const merged = new Float32Array(totalLen);
    let offset = 0;
    for (const c of chunks) {
      merged.set(c, offset);
      offset += c.length;
    }

    const pcmBytes = float32ToPcm16Bytes(merged);
    onAudioChunk(pcmBytes);
  };

  const cleanupMedia = async () => {
    if (flushTimerRef.current !== null) {
      window.clearInterval(flushTimerRef.current);
      flushTimerRef.current = null;
    }

    if (processorNodeRef.current) {
      processorNodeRef.current.onaudioprocess = null;
      try {
        processorNodeRef.current.disconnect();
      } catch {
        // ignore
      }
      processorNodeRef.current = null;
    }

    if (sourceNodeRef.current) {
      try {
        sourceNodeRef.current.disconnect();
      } catch {
        // ignore
      }
      sourceNodeRef.current = null;
    }

    if (gainNodeRef.current) {
      try {
        gainNodeRef.current.disconnect();
      } catch {
        // ignore
      }
      gainNodeRef.current = null;
    }

    if (audioCtxRef.current) {
      try {
        await audioCtxRef.current.close();
      } catch {
        // ignore
      }
      audioCtxRef.current = null;
    }

    if (streamRef.current) {
      streamRef.current.getTracks().forEach((track) => {
        track.onended = null;
        track.stop();
      });
      streamRef.current = null;
    }

    onAudioLevel(0);
  };

  useEffect(() => {
    return () => {
      void cleanupMedia();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const handleStart = async () => {
    if (captureStatus !== "Not Listening") {
      return;
    }

    if (!navigator.mediaDevices || typeof navigator.mediaDevices.getDisplayMedia !== "function") {
      onCaptureError(
        "Your browser does not support tab audio capture (getDisplayMedia). Please use Chrome or Microsoft Edge."
      );
      return;
    }

    stoppingRef.current = false;
    const stream = await onStartRequested();
    if (!stream) {
      return;
    }

    const audioTracks = stream.getAudioTracks();
    if (audioTracks.length === 0) {
      stream.getTracks().forEach((t) => t.stop());
      onCaptureError(
        "No audio track was detected. Please select your Microsoft Teams meeting tab and check 'Share tab audio'."
      );
      return;
    }

    streamRef.current = stream;

    const handleTrackEnded = () => {
      if (!stoppingRef.current) {
        stoppingRef.current = true;
        flushBufferedAudio();
        void cleanupMedia().then(() => {
          onUnexpectedStreamEnd();
        });
      }
    };

    audioTracks.forEach((track) => {
      track.onended = handleTrackEnded;
    });
    stream.getVideoTracks().forEach((track) => {
      track.onended = handleTrackEnded;
    });

    try {
      const AudioContextCtor =
        window.AudioContext ||
        (window as unknown as { webkitAudioContext: typeof AudioContext }).webkitAudioContext;
      const audioCtx = new AudioContextCtor();
      if (audioCtx.state === "suspended") {
        await audioCtx.resume();
      }
      audioCtxRef.current = audioCtx;

      // Capture only the audio tracks (video track is never recorded or sent)
      const audioOnlyStream = new MediaStream(audioTracks);
      const source = audioCtx.createMediaStreamSource(audioOnlyStream);
      sourceNodeRef.current = source;

      const processor = audioCtx.createScriptProcessor(4096, 1, 1);
      processorNodeRef.current = processor;

      const silentGain = audioCtx.createGain();
      silentGain.gain.value = 0;
      gainNodeRef.current = silentGain;

      processor.onaudioprocess = (event) => {
        if (stoppingRef.current) {
          return;
        }
        const input = event.inputBuffer.getChannelData(0);
        const rms = computeRmsLevel(input);
        onAudioLevel(rms);

        const downsampled = downsampleFloat32(input, audioCtx.sampleRate, targetSampleRate);
        pendingSamplesRef.current.push(new Float32Array(downsampled));
      };

      source.connect(processor);
      processor.connect(silentGain);
      silentGain.connect(audioCtx.destination);

      flushTimerRef.current = window.setInterval(() => {
        flushBufferedAudio();
      }, chunkIntervalMs);
    } catch (err) {
      await cleanupMedia();
      onCaptureError(
        err instanceof Error
          ? `Failed to initialize audio processing: ${err.message}`
          : "Failed to initialize audio processing."
      );
    }
  };

  const handleStop = async () => {
    if (captureStatus !== "Listening" || stoppingRef.current) {
      return;
    }
    stoppingRef.current = true;
    flushBufferedAudio();
    await cleanupMedia();
    await onStopRequested();
  };

  useImperativeHandle(ref, () => ({
    start: handleStart,
    stop: handleStop,
  }));

  const isListening = captureStatus === "Listening";
  const isStopping = captureStatus === "Stopping";

  if (headless) {
    return null;
  }

  return (
    <section className="capture-panel" aria-label="Audio capture controls">
      <div className="capture-instructions">
        <h2>Capture Meeting Audio</h2>
        <p>
          Click <strong>Start Listening</strong>, choose your{" "}
          <strong>Microsoft Teams</strong> browser tab, and enable{" "}
          <strong>Share tab audio</strong>. Video is never recorded or sent.
        </p>
      </div>

      <div className="capture-actions">
        <button
          type="button"
          className="btn btn-primary"
          onClick={() => void handleStart()}
          disabled={!liveEnabled || captureStatus !== "Not Listening"}
        >
          {isListening ? "Listening..." : "Start Listening"}
        </button>

        <button
          type="button"
          className="btn btn-danger"
          onClick={() => void handleStop()}
          disabled={!isListening || isStopping}
        >
          {isStopping ? "Stopping..." : "Stop Listening"}
        </button>
      </div>
    </section>
  );
});

AudioCapture.displayName = "AudioCapture";
