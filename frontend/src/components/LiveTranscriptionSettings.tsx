import React from "react";
import { ClientConfig, LiveEngine } from "../types/transcription";

interface LiveTranscriptionSettingsProps {
  enabled: boolean;
  selectedEngine: LiveEngine;
  clientConfig: ClientConfig;
  isListening: boolean;
  onToggleEnabled: (enabled: boolean) => void;
  onSelectEngine: (engine: LiveEngine) => void;
}

export const LiveTranscriptionSettings: React.FC<LiveTranscriptionSettingsProps> = ({
  enabled,
  selectedEngine,
  clientConfig,
  isListening,
  onToggleEnabled,
  onSelectEngine,
}) => {
  const openaiStatus = clientConfig.available_engines?.openai;

  return (
    <section className="settings-panel" aria-label="Live Transcription Settings">
      <div className="settings-header">
        <div>
          <h2>Live Transcription Settings</h2>
          <p className="settings-subtitle">
            Configure real-time speech recognition for live Microsoft Teams tab audio.
          </p>
        </div>

        <label className="toggle-control">
          <input
            type="checkbox"
            checked={enabled}
            disabled={isListening}
            onChange={(e) => onToggleEnabled(e.target.checked)}
          />
          <span>Enable live transcription</span>
        </label>
      </div>

      {enabled && (
        <div className="engine-grid" role="radiogroup" aria-label="Live transcription engine">
          <label
            className="engine-card disabled"
            aria-disabled="true"
          >
            <div className="engine-card-top">
              <input
                type="radio"
                name="live-engine"
                value="moonshine"
                checked={false}
                disabled={true}
                onChange={() => {}}
              />
              <span className="engine-title">Option A: Moonshine Voice (Local)</span>
              <span className="engine-badge warn">Disabled</span>
            </div>
            <p className="engine-desc">
              Temporarily disabled. Using Option B (OpenAI Live Transcription) for live tab audio.
            </p>
          </label>

          <label
            className={`engine-card ${selectedEngine === "openai" ? "selected" : ""}`}
          >
            <div className="engine-card-top">
              <input
                type="radio"
                name="live-engine"
                value="openai"
                checked={selectedEngine === "openai"}
                disabled={isListening}
                onChange={() => onSelectEngine("openai")}
              />
              <span className="engine-title">Option B: OpenAI Live Transcription</span>
              <span
                className={`engine-badge ${
                  openaiStatus?.available ? "ok" : "warn"
                }`}
              >
                {openaiStatus?.available ? "Configured" : "API Key Needed"}
              </span>
            </div>
            <p className="engine-desc">
              Streams audio via the FastAPI backend to OpenAI Realtime ({openaiStatus?.model_name || "gpt-4o-transcribe"}), configured in backend/.env.
            </p>
            {openaiStatus && !openaiStatus.available && (
              <p className="engine-hint">
                Set <code>OPENAI_API_KEY</code> in <code>backend/.env</code> and restart the backend to use OpenAI live transcription.
              </p>
            )}
          </label>
        </div>
      )}
    </section>
  );
};
