"""Single-session lifecycle management and bounded-queue transcription worker."""

import asyncio
from collections import deque
from dataclasses import dataclass
import logging
import time
from typing import Awaitable, Callable, Deque, Optional, Tuple, Union
import uuid

import numpy as np

from .audio_processor import decode_audio_chunk
from .config import Settings
from .openai_realtime import OpenAIRealtimeSession, WsConnectFn
from .transcription_service import (
    MoonshineStreamState,
    TranscriptionPassResult,
    TranscriptionService,
)

logger = logging.getLogger(__name__)

MessageCallback = Callable[[dict], Awaitable[None]]


class SessionBusyError(RuntimeError):
    """Raised when a client attempts to start a session while one is already active."""


@dataclass
class SessionStats:
    """Runtime metrics for an active or completed transcription session."""

    chunks_received: int = 0
    dropped_triggers: int = 0
    final_segments_emitted: int = 0
    total_processing_ms: float = 0.0
    last_latency_ms: float = 0.0


class TranscriptionSession:
    """Coordinates audio buffering, bounded queuing, and off-loop transcription."""

    def __init__(
        self,
        session_id: str,
        settings: Settings,
        transcription_service: TranscriptionService,
        send_message: MessageCallback,
    ) -> None:
        self.session_id = session_id
        self.settings = settings
        self.transcription_service = transcription_service
        self.send_message = send_message

        self._audio_chunks: Deque[Tuple[np.ndarray, float]] = deque()
        self._audio_buffered_samples: int = 0
        self._audio_event = asyncio.Event()
        self._moonshine_stop_requested = False
        self._stream_state: Optional[MoonshineStreamState] = None
        self._total_audio_seconds: float = 0.0
        self.stats = SessionStats()

        self._partial_segment_id = f"partial-{session_id}"
        self._had_partial = False
        self._is_stopping = False
        self._closed = False
        self._worker_task: Optional[asyncio.Task[None]] = None

    def start(self) -> None:
        """Start the background transcription worker task."""
        if self._worker_task is None:
            self._worker_task = asyncio.create_task(
                self._moonshine_worker_loop(), name=f"session-worker-{self.session_id}"
            )

    @property
    def queue_depth(self) -> int:
        """Current number of queued transcription items."""
        return len(self._audio_chunks)

    def ingest_audio(
        self,
        raw_bytes: bytes,
        audio_format: str = "pcm_s16le",
        sample_rate: int = 16000,
        channels: int = 1,
    ) -> float:
        """Decode and enqueue/buffer an audio chunk, scheduling inference when ready."""
        if self._is_stopping or self._closed:
            return 0.0

        samples = decode_audio_chunk(
            raw_bytes=raw_bytes,
            audio_format=audio_format,
            sample_rate=sample_rate,
            channels=channels,
            target_sample_rate=self.settings.target_sample_rate,
        )
        if len(samples) == 0:
            return 0.0

        duration = len(samples) / float(self.settings.target_sample_rate)
        self.stats.chunks_received += 1
        self._total_audio_seconds += duration

        return self._enqueue_moonshine_audio(samples, duration)

    def _enqueue_moonshine_audio(self, samples: np.ndarray, duration: float) -> float:
        """Enqueue decoded PCM samples into a bounded, strictly chronological buffer."""
        arrival_ts = time.perf_counter()
        max_samples = int(self.settings.max_buffer_seconds * self.settings.target_sample_rate)

        # Enforce max_buffer_seconds cap by trimming oldest queued chunks if needed
        while self._audio_chunks and (self._audio_buffered_samples + len(samples) > max_samples):
            dropped_samples, _ = self._audio_chunks.popleft()
            self._audio_buffered_samples -= len(dropped_samples)
            self.stats.dropped_triggers += 1
            logger.warning(
                "Session %s audio backlog exceeded %.1fs; dropped %.2fs oldest audio",
                self.session_id,
                self.settings.max_buffer_seconds,
                len(dropped_samples) / float(self.settings.target_sample_rate),
            )

        if len(self._audio_chunks) >= self.settings.max_queue_size:
            # Coalesce with the newest tail chunk so chronological order is preserved
            last_samples, last_ts = self._audio_chunks.pop()
            combined = np.concatenate([last_samples, samples])
            self._audio_chunks.append((combined, last_ts))
        else:
            self._audio_chunks.append((samples, arrival_ts))

        self._audio_buffered_samples += len(samples)
        self._audio_event.set()
        return duration

    async def stop_and_flush(self) -> None:
        """Signal stop, drain pending work, and flush remaining buffered audio."""
        if self._closed:
            return
        self._is_stopping = True

        await self.send_message(
            {
                "type": "session_stopping",
                "session_id": self.session_id,
                "pending_chunks": self.queue_depth,
            }
        )

        # Preserve all queued audio chunks so Moonshine transcribes them before stopping.
        self._moonshine_stop_requested = True
        self._audio_event.set()

        if self._worker_task is not None:
            await self._worker_task

        await self._flush_remaining_audio()
        await self.send_message(
            {
                "type": "session_completed",
                "session_id": self.session_id,
                "total_audio_seconds": round(self._total_audio_seconds, 2),
                "total_segments": self.stats.final_segments_emitted,
            }
        )
        self._closed = True

    async def cancel(self) -> None:
        """Abort the session immediately on unexpected client disconnect."""
        if self._closed:
            return
        self._is_stopping = True
        self._closed = True
        if self._worker_task is not None and not self._worker_task.done():
            self._worker_task.cancel()
            try:
                await self._worker_task
            except asyncio.CancelledError:
                pass
        if self._stream_state is not None and not self._stream_state.closed:
            loop = asyncio.get_running_loop()
            await loop.run_in_executor(
                self.transcription_service.executor,
                self.transcription_service.close_stream,
                self._stream_state,
            )

    async def _moonshine_worker_loop(self) -> None:
        """Feed queued audio chunks into Moonshine's streaming API off the event loop."""
        loop = asyncio.get_running_loop()
        self._stream_state = await loop.run_in_executor(
            self.transcription_service.executor,
            self.transcription_service.create_stream,
            self.session_id,
        )

        while True:
            while not self._audio_chunks:
                if self._moonshine_stop_requested:
                    return
                self._audio_event.clear()
                if not self._audio_chunks and not self._moonshine_stop_requested:
                    await self._audio_event.wait()

            samples, arrival_ts = self._audio_chunks.popleft()
            self._audio_buffered_samples = max(0, self._audio_buffered_samples - len(samples))
            try:
                if len(samples) == 0:
                    continue

                result: TranscriptionPassResult = await loop.run_in_executor(
                    self.transcription_service.executor,
                    self.transcription_service.feed_stream_audio,
                    self._stream_state,
                    samples,
                    self.settings.target_sample_rate,
                )

                latency_ms = round((time.perf_counter() - arrival_ts) * 1000.0, 1)
                self.stats.total_processing_ms += result.processing_ms
                self.stats.last_latency_ms = latency_ms

                if result.final_segments or result.partial_segment is not None:
                    logger.debug(
                        "Session %s stream pass: audio=%.2fs proc=%.1fms latency=%.1fms queue=%d finals=%d",
                        self.session_id,
                        result.audio_duration_seconds,
                        result.processing_ms,
                        latency_ms,
                        len(self._audio_chunks),
                        len(result.final_segments),
                    )
                    await self._emit_pass_result(result, latency_ms)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.exception("Moonshine streaming error in session %s: %s", self.session_id, exc)
                await self.send_message(
                    {
                        "type": "error",
                        "session_id": self.session_id,
                        "code": "TRANSCRIPTION_ERROR",
                        "message": f"Transcription failed: {exc}",
                        "recoverable": True,
                    }
                )

    async def _flush_remaining_audio(self) -> None:
        """Flush remaining audio from Moonshine stream."""
        if self._stream_state is None:
            return
        loop = asyncio.get_running_loop()
        t0 = time.perf_counter()
        result = await loop.run_in_executor(
            self.transcription_service.executor,
            self.transcription_service.stop_stream,
            self._stream_state,
        )
        latency_ms = round((time.perf_counter() - t0) * 1000.0, 1)
        logger.info(
            "Session %s Moonshine flush: proc=%.1fms finals=%d",
            self.session_id,
            result.processing_ms,
            len(result.final_segments),
        )
        await self._emit_pass_result(result, latency_ms, clearing_partial=True)

    async def _emit_pass_result(
        self,
        result: TranscriptionPassResult,
        latency_ms: float,
        clearing_partial: bool = False,
    ) -> None:
        """Send transcript_final and transcript_partial messages over WebSocket."""
        for seg in result.final_segments:
            self.stats.final_segments_emitted += 1
            await self.send_message(
                {
                    "type": "transcript_final",
                    "session_id": self.session_id,
                    "segment_id": seg.segment_id,
                    "start_time": seg.start_time,
                    "end_time": seg.end_time,
                    "text": seg.text,
                    "is_final": True,
                    "language": seg.language,
                    "processing_ms": result.processing_ms,
                    "latency_ms": latency_ms,
                    "queue_depth": self.queue_depth,
                }
            )

        if result.partial_segment is not None:
            self._had_partial = True
            partial = result.partial_segment
            await self.send_message(
                {
                    "type": "transcript_partial",
                    "session_id": self.session_id,
                    "segment_id": partial.segment_id,
                    "start_time": partial.start_time,
                    "end_time": partial.end_time,
                    "text": partial.text,
                    "is_final": False,
                    "language": partial.language,
                    "processing_ms": result.processing_ms,
                    "latency_ms": latency_ms,
                    "queue_depth": self.queue_depth,
                }
            )
        elif self._had_partial or clearing_partial:
            self._had_partial = False
            await self.send_message(
                {
                    "type": "transcript_partial",
                    "session_id": self.session_id,
                    "segment_id": self._partial_segment_id,
                    "start_time": round(self.buffer.committed_time, 2),
                    "end_time": round(self.buffer.buffer_end_time, 2),
                    "text": "",
                    "is_final": False,
                    "language": result.detected_language,
                    "processing_ms": result.processing_ms,
                    "latency_ms": latency_ms,
                    "queue_depth": self.queue_depth,
                }
            )


