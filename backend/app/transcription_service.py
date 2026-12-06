"""ASR model lifecycle and streaming/rolling-window transcription logic."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
import logging
import os
from pathlib import Path
import time
from typing import Any, List, Optional, Protocol, Tuple
import uuid

import numpy as np

from .audio_processor import AudioWindow
from .config import Settings

logger = logging.getLogger(__name__)


@dataclass
class RawWord:
    """Normalized word-level timestamp returned by Faster-Whisper."""

    start: float
    end: float
    word: str


@dataclass
class RawTranscriptSegment:
    """Normalized segment returned by Faster-Whisper."""

    start: float
    end: float
    text: str
    words: List[RawWord] = field(default_factory=list)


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


class WhisperBackend(Protocol):
    """Protocol for Faster-Whisper model or test double."""

    def transcribe(self, audio: np.ndarray, **kwargs: Any) -> Tuple[Any, Any]:
        ...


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
    """Manages the shared ASR model (Moonshine Voice or Faster-Whisper rollback) off the event loop."""

    def __init__(
        self,
        settings: Settings,
        model: Optional[WhisperBackend] = None,
        transcriber: Optional[MoonshineTranscriberBackend] = None,
    ) -> None:
        self.settings = settings
        self._model: Optional[WhisperBackend] = model
        self._transcriber: Optional[MoonshineTranscriberBackend] = transcriber
        worker_prefix = "whisper-worker" if self.uses_whisper else "moonshine-worker"
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix=worker_prefix)
        self._load_error: Optional[str] = None

    @property
    def uses_whisper(self) -> bool:
        """Return True if Faster-Whisper rollback engine is active."""
        return self._model is not None or self.settings.asr_engine == "faster_whisper"

    @property
    def is_ready(self) -> bool:
        """Return True if the configured ASR model is loaded and ready."""
        if self.uses_whisper:
            return self._model is not None
        return self._transcriber is not None

    @property
    def load_error(self) -> Optional[str]:
        """Return startup model load error, if any."""
        return self._load_error

    def load_model(self) -> None:
        """Load the configured ASR model once at startup."""
        if self.is_ready:
            return
        if self.uses_whisper:
            self._load_whisper_model()
        else:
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

    def _load_whisper_model(self) -> None:
        """Load the Faster-Whisper rollback model once at startup."""
        start = time.perf_counter()
        logger.info(
            "Loading Faster-Whisper model=%s device=%s compute_type=%s",
            self.settings.whisper_model,
            self.settings.whisper_device,
            self.settings.whisper_compute_type,
        )
        try:
            from faster_whisper import WhisperModel

            cpu_threads = (
                self.settings.whisper_cpu_threads
                if self.settings.whisper_cpu_threads > 0
                else min(8, os.cpu_count() or 4)
            )

            self._model = WhisperModel(
                self.settings.whisper_model,
                device=self.settings.whisper_device,
                compute_type=self.settings.whisper_compute_type,
                cpu_threads=cpu_threads,
            )
            self._load_error = None
            elapsed_ms = (time.perf_counter() - start) * 1000.0
            logger.info("Faster-Whisper model loaded in %.1f ms", elapsed_ms)
        except Exception as exc:
            self._load_error = str(exc)
            logger.exception("Failed to load Faster-Whisper model: %s", exc)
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

    def transcribe_window(
        self,
        window: AudioWindow,
        committed_time: float,
        partial_segment_id: str,
        is_final_flush: bool = False,
    ) -> TranscriptionPassResult:
        """Run Faster-Whisper on an audio window and split into final vs partial updates."""
        if self._model is None:
            raise RuntimeError("Transcription model is not loaded")

        if len(window.samples) == 0:
            return TranscriptionPassResult(new_committed_time=committed_time)

        t0 = time.perf_counter()
        transcribe_kwargs: dict[str, Any] = {
            "language": self.settings.whisper_language,
            "beam_size": self.settings.whisper_beam_size,
            "vad_filter": self.settings.whisper_vad_filter,
            "condition_on_previous_text": False,
            "word_timestamps": self.settings.whisper_word_timestamps,
        }
        if self.settings.whisper_vad_filter:
            transcribe_kwargs["vad_parameters"] = {
                "min_silence_duration_ms": 400,
                "speech_pad_ms": 200,
            }

        segments_iter, info = self._model.transcribe(window.samples, **transcribe_kwargs)

        raw_segments: List[RawTranscriptSegment] = []
        for seg in segments_iter:
            text = (getattr(seg, "text", "") or "").strip()
            if text:
                raw_words: List[RawWord] = []
                for w in getattr(seg, "words", None) or []:
                    w_text = getattr(w, "word", "") or ""
                    if w_text.strip():
                        raw_words.append(
                            RawWord(
                                start=float(getattr(w, "start", 0.0)),
                                end=float(getattr(w, "end", 0.0)),
                                word=w_text,
                            )
                        )
                raw_segments.append(
                    RawTranscriptSegment(
                        start=float(getattr(seg, "start", 0.0)),
                        end=float(getattr(seg, "end", 0.0)),
                        text=text,
                        words=raw_words,
                    )
                )

        processing_ms = (time.perf_counter() - t0) * 1000.0
        detected_language = getattr(info, "language", None) or self.settings.whisper_language

        return self._partition_segments(
            raw_segments=raw_segments,
            window_start_time=window.start_time,
            window_end_time=window.end_time,
            committed_time=committed_time,
            partial_segment_id=partial_segment_id,
            detected_language=detected_language,
            processing_ms=processing_ms,
            audio_duration_seconds=window.duration_seconds,
            is_final_flush=is_final_flush,
        )

    def _partition_segments(
        self,
        raw_segments: List[RawTranscriptSegment],
        window_start_time: float,
        window_end_time: float,
        committed_time: float,
        partial_segment_id: str,
        detected_language: Optional[str],
        processing_ms: float,
        audio_duration_seconds: float,
        is_final_flush: bool,
    ) -> TranscriptionPassResult:
        """Partition window segments into newly finalized segments and a provisional tail."""
        finalize_cutoff = (
            window_end_time
            if is_final_flush
            else max(0.0, window_end_time - self.settings.finalize_tail_seconds)
        )

        final_segments: List[TranscriptUpdate] = []
        provisional_segments: List[Tuple[float, float, str]] = []
        new_committed_time = committed_time

        for seg in raw_segments:
            abs_start = window_start_time + seg.start
            abs_end = max(abs_start, window_start_time + seg.end)

            # Skip segments already covered by previously finalized audio.
            # A small 0.15s tolerance prevents boundary jitter from duplicating segments.
            if abs_end <= committed_time + 0.15:
                continue
            if abs_start < committed_time - 0.10 and abs_end <= committed_time + 0.35:
                continue

            clamped_start = max(abs_start, committed_time)

            if is_final_flush or abs_end <= finalize_cutoff:
                final_segments.append(
                    TranscriptUpdate(
                        segment_id=f"seg-{uuid.uuid4().hex[:10]}",
                        start_time=round(clamped_start, 2),
                        end_time=round(abs_end, 2),
                        text=seg.text,
                        is_final=True,
                        language=detected_language,
                    )
                )
                new_committed_time = max(new_committed_time, abs_end)
            elif seg.words and abs_start < finalize_cutoff:
                # Split long uninterrupted segments at word boundaries so speech
                # cannot fall off the left edge of the rolling window.
                final_words: List[RawWord] = []
                tail_words: List[RawWord] = []
                for w in seg.words:
                    w_abs_end = window_start_time + w.end
                    if w_abs_end <= committed_time + 0.12:
                        continue
                    if w_abs_end <= finalize_cutoff:
                        final_words.append(w)
                    else:
                        tail_words.append(w)

                if final_words:
                    final_text = "".join(w.word for w in final_words).strip()
                    f_start = max(window_start_time + final_words[0].start, committed_time)
                    f_end = max(f_start, window_start_time + final_words[-1].end)
                    if final_text:
                        final_segments.append(
                            TranscriptUpdate(
                                segment_id=f"seg-{uuid.uuid4().hex[:10]}",
                                start_time=round(f_start, 2),
                                end_time=round(f_end, 2),
                                text=final_text,
                                is_final=True,
                                language=detected_language,
                            )
                        )
                        new_committed_time = max(new_committed_time, f_end)

                if tail_words:
                    tail_text = "".join(w.word for w in tail_words).strip()
                    t_start = max(window_start_time + tail_words[0].start, new_committed_time)
                    t_end = max(t_start, window_start_time + tail_words[-1].end)
                    if tail_text:
                        provisional_segments.append((t_start, t_end, tail_text))
            else:
                provisional_segments.append((clamped_start, abs_end, seg.text))

        partial_update: Optional[TranscriptUpdate] = None
        if not is_final_flush and provisional_segments:
            combined_text = " ".join(item[2] for item in provisional_segments).strip()
            partial_update = TranscriptUpdate(
                segment_id=partial_segment_id,
                start_time=round(provisional_segments[0][0], 2),
                end_time=round(provisional_segments[-1][1], 2),
                text=combined_text,
                is_final=False,
                language=detected_language,
            )

        return TranscriptionPassResult(
            final_segments=final_segments,
            partial_segment=partial_update,
            detected_language=detected_language,
            processing_ms=round(processing_ms, 1),
            audio_duration_seconds=round(audio_duration_seconds, 2),
            new_committed_time=new_committed_time,
        )
