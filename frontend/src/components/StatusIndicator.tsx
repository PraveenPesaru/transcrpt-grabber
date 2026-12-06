import React from "react";
import { CaptureStatus, ConnectionStatus } from "../types/transcription";

interface StatusIndicatorProps {
  connectionStatus: ConnectionStatus;
  captureStatus: CaptureStatus;
  durationSeconds: number;
  audioLevel: number;
  isCatchingUp: boolean;
  modelName?: string;
}

export function formatDuration(totalSeconds: number): string {
  const safe = Math.max(0, Math.floor(totalSeconds));
  const hours = Math.floor(safe / 3600);
  const minutes = Math.floor((safe % 3600) / 60);
  const seconds = safe % 60;
  const mm = String(minutes).padStart(2, "0");
  const ss = String(seconds).padStart(2, "0");
  return hours > 0 ? `${String(hours).padStart(2, "0")}:${mm}:${ss}` : `${mm}:${ss}`;
}

export const StatusIndicator: React.FC<StatusIndicatorProps> = ({
  connectionStatus,
  captureStatus,
  durationSeconds,
  audioLevel,
  isCatchingUp,
  modelName,
}) => {
  const levelPercent = Math.min(100, Math.round(audioLevel * 320));
  const isListening = captureStatus === "Listening";

  return (
    <div className="status-bar" aria-label="Session status">
      <div className="status-group">
        <div className="status-item">
          <span className="status-label">Connection</span>
          <span className={`badge badge-conn-${connectionStatus.toLowerCase()}`}>
            <span className="dot" />
            {connectionStatus}
          </span>
        </div>

        <div className="status-item">
          <span className="status-label">Capture</span>
          <span
            className={`badge badge-cap-${captureStatus.toLowerCase().replace(/\s+/g, "-")}`}
          >
            <span className="dot" />
            {captureStatus}
          </span>
        </div>

        <div className="status-item">
          <span className="status-label">Duration</span>
          <span className="duration-value" data-testid="recording-duration">
            {formatDuration(durationSeconds)}
          </span>
        </div>

        {modelName && (
          <div className="status-item">
            <span className="status-label">Model</span>
            <span className="model-pill">{modelName}</span>
          </div>
        )}
      </div>

      <div className="status-group">
        <div
          className={`audio-meter-wrapper ${isListening ? "active" : ""}`}
          title={isListening ? "Capturing meeting tab audio" : "Audio capture inactive"}
        >
          <span className={`mic-icon ${isListening ? "pulse" : ""}`} aria-hidden="true">
            🎙
          </span>
          <span className="audio-meter-label">
            {isListening ? "Audio Active" : "Audio Idle"}
          </span>
          <div className="audio-meter-track" role="progressbar" aria-valuenow={levelPercent} aria-valuemin={0} aria-valuemax={100}>
            <div
              className="audio-meter-fill"
              style={{ width: `${isListening ? Math.max(4, levelPercent) : 0}%` }}
            />
          </div>
        </div>

        {isCatchingUp && (
          <span className="badge badge-catching-up" role="status">
            Catching up...
          </span>
        )}
      </div>
    </div>
  );
};
