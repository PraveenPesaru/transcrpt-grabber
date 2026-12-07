"""Deepgram (Nova-3) streaming live transcription session adapter.

Exposes the same interface as OpenAIRealtimeSession (start / ingest_audio /
stop_and_flush / cancel) so the WebSocket handler and session manager can use either.
Deepgram returns interim hypotheses every few hundred ms, which are forwarded as
``transcript_partial``; settled utterances are forwarded as ``transcript_final``.
"""

import asyncio
import json
import logging
from typing import Any, Awaitable, Callable, Optional
from urllib.parse import urlencode

import numpy as np
import websockets

from .audio_processor import decode_audio_chunk
from .config import Settings

logger = logging.getLogger(__name__)

MessageCallback = Callable[[dict], Awaitable[None]]
WsConnectFn = Callable[..., Any]

# Force a final when an utterance grows past this size without an endpoint, so the
# live line never becomes one enormous paragraph during continuous speech.
MAX_UTTERANCE_CHARS = 240
KEEPALIVE_SECONDS = 5.0


def float32_to_pcm16_bytes(samples: np.ndarray) -> bytes:
    """Convert mono float32 audio to 16-bit little-endian PCM bytes."""
    return (np.clip(samples, -1.0, 1.0) * 32767.0).astype("<i2").tobytes()


