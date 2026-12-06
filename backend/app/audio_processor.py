"""Audio decoding, resampling, and rolling-window buffer management."""

from dataclasses import dataclass
from typing import Literal, Tuple

import numpy as np

AudioFormat = Literal["pcm_s16le", "pcm_f32le"]


class AudioDecodeError(ValueError):
    """Raised when an incoming audio chunk cannot be decoded."""


def decode_audio_chunk(
    raw_bytes: bytes,
    audio_format: str = "pcm_s16le",
    sample_rate: int = 16000,
    channels: int = 1,
    target_sample_rate: int = 16000,
) -> np.ndarray:
    """Decode raw PCM bytes into a 1D float32 mono array at target_sample_rate."""
    if not raw_bytes:
        return np.empty(0, dtype=np.float32)

    if channels < 1 or channels > 8:
        raise AudioDecodeError(f"Unsupported channel count: {channels}")
    if sample_rate < 8000 or sample_rate > 96000:
        raise AudioDecodeError(f"Unsupported sample rate: {sample_rate}")

    if audio_format == "pcm_s16le":
        if len(raw_bytes) % (2 * channels) != 0:
            raise AudioDecodeError(
                f"Invalid pcm_s16le byte length {len(raw_bytes)} for {channels} channel(s)"
            )
        samples = np.frombuffer(raw_bytes, dtype="<i2").astype(np.float32) / 32768.0
    elif audio_format == "pcm_f32le":
        if len(raw_bytes) % (4 * channels) != 0:
            raise AudioDecodeError(
                f"Invalid pcm_f32le byte length {len(raw_bytes)} for {channels} channel(s)"
            )
        samples = np.frombuffer(raw_bytes, dtype="<f4").astype(np.float32)
        samples = np.clip(samples, -1.0, 1.0)
    else:
        raise AudioDecodeError(f"Unsupported audio format: {audio_format}")

    if channels > 1:
        samples = samples.reshape(-1, channels).mean(axis=1)

    if sample_rate != target_sample_rate and len(samples) > 0:
        samples = _resample_linear(samples, sample_rate, target_sample_rate)

    return np.ascontiguousarray(samples, dtype=np.float32)


def _resample_linear(samples: np.ndarray, src_rate: int, dst_rate: int) -> np.ndarray:
    """Resample 1D float32 audio using linear interpolation."""
    if src_rate == dst_rate or len(samples) == 0:
        return samples
    duration = len(samples) / float(src_rate)
    target_length = max(1, int(round(duration * dst_rate)))
    src_positions = np.linspace(0, len(samples) - 1, num=len(samples), dtype=np.float64)
    dst_positions = np.linspace(0, len(samples) - 1, num=target_length, dtype=np.float64)
    return np.interp(dst_positions, src_positions, samples).astype(np.float32)


@dataclass
class AudioWindow:
    """Snapshot of the rolling audio buffer for transcription."""

    samples: np.ndarray
    start_time: float
    end_time: float

    @property
    def duration_seconds(self) -> float:
        return max(0.0, self.end_time - self.start_time)


class RollingAudioBuffer:
    """Maintains a bounded rolling window of 16kHz mono float32 audio."""

    def __init__(
        self,
        sample_rate: int = 16000,
        window_seconds: float = 18.0,
        context_overlap_seconds: float = 1.0,
        max_buffer_seconds: float = 60.0,
    ) -> None:
        self.sample_rate = sample_rate
        self.window_seconds = window_seconds
        self.context_overlap_seconds = context_overlap_seconds
        self.max_buffer_seconds = max_buffer_seconds

        self._samples = np.empty(0, dtype=np.float32)
        self.buffer_start_time: float = 0.0
        self.total_samples_received: int = 0
        self.committed_time: float = 0.0
        self.last_transcribed_end_time: float = 0.0

    @property
    def total_audio_seconds(self) -> float:
        """Total duration of audio received in the session."""
        return self.total_samples_received / float(self.sample_rate)

    @property
    def buffer_end_time(self) -> float:
        """Absolute timestamp of the end of the currently buffered audio."""
        return self.buffer_start_time + (len(self._samples) / float(self.sample_rate))

    @property
    def untranscribed_seconds(self) -> float:
        """Duration of new audio received since the last transcription pass."""
        return max(0.0, self.buffer_end_time - self.last_transcribed_end_time)

    def append(self, chunk: np.ndarray) -> float:
        """Append decoded float32 samples and return chunk duration in seconds."""
        if len(chunk) == 0:
            return 0.0

        self._samples = np.concatenate([self._samples, chunk])
        self.total_samples_received += len(chunk)

        max_samples = int(self.max_buffer_seconds * self.sample_rate)
        if len(self._samples) > max_samples:
            overflow = len(self._samples) - max_samples
            self._samples = self._samples[overflow:]
            self.buffer_start_time += overflow / float(self.sample_rate)
            if self.committed_time < self.buffer_start_time:
                self.committed_time = self.buffer_start_time

        return len(chunk) / float(self.sample_rate)

    def trim_committed(self) -> None:
        """Drop audio strictly older than committed_time minus context overlap."""
        keep_from_time = max(0.0, self.committed_time - self.context_overlap_seconds)
        if keep_from_time <= self.buffer_start_time:
            return

        samples_to_drop = int((keep_from_time - self.buffer_start_time) * self.sample_rate)
        if samples_to_drop <= 0:
            return
        if samples_to_drop >= len(self._samples):
            self.buffer_start_time = self.buffer_end_time
            self._samples = np.empty(0, dtype=np.float32)
            return

        self._samples = self._samples[samples_to_drop:]
        self.buffer_start_time += samples_to_drop / float(self.sample_rate)

    def get_window(self) -> AudioWindow:
        """Return the current transcription window bounded by window_seconds."""
        max_window_samples = int(self.window_seconds * self.sample_rate)
        if len(self._samples) > max_window_samples:
            offset = len(self._samples) - max_window_samples
            window_samples = self._samples[offset:].copy()
            start_time = self.buffer_start_time + (offset / float(self.sample_rate))
        else:
            window_samples = self._samples.copy()
            start_time = self.buffer_start_time

        end_time = start_time + (len(window_samples) / float(self.sample_rate))
        return AudioWindow(samples=window_samples, start_time=start_time, end_time=end_time)

    def mark_transcribed(self, end_time: float) -> None:
        """Record the end timestamp of the latest completed transcription pass."""
        self.last_transcribed_end_time = max(self.last_transcribed_end_time, end_time)

    def advance_committed(self, new_committed_time: float) -> None:
        """Advance committed_time and trim old audio while keeping context overlap."""
        if new_committed_time > self.committed_time:
            self.committed_time = new_committed_time
            self.trim_committed()

    def clear(self) -> None:
        """Reset buffer state."""
        self._samples = np.empty(0, dtype=np.float32)
        self.buffer_start_time = self.total_audio_seconds
        self.committed_time = self.buffer_start_time
        self.last_transcribed_end_time = self.buffer_start_time
