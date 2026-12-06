"""Single-session lifecycle management for OpenAI Realtime transcription."""

import asyncio
import logging
from typing import Awaitable, Callable, Optional
import uuid

from .config import Settings
from .openai_realtime import OpenAIRealtimeSession, WsConnectFn

logger = logging.getLogger(__name__)

MessageCallback = Callable[[dict], Awaitable[None]]


class SessionBusyError(RuntimeError):
    """Raised when a client attempts to start a session while one is already active."""


class SessionManager:
    """Enforces one active meeting transcription session at a time."""

    def __init__(
        self,
        settings: Settings,
        openai_ws_connect: Optional[WsConnectFn] = None,
    ) -> None:
        self.settings = settings
        self._openai_ws_connect = openai_ws_connect
        self._lock = asyncio.Lock()
        self._active_session: Optional[OpenAIRealtimeSession] = None

    @property
    def active_session_id(self) -> Optional[str]:
        """Return the active session ID if a session is currently running."""
        return self._active_session.session_id if self._active_session else None

    @property
    def has_active_session(self) -> bool:
        """Return True if a meeting session is active."""
        return self._active_session is not None

    async def create_session(
        self,
        send_message: MessageCallback,
        engine: Optional[str] = None,
    ) -> OpenAIRealtimeSession:
        """Create and start a new OpenAI session, raising SessionBusyError if one is active."""
        selected_engine = (engine or self.settings.asr_engine).strip().lower()
        if selected_engine != "openai":
            raise ValueError(f"Unsupported transcription engine: {selected_engine}")

        async with self._lock:
            if self._active_session is not None:
                raise SessionBusyError(
                    f"Session {self._active_session.session_id} is already active. "
                    "Only one active meeting session is supported at a time."
                )
            session_id = f"sess-{uuid.uuid4().hex[:12]}"
            oai_session = OpenAIRealtimeSession(
                session_id=session_id,
                settings=self.settings,
                send_message=send_message,
                ws_connect=self._openai_ws_connect,
            )
            await oai_session.start()
            self._active_session = oai_session
            logger.info("Started OpenAI live transcription session %s", session_id)
            return oai_session

    async def release_session(self, session_id: str) -> None:
        """Release the active session slot if it matches session_id."""
        async with self._lock:
            if self._active_session is not None and self._active_session.session_id == session_id:
                await self._active_session.cancel()
                self._active_session = None
                logger.info("Released transcription session %s", session_id)

    async def shutdown(self) -> None:
        """Cancel any active session during server shutdown."""
        async with self._lock:
            if self._active_session is not None:
                await self._active_session.cancel()
                self._active_session = None
