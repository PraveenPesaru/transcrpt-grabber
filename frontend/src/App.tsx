import React, { useCallback, useEffect, useRef, useState } from "react";
import { AudioCapture, AudioCaptureHandle } from "./components/AudioCapture";
import { StatusIndicator } from "./components/StatusIndicator";
import {
  GrabbedBookmarkletPayload,
  TeamsTranscriptCapture,
} from "./components/TeamsTranscriptCapture";
import { TranscriptViewer } from "./components/TranscriptViewer";
import { parseTimestampToSeconds } from "./services/transcriptExport";
import { TranscriptionSocket } from "./services/transcriptionSocket";
import {
  CaptureStatus,
  ClientConfig,
  ConnectionStatus,
  LiveEngine,
  ServerMessage,
  TranscriptSegment,
} from "./types/transcription";

const API_BASE_URL =
  import.meta.env.VITE_API_BASE_URL?.toString() || "http://127.0.0.1:8000";
const WS_URL =
  import.meta.env.VITE_WS_URL?.toString() || "ws://127.0.0.1:8000/ws/transcribe";
const DEFAULT_CHUNK_INTERVAL_MS = Number(
  import.meta.env.VITE_CHUNK_INTERVAL_MS || 250
);

export function App(): React.ReactElement {
  const [connectionStatus, setConnectionStatus] =
    useState<ConnectionStatus>("Disconnected");
  const [captureStatus, setCaptureStatus] =
    useState<CaptureStatus>("Not Listening");
  const [durationSeconds, setDurationSeconds] = useState(0);
  const [audioLevel, setAudioLevel] = useState(0);
  const [isCatchingUp, setIsCatchingUp] = useState(false);

  const [finalSegments, setFinalSegments] = useState<TranscriptSegment[]>([]);
  const [partialSegment, setPartialSegment] = useState<TranscriptSegment | null>(
    null
  );
  const [errorMessage, setErrorMessage] = useState<string | null>(null);

  const [clientConfig, setClientConfig] = useState<ClientConfig>({
    engine: "openai",
    sample_rate: 16000,
    chunk_interval_ms: DEFAULT_CHUNK_INTERVAL_MS,
    audio_format: "pcm_s16le",
    channels: 1,
    model_name: "gpt-4o-transcribe",
    language: "en",
    max_queue_size: 16,
  });

  const [selectedEngine, setSelectedEngine] = useState<LiveEngine>(() => {
    const saved = window.localStorage.getItem("liveEngine");
    return saved === "deepgram" || saved === "openai" ? saved : "openai";
  });
  const [meetingTitle, setMeetingTitle] = useState<string>("Meeting Transcript");
  const [operationStatus, setOperationStatus] = useState<string>("Ready");

  const socketRef = useRef<TranscriptionSocket | null>(null);
  const audioCaptureRef = useRef<AudioCaptureHandle | null>(null);
  const durationTimerRef = useRef<number | null>(null);
  const captureStatusRef = useRef<CaptureStatus>("Not Listening");
  captureStatusRef.current = captureStatus;

  useEffect(() => {
    window.name = "meeting-transcriber-app";
  }, []);

  useEffect(() => {
    let cancelled = false;
    fetch(`${API_BASE_URL}/api/config`)
      .then((res) => (res.ok ? res.json() : null))
      .then((data: ClientConfig | null) => {
        if (!cancelled && data) {
          setClientConfig(data);
          if (!window.localStorage.getItem("liveEngine")) {
            const def = data.engine === "deepgram" ? "deepgram" : "openai";
            setSelectedEngine(def);
          }
        }
      })
      .catch(() => {
        // Backend might not be reachable yet on initial page load; defaults apply.
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const stopDurationTimer = useCallback(() => {
    if (durationTimerRef.current !== null) {
      window.clearInterval(durationTimerRef.current);
      durationTimerRef.current = null;
    }
  }, []);

  const startDurationTimer = useCallback(() => {
    stopDurationTimer();
    setDurationSeconds(0);
    const startedAt = Date.now();
    durationTimerRef.current = window.setInterval(() => {
      setDurationSeconds(Math.floor((Date.now() - startedAt) / 1000));
    }, 500);
  }, [stopDurationTimer]);

  useEffect(() => {
    return () => {
      stopDurationTimer();
      socketRef.current?.disconnectImmediate();
    };
  }, [stopDurationTimer]);

  const handleServerMessage = useCallback((msg: ServerMessage) => {
    switch (msg.type) {
      case "session_started":
        setOperationStatus("Connected to transcription backend.");
        setErrorMessage(null);
        break;

      case "transcript_final": {
        const segment: TranscriptSegment = {
          segmentId: msg.segment_id,
          startTime: msg.start_time,
          endTime: msg.end_time,
          text: msg.text,
          isFinal: true,
          language: msg.language,
        };
        setFinalSegments((prev) => {
          if (prev.some((item) => item.segmentId === segment.segmentId)) {
            return prev;
          }
          return [...prev, segment];
        });
        setPartialSegment((prev) =>
          prev && prev.segmentId === segment.segmentId ? null : prev
        );
        setIsCatchingUp((msg.queue_depth ?? 0) >= 2);
        break;
      }

      case "transcript_partial":
        if (!msg.text.trim()) {
          setPartialSegment(null);
        } else {
          setPartialSegment({
            segmentId: msg.segment_id,
            startTime: msg.start_time,
            endTime: msg.end_time,
            text: msg.text,
            isFinal: false,
            language: msg.language,
          });
        }
        setIsCatchingUp((msg.queue_depth ?? 0) >= 2);
        break;

      case "session_stopping":
        setOperationStatus(
          `Finishing remaining audio (${msg.pending_chunks} queued)...`
        );
        break;

      case "session_completed":
        setPartialSegment(null);
        setIsCatchingUp(false);
        setCaptureStatus("Not Listening");
        setOperationStatus(
          `Session complete. Transcribed ${msg.total_audio_seconds.toFixed(1)}s of audio (${msg.total_segments} segments).`
        );
        break;

      case "error":
        setErrorMessage(msg.message);
        if (!msg.recoverable) {
          setConnectionStatus("Error");
        }
        break;
    }
  }, []);

  const handleStartRequested = useCallback(async (): Promise<MediaStream | null> => {
    setErrorMessage(null);
    setOperationStatus("Connecting to transcription server...");
    setConnectionStatus("Connecting");

    const socket = new TranscriptionSocket({
      onOpen: () => setConnectionStatus("Connected"),
      onMessage: handleServerMessage,
      onError: (errMsg) => {
        setErrorMessage(errMsg);
        setConnectionStatus("Error");
      },
      onBackpressureChange: (backpressured) => {
        if (backpressured) {
          setIsCatchingUp(true);
        }
      },
      onClose: (event) => {
        stopDurationTimer();
        setIsCatchingUp(false);
        if (captureStatusRef.current === "Listening") {
          setCaptureStatus("Not Listening");
          if (event.code !== 1000) {
            setErrorMessage(
              "WebSocket disconnected unexpectedly. Your existing transcript has been preserved."
            );
            setConnectionStatus("Error");
            return;
          }
        }
        setConnectionStatus("Disconnected");
      },
    });
    socketRef.current = socket;

    try {
      const wsTarget = new URL(WS_URL, window.location.href);
      wsTarget.searchParams.set("engine", selectedEngine);
      await socket.connect(wsTarget.toString());
    } catch (err) {
      setConnectionStatus("Error");
      setOperationStatus("Ready");
      setErrorMessage(
        err instanceof Error
          ? err.message
          : "Could not connect to the transcription WebSocket."
      );
      return null;
    }

    setOperationStatus(
      "Select your Microsoft Teams browser tab and check 'Share tab audio'..."
    );

    try {
      const stream = await navigator.mediaDevices.getDisplayMedia({
        video: true,
        audio: true,
      });

      if (stream.getAudioTracks().length === 0) {
        stream.getTracks().forEach((t) => t.stop());
        socket.disconnectImmediate();
        setConnectionStatus("Disconnected");
        setOperationStatus("Ready");
        setErrorMessage(
          "No audio track was shared. Please select the Microsoft Teams tab and enable 'Share tab audio'."
        );
        return null;
      }

      setCaptureStatus("Listening");
      setOperationStatus("Listening to meeting audio...");
      startDurationTimer();
      return stream;
    } catch (err) {
      socket.disconnectImmediate();
      setConnectionStatus("Disconnected");
      setOperationStatus("Ready");

      if (err instanceof DOMException && err.name === "NotAllowedError") {
        setErrorMessage(
          "Screen/tab capture permission was denied. Click Start Listening to try again."
        );
      } else {
        setErrorMessage(
          err instanceof Error
            ? `Unable to start tab capture: ${err.message}`
            : "Unable to start tab capture."
        );
      }
      return null;
    }
  }, [handleServerMessage, selectedEngine, startDurationTimer, stopDurationTimer]);

  const handleAudioChunk = useCallback(
    (pcmBytes: Uint8Array) => {
      socketRef.current?.sendAudioChunk(
        pcmBytes,
        clientConfig.sample_rate,
        clientConfig.channels,
        clientConfig.audio_format
      );
    },
    [clientConfig]
  );

  const handleStopRequested = useCallback(async () => {
    setCaptureStatus("Stopping");
    stopDurationTimer();
    setOperationStatus("Flushing remaining buffered audio...");
    if (socketRef.current) {
      await socketRef.current.stopSession();
      socketRef.current = null;
    }
    setCaptureStatus("Not Listening");
    setConnectionStatus("Disconnected");
    setIsCatchingUp(false);
  }, [stopDurationTimer]);

  const handleUnexpectedStreamEnd = useCallback(() => {
    setErrorMessage(
      "The shared meeting tab was closed or sharing stopped. Processing remaining audio..."
    );
    void handleStopRequested();
  }, [handleStopRequested]);

  const handleCaptureError = useCallback((message: string) => {
    setErrorMessage(message);
    socketRef.current?.disconnectImmediate();
    setCaptureStatus("Not Listening");
    setConnectionStatus("Disconnected");
  }, []);

  const handleClearTranscript = useCallback(() => {
    setFinalSegments([]);
    setPartialSegment(null);
    setMeetingTitle("Meeting Transcript");
    setErrorMessage(null);
    setOperationStatus("Ready");
  }, []);

  const handleGrabbedTranscript = useCallback((payload: GrabbedBookmarkletPayload) => {
    const converted: TranscriptSegment[] = payload.entries.map((entry, index) => {
      const parsedSec = parseTimestampToSeconds(entry.timestamp);
      const hasTs = Boolean(entry.timestamp && entry.timestamp.trim());
      return {
        segmentId: `grab-${Date.now()}-${index}`,
        startTime: parsedSec ?? 0,
        endTime: parsedSec ?? 0,
        text: entry.text,
        isFinal: true,
        speaker: entry.speaker ?? null,
        timestampLabel: hasTs ? entry.timestamp!.trim() : null,
        hasTimestamp: hasTs,
      };
    });
    setPartialSegment(null);
    setFinalSegments(converted);
    setMeetingTitle(payload.meetingTitle || "Teams Meeting");
    setErrorMessage(null);
  }, []);

  const handleStartLiveFromTeams = useCallback(async () => {
    await audioCaptureRef.current?.start();
  }, []);

  const handleStopLiveFromTeams = useCallback(async () => {
    await audioCaptureRef.current?.stop();
  }, []);

  const handleEngineChange = useCallback((engine: LiveEngine) => {
    setSelectedEngine(engine);
    window.localStorage.setItem("liveEngine", engine);
  }, []);

  const engineOptions: { id: LiveEngine; label: string; hint: string }[] = [
    { id: "deepgram", label: "Deepgram Nova-3", hint: "Fastest: streams words as they are spoken" },
    { id: "openai", label: "OpenAI", hint: "Transcribes in short segments (a few seconds behind)" },
  ];
  const selectedEngineStatus = clientConfig.available_engines?.[selectedEngine];
  const engineUnavailable =
    clientConfig.available_engines !== undefined && selectedEngineStatus?.available === false;

  const activeEngineModel =
    clientConfig.available_engines?.[selectedEngine]?.model_name ||
    clientConfig.model_name;

  const transcriptStatusText =
    captureStatus === "Listening"
      ? "Live Transcribing"
      : captureStatus === "Stopping"
      ? "Stopping..."
      : operationStatus;

  return (
    <div className="app-shell">
      <header className="app-header">
        <div>
          <h1>Real-Time Meeting Transcriber</h1>
          <p className="subtitle">
            Live meeting transcription (Deepgram or OpenAI) &amp; Microsoft Teams transcript capture
          </p>
        </div>
      </header>

      <main className="app-main">
        <StatusIndicator
          connectionStatus={connectionStatus}
          captureStatus={captureStatus}
          durationSeconds={durationSeconds}
          audioLevel={audioLevel}
          isCatchingUp={isCatchingUp}
          modelName={activeEngineModel}
        />

        <section className="engine-picker" aria-label="Transcription engine">
          <label htmlFor="engine-select" className="engine-picker-label">
            Transcription engine
          </label>
          <select
            id="engine-select"
            className="engine-picker-select"
            value={selectedEngine}
            disabled={captureStatus !== "Not Listening"}
            onChange={(e) => handleEngineChange(e.target.value as LiveEngine)}
          >
            {engineOptions.map((opt) => {
              const status = clientConfig.available_engines?.[opt.id];
              const unavailable = status !== undefined && !status.available;
              return (
                <option key={opt.id} value={opt.id}>
                  {opt.label}
                  {unavailable ? " (not configured)" : ""}
                </option>
              );
            })}
          </select>
          <span className="engine-picker-hint">
            {engineOptions.find((o) => o.id === selectedEngine)?.hint}
          </span>
          {engineUnavailable && (
            <span className="engine-picker-warning" role="alert">
              {selectedEngineStatus?.error ?? "This engine is not configured on the server."}
            </span>
          )}
        </section>

        <TeamsTranscriptCapture
          captureStatus={captureStatus}
          onStartLiveTranscription={handleStartLiveFromTeams}
          onStopLiveTranscription={handleStopLiveFromTeams}
          onGrabbedTranscript={handleGrabbedTranscript}
          onStatusChange={setOperationStatus}
        />

        <AudioCapture
          ref={audioCaptureRef}
          captureStatus={captureStatus}
          liveEnabled={true}
          headless={true}
          targetSampleRate={clientConfig.sample_rate}
          chunkIntervalMs={clientConfig.chunk_interval_ms}
          onStartRequested={handleStartRequested}
          onAudioChunk={handleAudioChunk}
          onAudioLevel={setAudioLevel}
          onStopRequested={handleStopRequested}
          onUnexpectedStreamEnd={handleUnexpectedStreamEnd}
          onCaptureError={handleCaptureError}
        />

        {errorMessage && (
          <div className="feedback-area" aria-live="polite">
            <div className="alert alert-error" role="alert">
              <strong>Error:</strong> {errorMessage}
            </div>
          </div>
        )}

        <TranscriptViewer
          finalSegments={finalSegments}
          partialSegment={partialSegment}
          isCatchingUp={isCatchingUp}
          statusText={transcriptStatusText}
          meetingTitle={meetingTitle}
          isCompleted={captureStatus === "Not Listening"}
          onStatusChange={setOperationStatus}
          onClearTranscript={handleClearTranscript}
        />
      </main>
    </div>
  );
}

export default App;
