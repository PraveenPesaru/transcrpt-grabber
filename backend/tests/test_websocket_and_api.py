import base64
from dataclasses import dataclass
from typing import Any, List, Tuple

from fastapi.testclient import TestClient
import numpy as np

from app.config import Settings
from app.main import create_app
from app.transcription_service import TranscriptionService


@dataclass
class FakeSeg:
    start: float
    end: float
    text: str


@dataclass
class FakeInfo:
    language: str = "en"


class StubWhisperModel:
    def transcribe(self, audio: np.ndarray, **kwargs: Any) -> Tuple[List[FakeSeg], FakeInfo]:
        duration = len(audio) / 16000.0
        if duration < 0.5:
            return [], FakeInfo()
        return [FakeSeg(0.1, min(1.0, duration), "Test meeting transcript.")], FakeInfo()


def _make_test_app():
    settings = Settings(
        asr_engine="faster_whisper",
        whisper_model="small",
        min_transcribe_seconds=0.5,
        finalize_tail_seconds=2.0,
    )
    service = TranscriptionService(settings=settings, model=StubWhisperModel())
    return create_app(
        settings=settings,
        transcription_service=service,
        load_model_on_startup=False,
    )


def test_health_and_config_endpoints() -> None:
    app = _make_test_app()
    with TestClient(app) as client:
        health = client.get("/health")
        assert health.status_code == 200
        body = health.json()
        assert body["status"] == "ok"
        assert body["model_ready"] is True
        assert body["active_session"] is False

        cfg = client.get("/api/config")
        assert cfg.status_code == 200
        assert cfg.json()["sample_rate"] == 16000
        assert cfg.json()["model_name"] == "small"


def test_websocket_session_lifecycle_and_single_session_lock() -> None:
    app = _make_test_app()
    with TestClient(app) as client:
        with client.websocket_connect("/ws/transcribe") as ws1:
            started = ws1.receive_json()
            assert started["type"] == "session_started"
            session_id = started["session_id"]

            # Second concurrent session must be rejected
            with client.websocket_connect("/ws/transcribe") as ws2:
                err = ws2.receive_json()
                assert err["type"] == "error"
                assert err["code"] == "SESSION_BUSY"

            # Send 1.0s of 16kHz PCM16 silence
            pcm_bytes = np.zeros(16000, dtype="<i2").tobytes()
            ws1.send_json(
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

            partial = ws1.receive_json()
            assert partial["type"] == "transcript_partial"
            assert partial["text"] == "Test meeting transcript."

            ws1.send_json({"type": "session_stopping", "session_id": session_id})

            messages = []
            while True:
                msg = ws1.receive_json()
                messages.append(msg)
                if msg["type"] == "session_completed":
                    break

            types = [m["type"] for m in messages]
            assert "session_stopping" in types
            assert "transcript_final" in types
            assert types[-1] == "session_completed"
