"""ASR model lifecycle and streaming transcription logic."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
import logging
from pathlib import Path
import time
from typing import Any, List, Optional, Protocol

import numpy as np

from .config import Settings

logger = logging.getLogger(__name__)


@dataclass
class TranscriptUpdate:
    """A finalized or provisional transcript segment ready for emission."""

    segment_id: str
    start_time: float
    end_time: float
    text: str
    is_final: bool
    language: Optional[str] = None


@dataclass
class TranscriptionPassResult:
    """Output of a single transcription pass or streaming update."""

    final_segments: List[TranscriptUpdate] = field(default_factory=list)
    partial_segment: Optional[TranscriptUpdate] = None
    detected_language: Optional[str] = None
    processing_ms: float = 0.0
    audio_duration_seconds: float = 0.0
    new_committed_time: float = 0.0


class MoonshineStreamBackend(Protocol):
    """Protocol for Moonshine Stream or test double."""

    def add_listener(self, listener: Any) -> None:
        ...

    def start(self) -> None:
        ...

    def add_audio(self, audio_data: List[float], sample_rate: int = 16000) -> None:
        ...

    def stop(self) -> Any:
        ...

    def close(self) -> None:
        ...


class MoonshineTranscriberBackend(Protocol):
    """Protocol for Moonshine Transcriber or test double."""

    def create_stream(self, update_interval: Optional[float] = None, flags: int = 0) -> MoonshineStreamBackend:
        ...

    def close(self) -> None:
        ...


class _MoonshineEventCollector:
    """Collects Moonshine stream events synchronously during an executor call."""

    def __init__(self, session_id: str, language: Optional[str]) -> None:
        self.session_id = session_id
        self.language = language
        self.final_segments: List[TranscriptUpdate] = []
        self.partial_segment: Optional[TranscriptUpdate] = None
        self.errors: List[str] = []

    def reset(self) -> None:
        self.final_segments = []
        self.partial_segment = None
        self.errors = []

    def _segment_id(self, line_id: int) -> str:
        return f"ms-{self.session_id}-{line_id}"

    def _build_update(self, line: Any, is_final: bool) -> TranscriptUpdate:
        start_time = max(0.0, float(getattr(line, "start_time", 0.0)))
        duration = max(0.0, float(getattr(line, "duration", 0.0)))
        end_time = max(start_time, start_time + duration)
        text = (getattr(line, "text", "") or "").strip()
        return TranscriptUpdate(
            segment_id=self._segment_id(int(getattr(line, "line_id", 0))),
            start_time=round(start_time, 2),
            end_time=round(end_time, 2),
            text=text,
            is_final=is_final,
            language=self.language,
        )

    def __call__(self, event: Any) -> None:
        event_type = type(event).__name__
        if event_type == "Error":
            err = getattr(event, "error", None)
            self.errors.append(str(err) if err is not None else "Unknown Moonshine stream error")
            return

        line = getattr(event, "line", None)
        if line is None:
            return

        if event_type == "LineCompleted":
            update = self._build_update(line, is_final=True)
            if update.text:
                self.final_segments.append(update)
            if self.partial_segment and self.partial_segment.segment_id == update.segment_id:
                self.partial_segment = None
        elif event_type in ("LineStarted", "LineTextChanged", "LineUpdated"):
            if getattr(line, "is_complete", False):
                return
            update = self._build_update(line, is_final=False)
            if update.text:
                self.partial_segment = update


@dataclass
class MoonshineStreamState:
    """Per-session Moonshine stream handle and event collector."""

    session_id: str
    stream: MoonshineStreamBackend
    collector: _MoonshineEventCollector
    closed: bool = False


class TranscriptionService:
    """Manages the shared Moonshine Voice ASR model off the event loop."""

    def __init__(
        self,
        settings: Settings,
        transcriber: Optional[MoonshineTranscriberBackend] = None,
    ) -> None:
        self.settings = settings
        self._transcriber: Optional[MoonshineTranscriberBackend] = transcriber
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="moonshine-worker")
        self._load_error: Optional[str] = None

    @property
    def is_ready(self) -> bool:
        """Return True if the configured ASR model is loaded and ready."""
        return self._transcriber is not None

    @property
    def load_error(self) -> Optional[str]:
        """Return startup model load error, if any."""
        return self._load_error

    def load_model(self) -> None:
        """Load the configured ASR model once at startup."""
        if self.is_ready:
            return
        self._load_moonshine_model()

    def _load_moonshine_model(self) -> None:
        """Load the Moonshine Voice streaming model onto local CPU."""
        start = time.perf_counter()
        logger.info(
            "Loading Moonshine Voice model=%s language=%s device=%s update_interval=%.2fs",
            self.settings.asr_model,
            self.settings.asr_language,
            self.settings.asr_device,
            self.settings.asr_update_interval,
        )
        try:
            from moonshine_voice import (
                Transcriber,
                get_model_for_language,
                string_to_model_arch,
            )

            wanted_arch = string_to_model_arch(self.settings.asr_model)
            cache_root = (
                Path(self.settings.asr_model_cache_dir)
                if self.settings.asr_model_cache_dir
                else None
            )
            model_path, model_arch = get_model_for_language(
                wanted_language=self.settings.asr_language,
                wanted_model_arch=wanted_arch,
                cache_root=cache_root,
            )

            options: dict[str, Any] = {}
            if self.settings.asr_keyterm_boost is not None:
                options["keyterm_boost"] = str(self.settings.asr_keyterm_boost)

            transcriber = Transcriber(
                model_path=model_path,
                model_arch=model_arch,
                update_interval=self.settings.asr_update_interval,
                options=options or None,
            )

            keyterms = self.settings.asr_keyterms_list
            if keyterms:
                try:
                    transcriber.set_keyterms(keyterms)
                    logger.info("Configured %d Moonshine keyterms", len(keyterms))
                except Exception as exc:
                    logger.warning("Could not apply Moonshine keyterms: %s", exc)

            self._transcriber = transcriber
            self._load_error = None
            elapsed_ms = (time.perf_counter() - start) * 1000.0
            logger.info("Moonshine Voice model loaded from %s in %.1f ms", model_path, elapsed_ms)
        except Exception as exc:
            self._load_error = str(exc)
            logger.exception("Failed to load Moonshine Voice model: %s", exc)
            raise

    def shutdown(self) -> None:
        """Shut down the dedicated inference thread pool and release model resources."""
        self._executor.shutdown(wait=True)
        if self._transcriber is not None:
            try:
                self._transcriber.close()
            except Exception as exc:
                logger.warning("Error closing Moonshine transcriber: %s", exc)
            self._transcriber = None

    @property
    def executor(self) -> ThreadPoolExecutor:
        """Dedicated single-thread executor so inference never blocks the event loop."""
        return self._executor

    def create_stream(self, session_id: str) -> MoonshineStreamState:
        """Create and start an isolated Moonshine stream for a session (run on executor)."""
        if self._transcriber is None:
            raise RuntimeError("Moonshine transcriber is not loaded")

        collector = _MoonshineEventCollector(
            session_id=session_id,
            language=self.settings.asr_language,
        )
        stream = self._transcriber.create_stream(
            update_interval=self.settings.asr_update_interval,
        )
        stream.add_listener(collector)
        stream.start()
        return MoonshineStreamState(
            session_id=session_id,
            stream=stream,
            collector=collector,
        )

    def feed_stream_audio(
        self,
        state: MoonshineStreamState,
        samples: np.ndarray,
        sample_rate: int,
    ) -> TranscriptionPassResult:
        """Feed an audio chunk into Moonshine's streaming API and collect emitted updates."""
        if state.closed or len(samples) == 0:
            return TranscriptionPassResult(detected_language=self.settings.asr_language)

        t0 = time.perf_counter()
        state.collector.reset()
        state.stream.add_audio(samples.tolist(), sample_rate)
        processing_ms = (time.perf_counter() - t0) * 1000.0

        if state.collector.errors:
            raise RuntimeError("; ".join(state.collector.errors))

        return TranscriptionPassResult(
            final_segments=list(state.collector.final_segments),
            partial_segment=state.collector.partial_segment,
            detected_language=self.settings.asr_language,
            processing_ms=round(processing_ms, 1),
            audio_duration_seconds=round(len(samples) / float(sample_rate), 2),
        )

    def stop_stream(self, state: MoonshineStreamState) -> TranscriptionPassResult:
        """Stop and flush a Moonshine stream, returning any finalized tail segments."""
        if state.closed:
            return TranscriptionPassResult(detected_language=self.settings.asr_language)

        t0 = time.perf_counter()
        state.collector.reset()
        try:
            state.stream.stop()
        finally:
            state.closed = True
            try:
                state.stream.close()
            except Exception as exc:
                logger.warning("Error closing Moonshine stream for %s: %s", state.session_id, exc)

        processing_ms = (time.perf_counter() - t0) * 1000.0
        if state.collector.errors:
            raise RuntimeError("; ".join(state.collector.errors))

        return TranscriptionPassResult(
            final_segments=list(state.collector.final_segments),
            partial_segment=None,
            detected_language=self.settings.asr_language,
            processing_ms=round(processing_ms, 1),
        )

    def close_stream(self, state: MoonshineStreamState) -> None:
        """Abort and close a Moonshine stream without raising."""
        if state.closed:
            return
        state.closed = True
        try:
            state.stream.close()
        except Exception as exc:
            logger.warning("Error closing Moonshine stream for %s: %s", state.session_id, exc)
