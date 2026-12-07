from typing import Any

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from tests.test_openai_and_analyzer import FakeOpenAIWebSocket


def _make_test_app():
    fake_ws = FakeOpenAIWebSocket()

    async def fake_connect(url: str, **kwargs: Any) -> FakeOpenAIWebSocket:
        return fake_ws

    settings = Settings(
        asr_engine="openai",
        openai_api_key="sk-test-key",
        openai_transcription_model="gpt-4o-transcribe",
    )
    return create_app(settings=settings, openai_ws_connect=fake_connect)


def test_health_and_config_endpoints() -> None:
    app = _make_test_app()
    with TestClient(app) as client:
        health = client.get("/health")
        assert health.status_code == 200
        body = health.json()
        assert body["status"] == "ok"
        assert body["engine"] == "openai"
        assert body["model_ready"] is True
        assert body["active_session"] is False

        cfg = client.get("/api/config")
        assert cfg.status_code == 200
        assert cfg.json()["engine"] == "openai"
        assert cfg.json()["sample_rate"] == 16000
        assert cfg.json()["model_name"] == "gpt-4o-transcribe"


def test_websocket_single_session_lock() -> None:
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

            ws1.send_json({"type": "session_stopping", "session_id": session_id})
            while ws1.receive_json()["type"] != "session_completed":
                pass
