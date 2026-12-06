import numpy as np
import pytest

from app.audio_processor import (
    AudioDecodeError,
    decode_audio_chunk,
)


def test_decode_pcm_s16le_mono() -> None:
    samples_i16 = np.array([0, 16384, -16384, 32767], dtype="<i2")
    decoded = decode_audio_chunk(
        samples_i16.tobytes(),
        audio_format="pcm_s16le",
        sample_rate=16000,
        channels=1,
        target_sample_rate=16000,
    )
    assert decoded.dtype == np.float32
    assert len(decoded) == 4
    assert np.isclose(decoded[1], 0.5, atol=1e-4)
    assert np.isclose(decoded[2], -0.5, atol=1e-4)


def test_decode_stereo_downmix_and_resample() -> None:
    # 48000 Hz stereo for 0.1s -> 4800 frames -> downsampled to 1600 samples at 16kHz
    frames = np.zeros((4800, 2), dtype="<i2")
    frames[:, 0] = 16384
    frames[:, 1] = 0
    decoded = decode_audio_chunk(
        frames.tobytes(),
        audio_format="pcm_s16le",
        sample_rate=48000,
        channels=2,
        target_sample_rate=16000,
    )
    assert len(decoded) == 1600
    assert np.allclose(decoded, 0.25, atol=1e-3)


def test_decode_invalid_inputs() -> None:
    with pytest.raises(AudioDecodeError):
        decode_audio_chunk(b"\x00\x01\x02", audio_format="pcm_s16le", channels=1)

    with pytest.raises(AudioDecodeError):
        decode_audio_chunk(b"\x00\x00", audio_format="opus", channels=1)
