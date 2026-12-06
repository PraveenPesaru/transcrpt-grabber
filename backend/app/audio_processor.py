"""Audio decoding and resampling."""

from typing import Literal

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
