"""WebSocket endpoint handler and Pydantic message validation."""

import base64
import binascii
import json
import logging
from typing import Literal, Optional

from fastapi import WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field, ValidationError

from .audio_processor import AudioDecodeError
from .session_manager import SessionBusyError, SessionManager

logger = logging.getLogger(__name__)


class AudioChunkMessage(BaseModel):
    """JSON message carrying base64-encoded PCM audio or metadata."""

    type: Literal["audio_chunk"]
    session_id: Optional[str] = None
    sequence: int = Field(default=0, ge=0)
    format: Literal["pcm_s16le", "pcm_f32le"] = "pcm_s16le"
    sample_rate: int = Field(default=16000, ge=8000, le=96000)
    channels: int = Field(default=1, ge=1, le=8)
    data: Optional[str] = None


class SessionStoppingMessage(BaseModel):
    """Client request to stop capture and flush buffered audio."""

    type: Literal["session_stopping"]
    session_id: Optional[str] = None


async def handle_transcribe_websocket(
    websocket: WebSocket,
    session_manager: SessionManager,
) -> None:
    """Handle bidirectional WebSocket communication for a single meeting session."""
    await websocket.accept()

    requested_engine = (
        websocket.query_params.get("engine") or session_manager.settings.asr_engine
    ).strip().lower()

    if requested_engine not in ("moonshine", "openai", "faster_whisper"):
        await _safe_send_json(
            websocket,
            {
                "type": "error",
                "code": "INVALID_ENGINE",
                "message": f"Unsupported transcription engine: {requested_engine}",
                "recoverable": False,
            },
        )
        await websocket.close(code=1008)
        return

    if requested_engine == "openai":
        if not session_manager.settings.openai_configured:
            await _safe_send_json(
                websocket,
                {
                    "type": "error",
                    "code": "OPENAI_NOT_CONFIGURED",
                    "message": "OpenAI live transcription is not configured. Set OPENAI_API_KEY in backend/.env.",
                    "recoverable": False,
                },
            )
            await websocket.close(code=1008)
            return
    elif not session_manager.transcription_service.is_ready:
        detail = session_manager.transcription_service.load_error
        msg = (
            f"Transcription model failed to load: {detail}"
            if detail
            else "Transcription model is not loaded yet."
        )
        await _safe_send_json(
            websocket,
            {
                "type": "error",
                "code": "MODEL_NOT_READY",
                "message": msg,
                "recoverable": False,
            },
        )
        await websocket.close(code=1013)
        return

    async def send_json(payload: dict) -> None:
        await _safe_send_json(websocket, payload)

    try:
        session = await session_manager.create_session(send_json, engine=requested_engine)
    except SessionBusyError as exc:
        await _safe_send_json(
            websocket,
            {
                "type": "error",
                "code": "SESSION_BUSY",
                "message": str(exc),
                "recoverable": False,
            },
        )
        await websocket.close(code=1008)
        return
    except Exception as exc:
        await _safe_send_json(
            websocket,
            {
                "type": "error",
                "code": "SESSION_START_FAILED",
                "message": f"Failed to start {requested_engine} session: {exc}",
                "recoverable": False,
            },
        )
        await websocket.close(code=1011)
        return

    # Track audio format for optional raw binary WebSocket frames
    stream_format = "pcm_s16le"
    stream_sample_rate = session_manager.settings.target_sample_rate
    stream_channels = 1

    try:
        await send_json(
            {
                "type": "session_started",
                "session_id": session.session_id,
                "sample_rate": session_manager.settings.target_sample_rate,
                "chunk_interval_ms": session_manager.settings.chunk_interval_ms,
                "accepted_formats": ["pcm_s16le", "pcm_f32le"],
            }
        )

        while True:
            message = await websocket.receive()
            msg_type = message.get("type")

            if msg_type == "websocket.disconnect":
                break

            if message.get("bytes") is not None:
                raw_bytes: bytes = message["bytes"]
                try:
                    session.ingest_audio(
                        raw_bytes=raw_bytes,
                        audio_format=stream_format,
                        sample_rate=stream_sample_rate,
                        channels=stream_channels,
                    )
                except AudioDecodeError as exc:
                    await send_json(
                        {
                            "type": "error",
                            "session_id": session.session_id,
                            "code": "INVALID_AUDIO",
                            "message": str(exc),
                            "recoverable": True,
                        }
                    )
                continue

            text_data = message.get("text")
            if text_data is None:
                continue

            try:
                payload = json.loads(text_data)
            except json.JSONDecodeError:
                await send_json(
                    {
                        "type": "error",
                        "session_id": session.session_id,
                        "code": "INVALID_JSON",
                        "message": "WebSocket text frame must be valid JSON.",
                        "recoverable": True,
                    }
                )
                continue

            event_type = payload.get("type")

            if event_type == "audio_chunk":
                try:
                    chunk_msg = AudioChunkMessage.model_validate(payload)
                except ValidationError as exc:
                    await send_json(
                        {
                            "type": "error",
                            "session_id": session.session_id,
                            "code": "VALIDATION_ERROR",
                            "message": f"Invalid audio_chunk payload: {exc.errors()[0]['msg']}",
                            "recoverable": True,
                        }
                    )
                    continue

                stream_format = chunk_msg.format
                stream_sample_rate = chunk_msg.sample_rate
                stream_channels = chunk_msg.channels

                if chunk_msg.data:
                    try:
                        decoded_bytes = base64.b64decode(chunk_msg.data, validate=True)
                        session.ingest_audio(
                            raw_bytes=decoded_bytes,
                            audio_format=chunk_msg.format,
                            sample_rate=chunk_msg.sample_rate,
                            channels=chunk_msg.channels,
                        )
                    except (binascii.Error, AudioDecodeError) as exc:
                        await send_json(
                            {
                                "type": "error",
                                "session_id": session.session_id,
                                "code": "INVALID_AUDIO",
                                "message": f"Failed to decode audio chunk: {exc}",
                                "recoverable": True,
                            }
                        )
                continue

            if event_type == "session_stopping":
                try:
                    SessionStoppingMessage.model_validate(payload)
                except ValidationError as exc:
                    await send_json(
                        {
                            "type": "error",
                            "session_id": session.session_id,
                            "code": "VALIDATION_ERROR",
                            "message": str(exc),
                            "recoverable": True,
                        }
                    )
                    continue

                await session.stop_and_flush()
                await websocket.close(code=1000)
                break

            await send_json(
                {
                    "type": "error",
                    "session_id": session.session_id,
                    "code": "UNKNOWN_MESSAGE_TYPE",
                    "message": f"Unsupported message type: {event_type}",
                    "recoverable": True,
                }
            )

    except WebSocketDisconnect:
        logger.info("WebSocket disconnected for session %s", session.session_id)
    except Exception as exc:
        logger.exception("Unexpected WebSocket error in session %s: %s", session.session_id, exc)
        await send_json(
            {
                "type": "error",
                "session_id": session.session_id,
                "code": "INTERNAL_ERROR",
                "message": "Unexpected server error during transcription session.",
                "recoverable": False,
            }
        )
    finally:
        await session_manager.release_session(session.session_id)


async def _safe_send_json(websocket: WebSocket, payload: dict) -> None:
    """Send JSON over WebSocket without raising if the socket already closed."""
    try:
        await websocket.send_json(payload)
    except Exception:
        pass