class DeepgramLiveSession:
    """Manages a live transcription session backed by Deepgram's streaming API."""

    def __init__(
        self,
        session_id: str,
        settings: Settings,
        send_message: MessageCallback,
        ws_connect: Optional[WsConnectFn] = None,
    ) -> None:
        self.session_id = session_id
        self.settings = settings
        self.send_message = send_message
        self._ws_connect = ws_connect or websockets.connect

        self._ws: Any = None
        self._recv_task: Optional[asyncio.Task[None]] = None
        self._send_task: Optional[asyncio.Task[None]] = None
        self._keepalive_task: Optional[asyncio.Task[None]] = None
        self._audio_queue: asyncio.Queue[bytes] = asyncio.Queue()

        self._total_audio_seconds = 0.0
        self._final_segments_emitted = 0
        self._segment_counter = 0

        # Current (not yet finalized) utterance.
        self._finals: list[str] = []
        self._last_interim = ""
        self._utt_start: Optional[float] = None
        self._utt_end: float = 0.0

        self._is_stopping = False
        self._closed = False

    # ------------------------------------------------------------------ lifecycle

    def _build_url(self) -> str:
        s = self.settings
        params: list[tuple[str, str]] = [
            ("model", s.deepgram_model),
            ("encoding", "linear16"),
            ("sample_rate", str(s.target_sample_rate)),
            ("channels", "1"),
            ("interim_results", "true"),
            ("punctuate", "true"),
            ("smart_format", "true"),
            ("endpointing", str(s.deepgram_endpointing_ms)),
            ("utterance_end_ms", str(max(1000, s.deepgram_endpointing_ms * 3))),
            ("vad_events", "true"),
        ]
        if s.deepgram_language:
            params.append(("language", s.deepgram_language))
        for term in s.deepgram_keyterm_list:
            params.append(("keyterm", term))
        return f"{s.deepgram_url}?{urlencode(params)}"

    async def start(self) -> None:
        """Open the upstream Deepgram WebSocket."""
        if not self.settings.deepgram_configured:
            raise RuntimeError(
                "Deepgram API key is not configured. Set DEEPGRAM_API_KEY in backend/.env."
            )
        self._ws = await self._ws_connect(
            self._build_url(),
            additional_headers={"Authorization": f"Token {self.settings.deepgram_api_key}"},
        )
        self._recv_task = asyncio.create_task(
            self._receive_loop(), name=f"deepgram-recv-{self.session_id}"
        )
        self._send_task = asyncio.create_task(
            self._send_loop(), name=f"deepgram-send-{self.session_id}"
        )
        self._keepalive_task = asyncio.create_task(
            self._keepalive_loop(), name=f"deepgram-keepalive-{self.session_id}"
        )

    # ------------------------------------------------------------------ audio in

    def ingest_audio(
        self,
        raw_bytes: bytes,
        audio_format: str = "pcm_s16le",
        sample_rate: int = 16000,
        channels: int = 1,
    ) -> float:
        """Decode incoming audio and queue it (in order) for Deepgram."""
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
        self._total_audio_seconds += duration
        self._audio_queue.put_nowait(float32_to_pcm16_bytes(samples))
        return duration

    async def _send_loop(self) -> None:
        while True:
            pcm = await self._audio_queue.get()
            ws = self._ws
            if ws is None or self._closed:
                continue
            try:
                await ws.send(pcm)
            except Exception as exc:
                logger.warning("Deepgram send failed in %s: %s", self.session_id, exc)

    async def _keepalive_loop(self) -> None:
        """Deepgram closes idle sockets after ~10s without audio."""
        while True:
            await asyncio.sleep(KEEPALIVE_SECONDS)
            ws = self._ws
            if ws is None or self._closed:
                return
            try:
                await ws.send(json.dumps({"type": "KeepAlive"}))
            except Exception:
                return

    # ------------------------------------------------------------------ results

    def _next_segment_id(self) -> str:
        return f"dg-{self.session_id}-{self._segment_counter}"

    def _current_text(self, interim: str = "") -> str:
        return " ".join(part for part in [*self._finals, interim] if part).strip()

    async def _emit_partial(self, interim: str = "") -> None:
        text = self._current_text(interim)
        if not text:
            return
        start = self._utt_start if self._utt_start is not None else 0.0
        await self.send_message(
            {
                "type": "transcript_partial",
                "session_id": self.session_id,
                "segment_id": self._next_segment_id(),
                "start_time": round(start, 2),
                "end_time": round(max(start, self._utt_end), 2),
                "text": text,
                "is_final": False,
                "language": self.settings.deepgram_language,
                "queue_depth": 0,
            }
        )

    async def _flush_final(self) -> None:
        """Emit the current utterance as a final segment and reset utterance state."""
        text = self._current_text(self._last_interim)
        if text:
            start = self._utt_start if self._utt_start is not None else 0.0
            self._final_segments_emitted += 1
            await self.send_message(
                {
                    "type": "transcript_final",
                    "session_id": self.session_id,
                    "segment_id": self._next_segment_id(),
                    "start_time": round(start, 2),
                    "end_time": round(max(start, self._utt_end), 2),
                    "text": text,
                    "is_final": True,
                    "language": self.settings.deepgram_language,
                    "queue_depth": 0,
                }
            )
            self._segment_counter += 1
        self._finals = []
        self._last_interim = ""
        self._utt_start = None

    async def _handle_results(self, event: dict) -> None:
        alternatives = (event.get("channel") or {}).get("alternatives") or [{}]
        text = (alternatives[0].get("transcript") or "").strip()
        start = float(event.get("start") or 0.0)
        end = start + float(event.get("duration") or 0.0)
        is_final = bool(event.get("is_final"))
        speech_final = bool(event.get("speech_final"))

        if text and self._utt_start is None:
            self._utt_start = start
        if text:
            self._utt_end = max(self._utt_end, end)

        if is_final:
            if text:
                self._finals.append(text)
            self._last_interim = ""
            if speech_final or len(self._current_text()) >= MAX_UTTERANCE_CHARS:
                await self._flush_final()
            else:
                await self._emit_partial()
        else:
            self._last_interim = text
            await self._emit_partial(text)

    async def _receive_loop(self) -> None:
        try:
            async for raw_msg in self._ws:
                if self._closed:
                    break
                if isinstance(raw_msg, (bytes, bytearray)):
                    continue
                try:
                    event = json.loads(raw_msg)
                except json.JSONDecodeError:
                    continue

                event_type = event.get("type", "")
                if event_type == "Results":
                    await self._handle_results(event)
                elif event_type == "UtteranceEnd":
                    if self._finals:
                        await self._flush_final()
                elif event_type in ("Error", "error"):
                    await self.send_message(
                        {
                            "type": "error",
                            "session_id": self.session_id,
                            "code": "DEEPGRAM_TRANSCRIPTION_ERROR",
                            "message": event.get("description")
                            or event.get("message")
                            or "Deepgram transcription error.",
                            "recoverable": True,
                        }
                    )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            if not self._closed and not self._is_stopping:
                logger.exception("Deepgram receive loop error in %s: %s", self.session_id, exc)
                await self.send_message(
                    {
                        "type": "error",
                        "session_id": self.session_id,
                        "code": "DEEPGRAM_CONNECTION_ERROR",
                        "message": f"Deepgram live transcription disconnected: {exc}",
                        "recoverable": False,
                    }
                )

    # ------------------------------------------------------------------ shutdown

    async def stop_and_flush(self) -> None:
        """Send remaining audio, ask Deepgram to finalize, flush the last utterance, close."""
        if self._closed:
            return
        self._is_stopping = True

        await self.send_message(
            {"type": "session_stopping", "session_id": self.session_id, "pending_chunks": 0}
        )

        if self._ws is not None:
            try:
                deadline = asyncio.get_running_loop().time() + 2.0
                while (
                    not self._audio_queue.empty()
                    and asyncio.get_running_loop().time() < deadline
                ):
                    await asyncio.sleep(0.02)
                await self._ws.send(json.dumps({"type": "CloseStream"}))
                if self._recv_task is not None:
                    # Deepgram sends the remaining results, then closes the socket.
                    await asyncio.wait_for(asyncio.shield(self._recv_task), timeout=5.0)
            except Exception:
                pass

        if self._finals or self._last_interim:
            await self._flush_final()

        await self.cancel()
        await self.send_message(
            {
                "type": "session_completed",
                "session_id": self.session_id,
                "total_audio_seconds": round(self._total_audio_seconds, 2),
                "total_segments": self._final_segments_emitted,
            }
        )

    async def cancel(self) -> None:
        """Close the Deepgram WebSocket and cancel background tasks."""
        if self._closed:
            return
        self._is_stopping = True
        self._closed = True

        if self._ws is not None:
            try:
                await self._ws.close()
            except Exception:
                pass
            self._ws = None

        for task in (self._send_task, self._keepalive_task, self._recv_task):
            if task is not None and not task.done():
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass
