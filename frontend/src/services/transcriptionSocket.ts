import { ServerMessage } from "../types/transcription";
import { uint8ToBase64 } from "./audioStream";

export interface TranscriptionSocketCallbacks {
  onOpen?: () => void;
  onMessage: (message: ServerMessage) => void;
  onClose?: (event: CloseEvent) => void;
  onError?: (message: string) => void;
  onBackpressureChange?: (isBackpressured: boolean) => void;
}

const MAX_WS_BUFFERED_BYTES = 512 * 1024; // 512 KB backpressure guard

export class TranscriptionSocket {
  private ws: WebSocket | null = null;
  private sessionId: string | null = null;
  private sequence = 0;
  private callbacks: TranscriptionSocketCallbacks;
  private completedResolver: (() => void) | null = null;

  constructor(callbacks: TranscriptionSocketCallbacks) {
    this.callbacks = callbacks;
  }

  get isOpen(): boolean {
    return this.ws !== null && this.ws.readyState === WebSocket.OPEN;
  }

  get currentSessionId(): string | null {
    return this.sessionId;
  }

  connect(wsUrl: string): Promise<string> {
    return new Promise((resolve, reject) => {
      if (this.ws) {
        this.disconnectImmediate();
      }

      this.sequence = 0;
      this.sessionId = null;
      let settled = false;

      const socket = new WebSocket(wsUrl);
      this.ws = socket;

      socket.onopen = () => {
        this.callbacks.onOpen?.();
      };

      socket.onmessage = (event) => {
        try {
          const parsed = JSON.parse(String(event.data)) as ServerMessage;
          if (parsed.type === "session_started") {
            this.sessionId = parsed.session_id;
            if (!settled) {
              settled = true;
              resolve(parsed.session_id);
            }
          } else if (parsed.type === "error" && !settled) {
            settled = true;
            reject(new Error(parsed.message));
          } else if (parsed.type === "session_completed" && this.completedResolver) {
            const done = this.completedResolver;
            this.completedResolver = null;
            done();
          }

          this.callbacks.onMessage(parsed);
        } catch {
          this.callbacks.onError?.("Received malformed message from transcription server.");
        }
      };

      socket.onerror = () => {
        const msg = "WebSocket connection failed. Ensure the backend server is running.";
        this.callbacks.onError?.(msg);
        if (!settled) {
          settled = true;
          reject(new Error(msg));
        }
      };

      socket.onclose = (event) => {
        this.ws = null;
        if (!settled) {
          settled = true;
          reject(new Error(event.reason || "WebSocket closed before session started."));
        }
        if (this.completedResolver) {
          const done = this.completedResolver;
          this.completedResolver = null;
          done();
        }
        this.callbacks.onClose?.(event);
      };
    });
  }

  sendAudioChunk(
    pcmBytes: Uint8Array,
    sampleRate: number,
    channels: number = 1,
    format: "pcm_s16le" | "pcm_f32le" = "pcm_s16le"
  ): boolean {
    if (!this.ws || this.ws.readyState !== WebSocket.OPEN || pcmBytes.length === 0) {
      return false;
    }

    if (this.ws.bufferedAmount > MAX_WS_BUFFERED_BYTES) {
      this.callbacks.onBackpressureChange?.(true);
      return false;
    }

    this.callbacks.onBackpressureChange?.(false);
    this.sequence += 1;

    this.ws.send(
      JSON.stringify({
        type: "audio_chunk",
        session_id: this.sessionId,
        sequence: this.sequence,
        format,
        sample_rate: sampleRate,
        channels,
        data: uint8ToBase64(pcmBytes),
      })
    );
    return true;
  }

  async stopSession(timeoutMs: number = 15000): Promise<void> {
    if (!this.ws || this.ws.readyState !== WebSocket.OPEN) {
      return;
    }

    const waitForCompletion = new Promise<void>((resolve) => {
      this.completedResolver = resolve;
      window.setTimeout(() => {
        if (this.completedResolver === resolve) {
          this.completedResolver = null;
          resolve();
        }
      }, timeoutMs);
    });

    this.ws.send(
      JSON.stringify({
        type: "session_stopping",
        session_id: this.sessionId,
      })
    );

    await waitForCompletion;
    this.disconnectImmediate();
  }

  disconnectImmediate(): void {
    if (this.ws) {
      try {
        this.ws.close(1000, "Client closed");
      } catch {
        // Ignore close errors on already-closed sockets
      }
      this.ws = null;
    }
    this.sessionId = null;
  }
}
