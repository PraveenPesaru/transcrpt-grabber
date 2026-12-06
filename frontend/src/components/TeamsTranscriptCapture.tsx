import React, { useEffect, useMemo, useState } from "react";
import {
  CaptureStatus,
  ExtractedTranscriptEntry,
} from "../types/transcription";
import { buildTranscriptBookmarkletSource } from "../services/teamsBookmarklet";

export interface GrabbedBookmarkletPayload {
  meetingTitle: string;
  entries: ExtractedTranscriptEntry[];
  extractedAt: string;
  sourceUrl?: string;
}

type CaptureTab = "live" | "grab";

interface TeamsTranscriptCaptureProps {
  captureStatus: CaptureStatus;
  onStartLiveTranscription: () => Promise<void>;
  onStopLiveTranscription: () => Promise<void>;
  onGrabbedTranscript: (payload: GrabbedBookmarkletPayload) => void;
  onStatusChange?: (status: string) => void;
}

export const TeamsTranscriptCapture: React.FC<TeamsTranscriptCaptureProps> = ({
  captureStatus,
  onStartLiveTranscription,
  onStopLiveTranscription,
  onGrabbedTranscript,
  onStatusChange,
}) => {
  const [activeTab, setActiveTab] = useState<CaptureTab>("live");
  const [error, setError] = useState<string | null>(null);
  const [bookmarkletCopied, setBookmarkletCopied] = useState(false);

  useEffect(() => {
    const readHashHandoff = () => {
      const hash = window.location.hash || "";
      if (!hash.startsWith("#tg=")) {
        return;
      }
      try {
        const b64 = decodeURIComponent(hash.slice(4));
        const bin = atob(b64);
        const bytes = new Uint8Array(bin.length);
        for (let i = 0; i < bin.length; i += 1) {
          bytes[i] = bin.charCodeAt(i);
        }
        const jsonStr = new TextDecoder().decode(bytes);
        const payload = JSON.parse(jsonStr) as GrabbedBookmarkletPayload;
        if (payload && Array.isArray(payload.entries) && payload.entries.length > 0) {
          onGrabbedTranscript(payload);
          setError(null);
          onStatusChange?.(
            `Loaded ${payload.entries.length} entries from "${payload.meetingTitle}" into Transcript`
          );
        }
      } catch {
        setError("Could not decode transcript passed from bookmarklet.");
      } finally {
        window.history.replaceState(null, "", window.location.pathname + window.location.search);
      }
    };

    readHashHandoff();
    window.addEventListener("hashchange", readHashHandoff);

    const onMessage = (event: MessageEvent) => {
      if (
        !event.data ||
        event.data.channel !== "TEAMS_BOOKMARKLET_HANDOFF" ||
        event.data.type !== "TG_BOOKMARKLET_TRANSCRIPT"
      ) {
        return;
      }
      const payload = event.data.payload as GrabbedBookmarkletPayload | undefined;
      if (!payload || !Array.isArray(payload.entries) || payload.entries.length === 0) {
        return;
      }
      onGrabbedTranscript(payload);
      setError(null);
      onStatusChange?.(
        `Loaded ${payload.entries.length} entries from "${payload.meetingTitle}" into Transcript`
      );
      if (event.source && typeof (event.source as Window).postMessage === "function") {
        (event.source as Window).postMessage(
          {
            channel: "TEAMS_BOOKMARKLET_HANDOFF",
            type: "TG_BOOKMARKLET_ACK",
          },
          event.origin || "*"
        );
      }
    };

    window.addEventListener("message", onMessage);
    return () => {
      window.removeEventListener("hashchange", readHashHandoff);
      window.removeEventListener("message", onMessage);
    };
  }, [onGrabbedTranscript, onStatusChange]);

  const bookmarkletHref = useMemo(
    () =>
      buildTranscriptBookmarkletSource(
        typeof window !== "undefined" ? window.location.origin : "http://127.0.0.1:5173"
      ),
    []
  );

  const isListening = captureStatus === "Listening";
  const isStopping = captureStatus === "Stopping";

  const handleCopyBookmarklet = async () => {
    try {
      await navigator.clipboard.writeText(bookmarkletHref);
      setBookmarkletCopied(true);
      onStatusChange?.("Bookmarklet copied — press Ctrl+D, edit bookmark URL, and paste");
      window.setTimeout(() => setBookmarkletCopied(false), 3000);
    } catch {
      setError("Could not copy bookmarklet to clipboard.");
    }
  };

  return (
    <section className="teams-panel" aria-label="Teams Transcript Capture">
      <div className="teams-header">
        <div>
          <h2>Teams Transcript Capture</h2>
          <p className="teams-subtitle">
            {activeTab === "live"
              ? "Click Start Live Transcription, select your Microsoft Teams tab, and check Share tab audio."
              : "Follow the steps below to grab an existing transcript from Microsoft Teams or Stream."}
          </p>
        </div>

        <div className="capture-tabs" role="tablist" aria-label="Capture mode">
          <button
            type="button"
            role="tab"
            id="tab-live-transcription"
            aria-selected={activeTab === "live"}
            aria-controls="panel-live-transcription"
            className={`capture-tab ${activeTab === "live" ? "active" : ""}`}
            onClick={() => setActiveTab("live")}
          >
            Live Transcription
          </button>
          <button
            type="button"
            role="tab"
            id="tab-grab-transcript"
            aria-selected={activeTab === "grab"}
            aria-controls="panel-grab-transcript"
            className={`capture-tab ${activeTab === "grab" ? "active" : ""}`}
            onClick={() => setActiveTab("grab")}
          >
            Grab Transcript
          </button>
        </div>
      </div>

      {activeTab === "live" ? (
        <div
          id="panel-live-transcription"
          role="tabpanel"
          aria-labelledby="tab-live-transcription"
          className="teams-controls-row"
        >
          <div className="teams-control-group">
            <button
              type="button"
              className="btn btn-primary"
              onClick={() => void onStartLiveTranscription()}
              disabled={captureStatus !== "Not Listening"}
            >
              {isListening ? "Live Transcribing..." : "Start Live Transcription"}
            </button>

            <button
              type="button"
              className="btn btn-danger"
              onClick={() => void onStopLiveTranscription()}
              disabled={!isListening || isStopping}
            >
              {isStopping ? "Stopping..." : "Stop Transcription"}
            </button>
          </div>
        </div>
      ) : (
        <div
          id="panel-grab-transcript"
          role="tabpanel"
          aria-labelledby="tab-grab-transcript"
          className="grab-howto-panel"
        >
          <div className="grab-howto-header">
            <h3>How to Grab a Teams Transcript</h3>
            <div className="teams-control-group">
              <a
                href={bookmarkletHref}
                className="btn btn-primary btn-sm"
                onClick={(e) => {
                  e.preventDefault();
                  void handleCopyBookmarklet();
                }}
                title="Drag this link to your bookmarks bar (Ctrl+Shift+B to show it), or click Copy Bookmarklet"
              >
                Grab Teams Transcript
              </a>
              <button
                type="button"
                className="btn btn-secondary btn-sm"
                onClick={() => void handleCopyBookmarklet()}
              >
                {bookmarkletCopied ? "Copied!" : "Copy Bookmarklet"}
              </button>
            </div>
          </div>

          <ol className="grab-howto-steps">
            <li>
              Show your browser&apos;s bookmarks bar by pressing <code>Ctrl+Shift+B</code> (or{" "}
              <code>Cmd+Shift+B</code> on Mac).
            </li>
            <li>
              Drag the <strong>Grab Teams Transcript</strong> button above onto your bookmarks bar.
              Alternatively, click <strong>Copy Bookmarklet</strong>, press <code>Ctrl+D</code> to
              bookmark any page, click <strong>More...</strong>, and paste the copied code into the{" "}
              <strong>URL</strong> field.
            </li>
            <li>
              Open your Microsoft Teams meeting recap or Microsoft Stream recording tab and make sure
              the <strong>Transcript</strong> panel is visible.
            </li>
            <li>
              Click your <strong>Grab Teams Transcript</strong> bookmark. It will scroll and
              collect the entire transcript automatically and load it into the{" "}
              <strong>Transcript</strong> section below.
            </li>
          </ol>

          {bookmarkletCopied && (
            <p className="engine-hint">
              Bookmarklet copied! Press <code>Ctrl+D</code> &rarr; <strong>More...</strong> &rarr;
              paste into the <strong>URL</strong> field and save.
            </p>
          )}
        </div>
      )}

      {error && (
        <div className="alert alert-error" role="alert">
          <strong>Error:</strong> {error}
        </div>
      )}
    </section>
  );
};
