"""Tests for the Deepgram streaming engine adapter."""

import asyncio
import base64
import json
from typing import Any

import numpy as np
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app


def _results(text: str, start: float, dur: float, is_final: bool, speech_final: bool = False) -> str:
    return json.dumps(
        {
            "type": "Results",
            "start": start,
            "duration": dur,
            "is_final": is_final,
            "speech_final": speech_final,
            "channel": {"alternatives": [{"transcript": text}]},
        }
    )


class FakeDeepgramWebSocket:
    def __init__(self) -> None:
        self._incoming: asyncio.Queue[Any] = asyncio.Queue()
        self.audio_frames: list[bytes] = []
        self.control: list[dict] = []
        self.closed = False
        self._scripted = False

    async def send(self, payload: Any) -> None:
        if isinstance(payload, (bytes, bytearray)):
            self.audio_frames.append(bytes(payload))
            if not self._scripted:
                self._scripted = True
                await self._incoming.put(_results("hello", 0.0, 0.5, False))
                await self._incoming.put(_results("hello teams", 0.0, 1.0, False))
                await self._incoming.put(_results("Hello Teams.", 0.0, 1.0, True))
                await self._incoming.put(_results("", 1.0, 0.3, True, speech_final=True))
            return
        event = json.loads(payload)
        self.control.append(event)
        if event.get("type") == "CloseStream":
            await self._incoming.put(_results("Bye now", 2.0, 0.8, True))
            await self._incoming.put(None)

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


def test_deepgram_not_configured_returns_clear_error() -> None:
    app = create_app(settings=Settings(deepgram_api_key=None, openai_api_key="x"))
    with TestClient(app) as client:
        cfg = client.get("/api/config").json()
        assert cfg["available_engines"]["deepgram"]["available"] is False
        assert cfg["available_engines"]["openai"]["available"] is True
        with client.websocket_connect("/ws/transcribe?engine=deepgram") as ws:
            err = ws.receive_json()
            assert err["code"] == "DEEPGRAM_NOT_CONFIGURED"


def test_deepgram_streams_partials_finals_and_flushes_on_stop() -> None:
    fake_ws = FakeDeepgramWebSocket()
    captured: dict[str, Any] = {}

    async def fake_connect(url: str, **kwargs: Any) -> FakeDeepgramWebSocket:
        captured["url"] = url
        captured["headers"] = kwargs["additional_headers"]
        return fake_ws

    settings = Settings(deepgram_api_key="dg-test", deepgram_keyterms="BizTalk, HLD")
    app = create_app(settings=settings, deepgram_ws_connect=fake_connect)

    with TestClient(app) as client:
        cfg = client.get("/api/config").json()
        assert cfg["available_engines"]["deepgram"]["model_name"] == "nova-3"

        with client.websocket_connect("/ws/transcribe?engine=deepgram") as ws:
            started = ws.receive_json()
            assert started["type"] == "session_started"
            sid = started["session_id"]

            pcm = (np.random.randn(8000) * 3000).astype("<i2").tobytes()
            ws.send_json(
                {
                    "type": "audio_chunk",
                    "session_id": sid,
                    "sequence": 1,
                    "format": "pcm_s16le",
                    "sample_rate": 16000,
                    "channels": 1,
                    "data": base64.b64encode(pcm).decode("ascii"),
                }
            )

            seen = [ws.receive_json() for _ in range(4)]
            assert [m["type"] for m in seen] == [
                "transcript_partial",
                "transcript_partial",
                "transcript_partial",
                "transcript_final",
            ]
            assert seen[1]["text"] == "hello teams"
            assert seen[3]["text"] == "Hello Teams."
            # Partial and final of one utterance share a segment id (UI replaces the line).
            assert seen[0]["segment_id"] == seen[3]["segment_id"]

            ws.send_json({"type": "session_stopping", "session_id": sid})
            tail = []
            while True:
                msg = ws.receive_json()
                tail.append(msg)
                if msg["type"] == "session_completed":
                    break

            finals = [m for m in tail if m["type"] == "transcript_final"]
            assert [m["text"] for m in finals] == ["Bye now"]
            assert finals[0]["segment_id"] != seen[3]["segment_id"]
            assert tail[-1]["total_segments"] == 2

    assert captured["headers"]["Authorization"] == "Token dg-test"
    assert "model=nova-3" in captured["url"]
    assert "encoding=linear16" in captured["url"]
    assert "interim_results=true" in captured["url"]
    assert "keyterm=BizTalk" in captured["url"] and "keyterm=HLD" in captured["url"]
    assert len(fake_ws.audio_frames) == 1 and len(fake_ws.audio_frames[0]) == 16000
    assert any(c.get("type") == "CloseStream" for c in fake_ws.control)
