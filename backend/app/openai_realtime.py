"""OpenAI Realtime API live transcription session adapter."""

import asyncio
import base64
import json
import logging
import time
from typing import Any, Awaitable, Callable, Optional
import uuid

import numpy as np
import websockets

from .audio_processor import decode_audio_chunk
from .config import Settings

logger = logging.getLogger(__name__)

MessageCallback = Callable[[dict], Awaitable[None]]
WsConnectFn = Callable[..., Any]

OPENAI_PCM_SAMPLE_RATE = 24000

_COMMIT = object()  # queue sentinel: commit buffered audio
_CLEAR = object()  # queue sentinel: discard buffered (silent) audio


def resample_to_pcm16_24k(samples: np.ndarray, source_sample_rate: int) -> bytes:
    """Resample mono float32 audio to 24kHz 16-bit signed little-endian PCM bytes."""
    if len(samples) == 0:
        return b""

    if source_sample_rate != OPENAI_PCM_SAMPLE_RATE:
        target_length = max(
            1, int(round(len(samples) * OPENAI_PCM_SAMPLE_RATE / float(source_sample_rate)))
        )
        x_old = np.linspace(0.0, 1.0, num=len(samples), endpoint=False)
        x_new = np.linspace(0.0, 1.0, num=target_length, endpoint=False)
        resampled = np.interp(x_new, x_old, samples).astype(np.float32)
    else:
        resampled = samples

    clipped = np.clip(resampled, -1.0, 1.0)
    pcm16 = (clipped * 32767.0).astype("<i2")
    return pcm16.tobytes()


