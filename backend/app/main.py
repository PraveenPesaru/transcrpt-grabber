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
from .transcription_service import TranscriptionService
from .websocket_handler import handle_transcribe_websocket


class HealthResponse(BaseModel):
    """Response schema for GET /health."""

    status: str
    engine: str = "moonshine"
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

    engine: str = "moonshine"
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
    transcription_service: Optional[TranscriptionService] = None,
    load_model_on_startup: bool = True,
    openai_ws_connect: Optional[WsConnectFn] = None,
) -> FastAPI:
    """Create and configure the FastAPI application."""
    app_settings = settings or get_settings()
    configure_logging(app_settings.log_level)

    service = transcription_service or TranscriptionService(app_settings)
    manager = SessionManager(app_settings, service, openai_ws_connect=openai_ws_connect)

    @asynccontextmanager
    async def lifespan(app_instance: FastAPI):
        if load_model_on_startup and not service.is_ready and app_settings.asr_engine != "openai":
            try:
                service.load_model()
            except Exception:
                # Error is already logged and stored in service.load_error for /health and UI reporting
                pass
        app_instance.state.settings = app_settings
        app_instance.state.transcription_service = service
        app_instance.state.session_manager = manager
        try:
            yield
        finally:
            await manager.shutdown()
            service.shutdown()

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

    @app.get("/health", response_model=HealthResponse)
    async def health() -> HealthResponse:
        engine = "faster_whisper" if service.uses_whisper else "moonshine"
        return HealthResponse(
            status="ok" if service.is_ready else "degraded",
            engine=engine,
            model_ready=service.is_ready,
            model_name=app_settings.whisper_model if service.uses_whisper else app_settings.asr_model,
            device=app_settings.whisper_device if service.uses_whisper else app_settings.asr_device,
            compute_type=(
                app_settings.whisper_compute_type if service.uses_whisper else "onnx-quantized"
            ),
            active_session=manager.has_active_session,
            error=service.load_error,
        )

    @app.get("/api/config", response_model=ClientConfigResponse)
    async def client_config() -> ClientConfigResponse:
        engine = (
            "openai"
            if app_settings.asr_engine == "openai"
            else ("faster_whisper" if service.uses_whisper else "moonshine")
        )
        available_engines = {
            "moonshine": EngineStatus(
                available=service.is_ready and not service.uses_whisper,
                model_name=app_settings.asr_model,
                error=service.load_error if not service.uses_whisper else None,
            ),
            "openai": EngineStatus(
                available=app_settings.openai_configured,
                model_name=app_settings.openai_transcription_model,
                error=(
                    None
                    if app_settings.openai_configured
                    else "OPENAI_API_KEY is not configured in backend/.env"
                ),
            ),
        }
        if service.uses_whisper:
            available_engines["faster_whisper"] = EngineStatus(
                available=service.is_ready,
                model_name=app_settings.whisper_model,
                error=service.load_error,
            )

        active_model = (
            app_settings.whisper_model
            if service.uses_whisper
            else app_settings.active_model_name
        )
        active_lang = (
            app_settings.whisper_language
            if service.uses_whisper
            else app_settings.active_language
        )

        return ClientConfigResponse(
            engine=engine,
            sample_rate=app_settings.target_sample_rate,
            chunk_interval_ms=app_settings.chunk_interval_ms,
            audio_format="pcm_s16le",
            channels=1,
            model_name=active_model,
            language=active_lang,
            max_queue_size=app_settings.max_queue_size,
            available_engines=available_engines,
        )

    @app.websocket("/ws/transcribe")
    async def transcribe_ws(websocket: WebSocket) -> None:
        await handle_transcribe_websocket(websocket, manager)

    return app


app = create_app()
