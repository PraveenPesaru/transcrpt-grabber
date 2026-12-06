# Real-Time Meeting Transcriber

A local, privacy-preserving web application that captures audio from a Microsoft Teams meeting browser tab and transcribes speech in near real time using **Faster-Whisper** — with no external APIs or API keys required.

## Project Structure

```
meeting-transcriber/
├── frontend/   # React + TypeScript + Vite UI & Web Audio PCM capture
└── backend/    # FastAPI + Uvicorn + Faster-Whisper WebSocket server
```

## Prerequisites

- **Python 3.11+** (tested on Python 3.14)
- **Node.js 18+** and **npm**
- **Google Chrome** or **Microsoft Edge** (for `getDisplayMedia` tab audio sharing)

## Quick Start

### 1. Start the Backend

```bash
cd meeting-transcriber/backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1   # Windows PowerShell
pip install -r requirements.txt
copy .env.example .env
uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Wait until the logs confirm the Faster-Whisper `small` model is loaded (or check `http://127.0.0.1:8000/health`).

### 2. Start the Frontend

In a second terminal:

```bash
cd meeting-transcriber/frontend
npm install
copy .env.example .env
npm run dev
```

Open `http://127.0.0.1:5173` in Chrome or Edge.

## Using with Microsoft Teams

1. Join your Microsoft Teams meeting in the browser (Chrome or Edge).
2. Open the **Real-Time Meeting Transcriber** tab.
3. Click **Start Listening**.
4. In the browser's screen/tab picker, switch to **Chrome Tab** / **Microsoft Edge Tab**, select your Microsoft Teams tab, and check **Share tab audio**.
5. Speak or play meeting audio — provisional and finalized transcript segments will appear in real time.
6. Click **Stop Listening** when done to flush any remaining buffered audio, then **Copy** or **Download .txt**.

## Configuration

See [backend/.env.example](backend/.env.example) for Whisper model (`WHISPER_MODEL`, `WHISPER_DEVICE`, `WHISPER_COMPUTE_TYPE`, `WHISPER_LANGUAGE`) and rolling-window settings, and [frontend/.env.example](frontend/.env.example) for WebSocket/API URLs.

## Running Tests

Backend:
```bash
cd meeting-transcriber/backend
.venv\Scripts\python.exe -m pytest -v
```

Frontend:
```bash
cd meeting-transcriber/frontend
npm test
npm run build
```