class SessionManager:
    """Enforces one active meeting transcription session at a time."""

    def __init__(
        self,
        settings: Settings,
        transcription_service: TranscriptionService,
        openai_ws_connect: Optional[WsConnectFn] = None,
    ) -> None:
        self.settings = settings
        self.transcription_service = transcription_service
        self._openai_ws_connect = openai_ws_connect
        self._lock = asyncio.Lock()
        self._active_session: Optional[Union[TranscriptionSession, OpenAIRealtimeSession]] = None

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
    ) -> Union[TranscriptionSession, OpenAIRealtimeSession]:
        """Create and start a new session, raising SessionBusyError if one is active."""
        selected_engine = (engine or self.settings.asr_engine).strip().lower()
        async with self._lock:
            if self._active_session is not None:
                raise SessionBusyError(
                    f"Session {self._active_session.session_id} is already active. "
                    "Only one active meeting session is supported at a time."
                )
            session_id = f"sess-{uuid.uuid4().hex[:12]}"
            if selected_engine == "openai":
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

            session = TranscriptionSession(
                session_id=session_id,
                settings=self.settings,
                transcription_service=self.transcription_service,
                send_message=send_message,
            )
            session.start()
            self._active_session = session
            logger.info("Started transcription session %s (engine=%s)", session_id, selected_engine)
            return session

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
