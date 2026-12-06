import numpy as np
import pytest

from app.audio_processor import (
    AudioDecodeError,
    RollingAudioBuffer,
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


def test_rolling_buffer_window_and_trim_with_overlap() -> None:
    buf = RollingAudioBuffer(
        sample_rate=16000,
        window_seconds=10.0,
        context_overlap_seconds=1.0,
        max_buffer_seconds=20.0,
    )
    # Append 8 seconds of audio
    buf.append(np.ones(16000 * 8, dtype=np.float32))
    assert buf.total_audio_seconds == pytest.approx(8.0)

    win = buf.get_window()
    assert win.start_time == pytest.approx(0.0)
    assert win.end_time == pytest.approx(8.0)

    # Commit up to 5.0s -> should keep 1.0s overlap (from 4.0s onward)
    buf.advance_committed(5.0)
    assert buf.buffer_start_time == pytest.approx(4.0)
    assert buf.buffer_end_time == pytest.approx(8.0)
