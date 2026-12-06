# Meeting Transcriber Backend

FastAPI backend for real-time meeting transcription using Moonshine Voice (local) or OpenAI Realtime.

## Setup

```bash
cd meeting-transcriber/backend
python -m venv .venv
# Windows PowerShell:
.\.venv\Scripts\Activate.ps1
# macOS / Linux:
# source .venv/bin/activate

pip install -r requirements.txt
copy .env.example .env
```

## Run Server

```bash
uvicorn app.main:app --host 127.0.0.1 --port 8000
```

On first startup with `ASR_ENGINE=moonshine`, Moonshine Voice downloads the configured model (default: `medium-streaming`) to the local cache. When using `ASR_ENGINE=openai`, set `OPENAI_API_KEY` in `backend/.env`.

## Endpoints

- `GET /health` — Backend health, active session status, and model readiness.
- `GET /api/config` — Safe client audio & chunking configuration.
- `WS /ws/transcribe` — Bidirectional WebSocket for audio streaming and transcript updates.

## WebSocket Protocol

### Server -> Client

- `session_started`:
  ```json
  {
    "type": "session_started",
    "session_id": "sess-1234abcd5678",
    "sample_rate": 16000,
    "chunk_interval_ms": 2500,
    "accepted_formats": ["pcm_s16le", "pcm_f32le"]
  }
  ```
- `transcript_partial` / `transcript_final`:
  ```json
  {
    "type": "transcript_final",
    "session_id": "sess-1234abcd5678",
    "segment_id": "seg-0123456789",
    "start_time": 0.4,
    "end_time": 3.2,
    "text": "Hello everyone, let's get started.",
    "is_final": true,
    "language": "en",
    "processing_ms": 420.5,
    "latency_ms": 435.2,
    "queue_depth": 0
  }
  ```
- `session_stopping`: `{ "type": "session_stopping", "session_id": "...", "pending_chunks": 0 }`
- `session_completed`: `{ "type": "session_completed", "session_id": "...", "total_audio_seconds": 42.5, "total_segments": 12 }`
- `error`: `{ "type": "error", "code": "SESSION_BUSY", "message": "...", "recoverable": false }`

### Client -> Server

- `audio_chunk` (JSON with base64 PCM, or raw binary WebSocket frames after metadata):
  ```json
  {
    "type": "audio_chunk",
    "session_id": "sess-1234abcd5678",
    "sequence": 1,
    "format": "pcm_s16le",
    "sample_rate": 16000,
    "channels": 1,
    "data": "<base64-encoded PCM16 bytes>"
  }
  ```
- `session_stopping`: `{ "type": "session_stopping", "session_id": "sess-1234abcd5678" }`

## Streaming Strategy

- The frontend streams 16 kHz mono `pcm_s16le` audio every `CHUNK_INTERVAL_MS` (default 250 ms), avoiding container-header issues with partial WebM/Opus blobs.
- For Moonshine Voice, the backend feeds chunks into a dedicated single-thread executor so inference never blocks the FastAPI event loop, bounded by `MAX_QUEUE_SIZE` and `MAX_BUFFER_SECONDS`.
- For OpenAI Realtime, the backend relays audio chunks over a WebSocket connection to OpenAI and forwards partial/final transcript events back to the client.

## Running Tests

```bash
pytest -v
```