class OpenAIRealtimeSession:
    """Manages a live transcription session backed by OpenAI's Realtime WebSocket API."""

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
        self._started_at: float = time.monotonic()
        self._total_audio_seconds: float = 0.0
        self._final_segments_emitted: int = 0
        self._current_item_id: Optional[str] = None
        self._partial_buffer: str = ""
        self._partial_start_time: float = 0.0
        self._is_stopping = False
        self._closed = False
        self._completed_event = asyncio.Event()
        self._send_lock = asyncio.Lock()
        self._audio_queue: asyncio.Queue[Any] = asyncio.Queue()
        self._send_task: Optional[asyncio.Task[None]] = None

        # Client-driven commit state (used when openai_commit_mode == "client").
        self._client_commit = settings.openai_commit_mode == "client"
        self._pending_seconds: float = 0.0
        self._trailing_silence: float = 0.0
        self._pending_voiced: bool = False

    async def start(self) -> None:
        """Open the upstream OpenAI Realtime WebSocket and configure transcription."""
        if not self.settings.openai_configured:
            raise RuntimeError(
                "OpenAI API key is not configured. Set OPENAI_API_KEY in backend/.env."
            )

        headers = {
            "Authorization": f"Bearer {self.settings.openai_api_key}",
        }
        self._started_at = time.monotonic()
        self._ws = await self._ws_connect(
            self.settings.openai_realtime_url,
            additional_headers=headers,
        )

        transcription_cfg: dict[str, Any] = {
            "model": self.settings.openai_transcription_model,
        }
        if self.settings.openai_language:
            transcription_cfg["language"] = self.settings.openai_language

        config_event = {
            "type": "session.update",
            "session": {
                "type": "transcription",
                "audio": {
                    "input": {
                        "format": {
                            "type": "audio/pcm",
                            "rate": OPENAI_PCM_SAMPLE_RATE,
                        },
                        "transcription": transcription_cfg,
                        "turn_detection": (
                            None
                            if self._client_commit
                            else self._turn_detection_config()
                        ),
                    }
                },
            },
        }
        await self._ws.send(json.dumps(config_event))
        self._recv_task = asyncio.create_task(
            self._receive_loop(), name=f"openai-recv-{self.session_id}"
        )
        self._send_task = asyncio.create_task(
            self._send_loop(), name=f"openai-send-{self.session_id}"
        )

    def _turn_detection_config(self) -> dict[str, Any]:
        if self.settings.openai_vad_type == "semantic_vad":
            return {
                "type": "semantic_vad",
                "eagerness": self.settings.openai_semantic_vad_eagerness,
            }
        return {
            "type": "server_vad",
            "threshold": self.settings.openai_vad_threshold,
            "prefix_padding_ms": self.settings.openai_vad_prefix_padding_ms,
            "silence_duration_ms": self.settings.openai_vad_silence_ms,
        }

    def ingest_audio(
        self,
        raw_bytes: bytes,
        audio_format: str = "pcm_s16le",
        sample_rate: int = 16000,
        channels: int = 1,
    ) -> float:
        """Decode incoming PCM audio and schedule forwarding to OpenAI Realtime."""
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
        pcm24k = resample_to_pcm16_24k(samples, self.settings.target_sample_rate)
        if pcm24k:
            # Single ordered queue; a sender task drains it so chunks never reorder.
            self._audio_queue.put_nowait(pcm24k)
            if self._client_commit:
                self._maybe_commit(samples, duration)
        return duration

    def _maybe_commit(self, samples: np.ndarray, duration: float) -> None:
        """Cut the stream into short segments so text keeps flowing during continuous speech."""
        rms = float(np.sqrt(np.mean(np.square(samples)))) if len(samples) else 0.0
        voiced = rms >= self.settings.openai_commit_silence_rms
        self._pending_seconds += duration
        if voiced:
            self._pending_voiced = True
            self._trailing_silence = 0.0
        else:
            self._trailing_silence += duration

        min_s = self.settings.openai_commit_min_ms / 1000.0
        max_s = self.settings.openai_commit_max_ms / 1000.0
        at_pause = self._trailing_silence > 0.0 and self._pending_seconds >= min_s
        if not (at_pause or self._pending_seconds >= max_s):
            return

        # Pure silence is dropped rather than transcribed (avoids hallucinated text).
        self._audio_queue.put_nowait(_COMMIT if self._pending_voiced else _CLEAR)
        self._pending_seconds = 0.0
        self._trailing_silence = 0.0
        self._pending_voiced = False

    async def _send_loop(self) -> None:
        while True:
            item = await self._audio_queue.get()
            if item is _COMMIT or item is _CLEAR:
                await self._send_event(
                    "input_audio_buffer.commit" if item is _COMMIT else "input_audio_buffer.clear"
                )
            else:
                await self._send_audio_bytes(item)

    async def _send_event(self, event_type: str) -> None:
        async with self._send_lock:
            if self._ws is not None and not self._closed:
                try:
                    await self._ws.send(json.dumps({"type": event_type}))
                except Exception as exc:
                    logger.warning("OpenAI %s failed in %s: %s", event_type, self.session_id, exc)

    async def _send_audio_bytes(self, pcm24k: bytes) -> None:
        if self._ws is None or self._closed:
            return
        payload = {
            "type": "input_audio_buffer.append",
            "audio": base64.b64encode(pcm24k).decode("ascii"),
        }
        async with self._send_lock:
            if self._ws is not None and not self._closed:
                try:
                    await self._ws.send(json.dumps(payload))
                except Exception as exc:
                    logger.warning("OpenAI send audio failed in %s: %s", self.session_id, exc)

    async def _receive_loop(self) -> None:
        """Listen for OpenAI transcription delta/completed events and forward them."""
        try:
            async for raw_msg in self._ws:
                if self._closed:
                    break
                try:
                    event = json.loads(raw_msg)
                except json.JSONDecodeError:
                    continue

                event_type = event.get("type", "")
                now_sec = round(max(0.0, time.monotonic() - self._started_at), 2)

                if event_type == "conversation.item.input_audio_transcription.delta":
                    item_id = event.get("item_id") or f"oai-{self.session_id}"
                    delta = event.get("delta") or ""
                    if self._current_item_id != item_id:
                        self._current_item_id = item_id
                        self._partial_buffer = ""
                        self._partial_start_time = now_sec
                    self._partial_buffer += delta
                    if self._partial_buffer.strip():
                        await self.send_message(
                            {
                                "type": "transcript_partial",
                                "session_id": self.session_id,
                                "segment_id": item_id,
                                "start_time": self._partial_start_time,
                                "end_time": max(self._partial_start_time, now_sec),
                                "text": self._partial_buffer.strip(),
                                "is_final": False,
                                "language": self.settings.openai_language,
                                "queue_depth": 0,
                            }
                        )

                elif event_type == "conversation.item.input_audio_transcription.completed":
                    item_id = event.get("item_id") or f"oai-{uuid.uuid4().hex[:10]}"
                    transcript = (event.get("transcript") or "").strip()
                    start_time = (
                        self._partial_start_time
                        if self._current_item_id == item_id
                        else now_sec
                    )
                    self._current_item_id = None
                    self._partial_buffer = ""
                    if transcript:
                        self._final_segments_emitted += 1
                        await self.send_message(
                            {
                                "type": "transcript_final",
                                "session_id": self.session_id,
                                "segment_id": item_id,
                                "start_time": start_time,
                                "end_time": max(start_time, now_sec),
                                "text": transcript,
                                "is_final": True,
                                "language": self.settings.openai_language,
                                "queue_depth": 0,
                            }
                        )
                    self._completed_event.set()

                elif event_type == "error":
                    err_obj = event.get("error") or {}
                    err_msg = err_obj.get("message") or "OpenAI transcription error."
                    await self.send_message(
                        {
                            "type": "error",
                            "session_id": self.session_id,
                            "code": "OPENAI_TRANSCRIPTION_ERROR",
                            "message": err_msg,
                            "recoverable": True,
                        }
                    )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            if not self._closed and not self._is_stopping:
                logger.exception("OpenAI Realtime receive loop error in %s: %s", self.session_id, exc)
                await self.send_message(
                    {
                        "type": "error",
                        "session_id": self.session_id,
                        "code": "OPENAI_CONNECTION_ERROR",
                        "message": f"OpenAI live transcription disconnected: {exc}",
                        "recoverable": False,
                    }
                )

    async def stop_and_flush(self) -> None:
        """Commit remaining audio buffer, wait briefly for final transcript, and close."""
        if self._closed:
            return
        self._is_stopping = True

        await self.send_message(
            {
                "type": "session_stopping",
                "session_id": self.session_id,
                "pending_chunks": 0,
            }
        )

        if self._ws is not None:
            self._completed_event.clear()
            try:
                # Let queued audio go out before committing the buffer.
                drain_deadline = time.monotonic() + 2.0
                while not self._audio_queue.empty() and time.monotonic() < drain_deadline:
                    await asyncio.sleep(0.02)
                # In client mode, only commit if unsent speech remains (empty commits error).
                if not self._client_commit or self._pending_voiced:
                    async with self._send_lock:
                        await self._ws.send(json.dumps({"type": "input_audio_buffer.commit"}))
                    try:
                        await asyncio.wait_for(self._completed_event.wait(), timeout=3.0)
                    except asyncio.TimeoutError:
                        pass
            except Exception:
                pass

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
        """Close the OpenAI WebSocket and cancel the receive task."""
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

        for task in (self._send_task, self._recv_task):
            if task is not None and not task.done():
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass
