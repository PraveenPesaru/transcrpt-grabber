import base64
from dataclasses import dataclass
from typing import Any, Callable, List

from fastapi.testclient import TestClient
import numpy as np

from app.config import Settings
from app.main import create_app
from app.transcription_service import TranscriptionService


@dataclass
class FakeMoonshineLine:
    line_id: int
    text: str
    start_time: float
    duration: float
    is_complete: bool = False


@dataclass
class LineStarted:
    line: FakeMoonshineLine
    stream_handle: int = 1


@dataclass
class LineTextChanged:
    line: FakeMoonshineLine
    stream_handle: int = 1


@dataclass
class LineCompleted:
    line: FakeMoonshineLine
    stream_handle: int = 1


class StubMoonshineStream:
    def __init__(self, stream_id: int) -> None:
        self.stream_id = stream_id
        self.listeners: List[Callable[[Any], None]] = []
        self.started = False
        self.stopped = False
        self.closed = False
        self.total_samples = 0

    def add_listener(self, listener: Callable[[Any], None]) -> None:
        self.listeners.append(listener)

    def start(self) -> None:
        self.started = True

    def add_audio(self, audio_data: List[float], sample_rate: int = 16000) -> None:
        self.total_samples += len(audio_data)
        sec = self.total_samples / float(sample_rate)
        if sec < 0.4:
            line = FakeMoonshineLine(line_id=101, text="Hello", start_time=0.0, duration=sec)
            for listener in self.listeners:
                listener(LineTextChanged(line=line))
        else:
            line = FakeMoonshineLine(
                line_id=101,
                text="Hello FastAPI and Kubernetes",
                start_time=0.0,
                duration=sec,
                is_complete=True,
            )
            for listener in self.listeners:
                listener(LineCompleted(line=line))

    def stop(self) -> None:
        self.stopped = True
        line = FakeMoonshineLine(
            line_id=102,
            text="Tail flush complete",
            start_time=0.5,
            duration=0.3,
            is_complete=True,
        )
        for listener in self.listeners:
            listener(LineCompleted(line=line))

    def close(self) -> None:
        self.closed = True


class StubMoonshineTranscriber:
    def __init__(self) -> None:
        self.created_streams: List[StubMoonshineStream] = []
        self.closed = False

    def create_stream(self, update_interval: float | None = None, flags: int = 0) -> StubMoonshineStream:
        stream = StubMoonshineStream(stream_id=len(self.created_streams) + 1)
        self.created_streams.append(stream)
        return stream

    def close(self) -> None:
        self.closed = True


def _make_moonshine_test_app():
    settings = Settings(
        asr_engine="moonshine",
        asr_model="medium_streaming",
        asr_language="en",
        chunk_interval_ms=250,
        max_queue_size=4,
    )
    stub = StubMoonshineTranscriber()
    service = TranscriptionService(settings=settings, transcriber=stub)
    app = create_app(
        settings=settings,
        transcription_service=service,
        load_model_on_startup=False,
    )
    return app, stub


def test_settings_normalizes_model_name_and_keyterms() -> None:
    settings = Settings(
        asr_engine="moonshine",
        asr_model="medium_streaming",
        asr_keyterms="RAG, MCP, LangGraph , .NET",
    )
    assert settings.asr_model == "medium-streaming"
    assert settings.asr_keyterms_list == ["RAG", "MCP", "LangGraph", ".NET"]


def test_moonshine_health_and_config_endpoints() -> None:
    app, _ = _make_moonshine_test_app()
    with TestClient(app) as client:
        health = client.get("/health")
        assert health.status_code == 200
        h = health.json()
        assert h["status"] == "ok"
        assert h["engine"] == "moonshine"
        assert h["model_name"] == "medium-streaming"
        assert h["compute_type"] == "onnx-quantized"

        cfg = client.get("/api/config")
        assert cfg.status_code == 200
        c = cfg.json()
        assert c["engine"] == "moonshine"
        assert c["model_name"] == "medium-streaming"
        assert c["chunk_interval_ms"] == 250


def test_moonshine_websocket_streaming_and_session_isolation() -> None:
    app, stub = _make_moonshine_test_app()
    with TestClient(app) as client:
        # Session 1
        with client.websocket_connect("/ws/transcribe") as ws1:
            started = ws1.receive_json()
            assert started["type"] == "session_started"
            s1_id = started["session_id"]

            # 0.25s chunk -> partial
            chunk_250ms = np.zeros(4000, dtype="<i2").tobytes()
            ws1.send_json(
                {
                    "type": "audio_chunk",
                    "session_id": s1_id,
                    "sequence": 1,
                    "format": "pcm_s16le",
                    "sample_rate": 16000,
                    "channels": 1,
                    "data": base64.b64encode(chunk_250ms).decode("ascii"),
                }
            )
            partial = ws1.receive_json()
            assert partial["type"] == "transcript_partial"
            assert partial["text"] == "Hello"
            assert partial["segment_id"] == f"ms-{s1_id}-101"

            # Another 0.25s chunk -> finalizes line 101
            ws1.send_json(
                {
                    "type": "audio_chunk",
                    "session_id": s1_id,
                    "sequence": 2,
                    "format": "pcm_s16le",
                    "sample_rate": 16000,
                    "channels": 1,
                    "data": base64.b64encode(chunk_250ms).decode("ascii"),
                }
            )
            final1 = ws1.receive_json()
            assert final1["type"] == "transcript_final"
            assert final1["text"] == "Hello FastAPI and Kubernetes"
            assert final1["segment_id"] == f"ms-{s1_id}-101"

            # Stop and flush -> clears partial & emits tail final + session_completed
            ws1.send_json({"type": "session_stopping", "session_id": s1_id})
            msgs = []
            while True:
                msg = ws1.receive_json()
                msgs.append(msg)
                if msg["type"] == "session_completed":
                    break
            types = [m["type"] for m in msgs]
            assert "session_stopping" in types
            assert "transcript_final" in types
            assert types[-1] == "session_completed"

        # Session 2 gets a fresh Moonshine stream
        with client.websocket_connect("/ws/transcribe") as ws2:
            started2 = ws2.receive_json()
            assert started2["type"] == "session_started"
            assert started2["session_id"] != s1_id
            ws2.send_json({"type": "session_stopping", "session_id": started2["session_id"]})
            while ws2.receive_json()["type"] != "session_completed":
                pass

    assert len(stub.created_streams) == 2
    assert stub.created_streams[0].closed is True
    assert stub.created_streams[1].closed is True
