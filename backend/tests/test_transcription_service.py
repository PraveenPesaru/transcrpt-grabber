from dataclasses import dataclass
from typing import Any, List, Tuple

import numpy as np

from app.audio_processor import AudioWindow
from app.config import Settings
from app.transcription_service import TranscriptionService


@dataclass
class FakeWord:
    start: float
    end: float
    word: str


@dataclass
class FakeSegment:
    start: float
    end: float
    text: str
    words: List[FakeWord] = None  # type: ignore[assignment]


@dataclass
class FakeInfo:
    language: str = "en"


class FakeWhisperModel:
    def __init__(self, segments_by_call: List[List[FakeSegment]]) -> None:
        self.segments_by_call = segments_by_call
        self.calls = 0

    def transcribe(self, audio: np.ndarray, **kwargs: Any) -> Tuple[List[FakeSegment], FakeInfo]:
        idx = min(self.calls, len(self.segments_by_call) - 1)
        self.calls += 1
        return self.segments_by_call[idx], FakeInfo(language="en")


def test_partition_final_and_partial_without_duplicates() -> None:
    settings = Settings(finalize_tail_seconds=3.0)
    fake_model = FakeWhisperModel(
        [
            [
                FakeSegment(0.2, 2.0, "Hello everyone."),
                FakeSegment(5.5, 7.2, "Let us begin"),
            ],
            [
                # Overlapping window starting at 1.0s: first segment is already committed
                FakeSegment(0.0, 1.0, "Hello everyone."),
                FakeSegment(4.5, 6.2, "Let us begin the meeting."),
            ],
        ]
    )
    service = TranscriptionService(settings=settings, model=fake_model)

    # Pass 1: window 0..8s, cutoff = 5.0s -> first segment final, second partial
    win1 = AudioWindow(samples=np.zeros(16000 * 8, dtype=np.float32), start_time=0.0, end_time=8.0)
    res1 = service.transcribe_window(win1, committed_time=0.0, partial_segment_id="p1")
    assert [s.text for s in res1.final_segments] == ["Hello everyone."]
    assert res1.partial_segment is not None
    assert res1.partial_segment.text == "Let us begin"
    assert res1.new_committed_time == 2.0

    # Pass 2: window 1..11s, cutoff = 8.0s -> already-committed segment skipped, second finalized
    win2 = AudioWindow(samples=np.zeros(16000 * 10, dtype=np.float32), start_time=1.0, end_time=11.0)
    res2 = service.transcribe_window(win2, committed_time=res1.new_committed_time, partial_segment_id="p1")
    assert [s.text for s in res2.final_segments] == ["Let us begin the meeting."]
    assert res2.partial_segment is None


def test_final_flush_commits_tail_segments() -> None:
    settings = Settings(finalize_tail_seconds=3.5)
    fake_model = FakeWhisperModel([[FakeSegment(0.5, 2.0, "Closing remarks.")]])
    service = TranscriptionService(settings=settings, model=fake_model)

    win = AudioWindow(samples=np.zeros(16000 * 3, dtype=np.float32), start_time=10.0, end_time=13.0)
    res = service.transcribe_window(
        win,
        committed_time=10.0,
        partial_segment_id="p1",
        is_final_flush=True,
    )
    assert len(res.final_segments) == 1
    assert res.final_segments[0].text == "Closing remarks."
    assert res.final_segments[0].start_time == 10.5
    assert res.final_segments[0].end_time == 12.0
    assert res.partial_segment is None


def test_long_segment_splits_at_word_boundaries() -> None:
    settings = Settings(finalize_tail_seconds=2.5)
    long_seg = FakeSegment(
        start=0.5,
        end=9.0,
        text="We should review the quarterly metrics before launching",
        words=[
            FakeWord(0.5, 1.0, "We"),
            FakeWord(1.1, 1.6, " should"),
            FakeWord(1.7, 2.3, " review"),
            FakeWord(2.4, 2.8, " the"),
            FakeWord(2.9, 3.8, " quarterly"),
            FakeWord(3.9, 4.8, " metrics"),
            FakeWord(6.8, 7.6, " before"),
            FakeWord(7.7, 9.0, " launching"),
        ],
    )
    service = TranscriptionService(settings=settings, model=FakeWhisperModel([[long_seg]]))

    # Window 0..10s -> finalize_cutoff = 7.5s -> words ending <= 7.5s finalize, "before launching" stays partial
    win = AudioWindow(samples=np.zeros(16000 * 10, dtype=np.float32), start_time=0.0, end_time=10.0)
    res = service.transcribe_window(win, committed_time=0.0, partial_segment_id="p1")

    assert len(res.final_segments) == 1
    assert res.final_segments[0].text == "We should review the quarterly metrics"
    assert res.new_committed_time == 4.8
    assert res.partial_segment is not None
    assert res.partial_segment.text == "before launching"
