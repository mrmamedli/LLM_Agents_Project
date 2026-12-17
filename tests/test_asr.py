from collections.abc import Iterator
from pathlib import Path
from wave import open as wave_open

import av
import numpy as np
import pytest

from workers.extraction.asr import (
    SAMPLE_RATE,
    SpeechSegment,
    UnreadableRecording,
    iter_audio_windows,
)
from workers.extraction.audio_reader import iter_audio_passages


def test_decode_windows_preserve_sample_positions(tmp_path: Path) -> None:
    source = tmp_path / "lecture.wav"
    recording = np.arange(2 * SAMPLE_RATE + 11, dtype=np.int16)
    with wave_open(str(source), "wb") as file:
        file.setparams((1, 2, SAMPLE_RATE, 0, "NONE", "not compressed"))
        file.writeframes(recording.tobytes())

    windows = list(iter_audio_windows(source, window_seconds=1))
    assert [offset for offset, _ in windows] == [0, SAMPLE_RATE, 2 * SAMPLE_RATE]
    assert [samples.size for _, samples in windows] == [SAMPLE_RATE, SAMPLE_RATE, 11]
    np.testing.assert_array_equal(
        np.concatenate([samples for _, samples in windows]), recording / 32768
    )


def test_video_without_audio_reports_specific_error(tmp_path: Path) -> None:
    source = tmp_path / "silent.mp4"
    with av.open(str(source), mode="w") as container:
        stream = container.add_stream("mpeg4", rate=24)
        stream.width = stream.height = 32
        frame = av.VideoFrame.from_ndarray(np.zeros((32, 32, 3), dtype=np.uint8), format="rgb24")
        container.mux(stream.encode(frame))
        container.mux(stream.encode())

    with pytest.raises(UnreadableRecording, match="Аудиодорожка отсутствует"):
        list(iter_audio_windows(source))


def test_audio_passages_accept_another_adapter(tmp_path: Path) -> None:
    source = tmp_path / "lecture.mp4"

    class FakeRecognizer:
        def transcribe(self, path: Path) -> Iterator[SpeechSegment]:
            assert path == source
            yield SpeechSegment("First words.", 301_000, 303_000)
            yield SpeechSegment("More words.", 303_100, 304_000)

    assert list(iter_audio_passages(source, max_chars=900, recognizer=FakeRecognizer())) == [
        {"text": "First words. More words.", "start_ms": 301_000, "end_ms": 304_000}
    ]
