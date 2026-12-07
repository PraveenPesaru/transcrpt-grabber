"""FastAPI application entry point for Real-Time Meeting Transcriber."""

from contextlib import asynccontextmanager
import logging
from typing import Optional

from fastapi import FastAPI, WebSocket
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from .config import Settings, get_settings
from .openai_realtime import WsConnectFn
from .session_manager import SessionManager
from .websocket_handler import handle_transcribe_websocket


class HealthResponse(BaseModel):
    """Response schema for GET /health."""

    status: str
    engine: str = "openai"
    model_ready: bool
    model_name: str
    device: str
    compute_type: str
    active_session: bool
    error: Optional[str] = None


class EngineStatus(BaseModel):
    """Availability and model metadata for a live transcription engine."""

    available: bool
    model_name: str
    error: Optional[str] = None


class ClientConfigResponse(BaseModel):
    """Safe, non-sensitive client configuration returned by GET /api/config."""

    engine: str = "openai"
    sample_rate: int
    chunk_interval_ms: int
    audio_format: str
    channels: int
    model_name: str
    language: Optional[str] = None
    max_queue_size: int
    available_engines: dict[str, EngineStatus] = {}


def configure_logging(level: str) -> None:
    """Configure structured root logging."""
    logging.basicConfig(
        level=getattr(logging, level.upper(), logging.INFO),
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    )


def create_app(
    settings: Optional[Settings] = None,
    openai_ws_connect: Optional[WsConnectFn] = None,
    deepgram_ws_connect: Optional[WsConnectFn] = None,
) -> FastAPI:
    """Create and configure the FastAPI application."""
    app_settings = settings or get_settings()
    configure_logging(app_settings.log_level)

    manager = SessionManager(
        app_settings,
        openai_ws_connect=openai_ws_connect,
        deepgram_ws_connect=deepgram_ws_connect,
    )

    @asynccontextmanager
    async def lifespan(app_instance: FastAPI):
        app_instance.state.settings = app_settings
        app_instance.state.session_manager = manager
        try:
            yield
        finally:
            await manager.shutdown()

    app = FastAPI(
        title="Real-Time Meeting Transcriber",
        version="1.0.0",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=app_settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    _KEY_NAMES = {"openai": "OPENAI_API_KEY", "deepgram": "DEEPGRAM_API_KEY"}

    @app.get("/health", response_model=HealthResponse)
    async def health() -> HealthResponse:
        engine = app_settings.asr_engine
        ready = app_settings.engine_configured(engine)
        return HealthResponse(
            status="ok" if ready else "degraded",
            engine=engine,
            model_ready=ready,
            model_name=app_settings.model_name_for(engine),
            device="cloud",
            compute_type="realtime-ws",
            active_session=manager.has_active_session,
            error=None if ready else f"{_KEY_NAMES[engine]} is not configured in backend/.env",
        )

    @app.get("/api/config", response_model=ClientConfigResponse)
    async def client_config() -> ClientConfigResponse:
        available_engines = {
            name: EngineStatus(
                available=app_settings.engine_configured(name),
                model_name=app_settings.model_name_for(name),
                error=(
                    None
                    if app_settings.engine_configured(name)
                    else f"{_KEY_NAMES[name]} is not configured in backend/.env"
                ),
            )
            for name in ("openai", "deepgram")
        }

        return ClientConfigResponse(
            engine=app_settings.asr_engine,
            sample_rate=app_settings.target_sample_rate,
            chunk_interval_ms=app_settings.chunk_interval_ms,
            audio_format="pcm_s16le",
            channels=1,
            model_name=app_settings.active_model_name,
            language=app_settings.active_language,
            max_queue_size=app_settings.max_queue_size,
            available_engines=available_engines,
        )

    @app.websocket("/ws/transcribe")
    async def transcribe_ws(websocket: WebSocket) -> None:
        await handle_transcribe_websocket(websocket, manager)

    return app


app = create_app()
