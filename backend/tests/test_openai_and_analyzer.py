import asyncio
import base64
import json
from typing import Any, List

from fastapi.testclient import TestClient
import numpy as np

from app.config import Settings
from app.main import create_app
from app.transcription_service import TranscriptionService


class FakeOpenAIWebSocket:
    """In-memory mock of an upstream OpenAI Realtime WebSocket."""

    def __init__(self) -> None:
        self.sent_events: List[dict[str, Any]] = []
        self._incoming: asyncio.Queue[str | None] = asyncio.Queue()
        self.closed = False

    async def send(self, payload: str) -> None:
        event = json.loads(payload)
        self.sent_events.append(event)
        evt_type = event.get("type")
        if evt_type == "input_audio_buffer.append":
            await self._incoming.put(
                json.dumps(
                    {
                        "type": "conversation.item.input_audio_transcription.delta",
                        "item_id": "item-1",
                        "delta": "Hello Teams ",
                    }
                )
            )
        elif evt_type == "input_audio_buffer.commit":
            await self._incoming.put(
                json.dumps(
                    {
                        "type": "conversation.item.input_audio_transcription.completed",
                        "item_id": "item-1",
                        "transcript": "Hello Teams meeting",
                    }
                )
            )

    async def close(self) -> None:
        self.closed = True
        await self._incoming.put(None)

    def __aiter__(self):
        return self

    async def __anext__(self) -> str:
        item = await self._incoming.get()
        if item is None:
            raise StopAsyncIteration
        return item


def test_openai_not_configured_returns_clear_error() -> None:
    settings = Settings(asr_engine="openai", openai_api_key=None)
    service = TranscriptionService(settings=settings)
    app = create_app(
        settings=settings,
        transcription_service=service,
        load_model_on_startup=False,
    )
    with TestClient(app) as client:
        cfg = client.get("/api/config").json()
        assert cfg["available_engines"]["openai"]["available"] is False

        with client.websocket_connect("/ws/transcribe?engine=openai") as ws:
            err = ws.receive_json()
            assert err["type"] == "error"
            assert err["code"] == "OPENAI_NOT_CONFIGURED"


def test_openai_live_transcription_streaming_and_flush() -> None:
    fake_ws = FakeOpenAIWebSocket()

    async def fake_connect(url: str, **kwargs: Any) -> FakeOpenAIWebSocket:
        assert "realtime" in url
        assert kwargs["additional_headers"]["Authorization"] == "Bearer sk-test-key"
        return fake_ws

    settings = Settings(
        asr_engine="moonshine",
        openai_api_key="sk-test-key",
        openai_transcription_model="gpt-4o-transcribe",
        openai_language="en",
    )
    service = TranscriptionService(settings=settings)
    app = create_app(
        settings=settings,
        transcription_service=service,
        load_model_on_startup=False,
        openai_ws_connect=fake_connect,
    )

    with TestClient(app) as client:
        cfg = client.get("/api/config").json()
        assert cfg["available_engines"]["openai"]["available"] is True
        assert cfg["available_engines"]["openai"]["model_name"] == "gpt-4o-transcribe"

        with client.websocket_connect("/ws/transcribe?engine=openai") as ws:
            started = ws.receive_json()
            assert started["type"] == "session_started"
            session_id = started["session_id"]

            pcm_bytes = np.zeros(8000, dtype="<i2").tobytes()
            ws.send_json(
                {
                    "type": "audio_chunk",
                    "session_id": session_id,
                    "sequence": 1,
                    "format": "pcm_s16le",
                    "sample_rate": 16000,
                    "channels": 1,
                    "data": base64.b64encode(pcm_bytes).decode("ascii"),
                }
            )

            partial = ws.receive_json()
            assert partial["type"] == "transcript_partial"
            assert partial["text"] == "Hello Teams"

            ws.send_json({"type": "session_stopping", "session_id": session_id})

            messages = []
            while True:
                msg = ws.receive_json()
                messages.append(msg)
                if msg["type"] == "session_completed":
                    break

            types = [m["type"] for m in messages]
            assert "transcript_final" in types
            final_msg = next(m for m in messages if m["type"] == "transcript_final")
            assert final_msg["text"] == "Hello Teams meeting"
            assert messages[-1]["type"] == "session_completed"
