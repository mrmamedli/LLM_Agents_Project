"""Speech recognition contract and the local Faster Whisper implementation."""

from collections.abc import Iterator
from functools import cached_property, lru_cache
from pathlib import Path
from typing import NamedTuple, Protocol, cast

import av
import numpy as np
from faster_whisper import WhisperModel  # type: ignore[import-untyped]
from numpy.typing import NDArray

from studyhub_core.config import get_settings

SAMPLE_RATE = 16_000
MEDIA_FORMATS = {
    ".mp3": "mp3",
    ".wav": "wav",
    ".m4a": "mov",
    ".mp4": "mov",
    ".webm": "matroska",
}


class SpeechSegment(NamedTuple):
    text: str
    start_ms: int
    end_ms: int


class SpeechRecognizer(Protocol):
    def transcribe(self, path: Path) -> Iterator[SpeechSegment]:
        """Yield recognized segments in source time, ordered by start time."""
        ...


class UnreadableRecording(ValueError):
    """The uploaded recording has no supported, decodable audio."""


def _media_format(path: Path) -> str:
    format_name = MEDIA_FORMATS.get(path.suffix.lower())
    if format_name is None:
        raise UnreadableRecording("Неподдерживаемый формат записи.")
    return format_name


def recording_duration(path: Path) -> float:
    with (
        path.open("rb") as source,
        av.open(source, mode="r", format=_media_format(path)) as container,
    ):
        if container.duration is None or container.duration <= 0:
            raise UnreadableRecording("Длительность записи неизвестна.")
        return container.duration / av.time_base


def _quiet_cut(samples: NDArray[np.int16]) -> int:
    """Prefer a quiet quarter-second near the end of a full decode window."""
    interval = SAMPLE_RATE // 4
    earliest = max(interval, len(samples) - 8 * SAMPLE_RATE)
    for end in range(len(samples), earliest, -interval):
        section = samples[end - interval : end]
        if np.max(np.abs(section.astype(np.int32))) <= 100:
            return end
    return len(samples)


def iter_audio_windows(
    path: Path, *, window_seconds: int | None = None
) -> Iterator[tuple[int, NDArray[np.float32]]]:
    """Decode bounded mono PCM windows with timestamps relative to playback."""
    if window_seconds is None:
        window_seconds = get_settings().asr_window_seconds
    if window_seconds < 1:
        raise ValueError("window_seconds must be positive")
    samples = np.empty(window_seconds * SAMPLE_RATE, dtype=np.int16)
    filled = 0

    try:
        with (
            path.open("rb") as source,
            av.open(source, mode="r", format=_media_format(path)) as container,
        ):
            if not container.streams.audio:
                raise UnreadableRecording("Аудиодорожка отсутствует.")
            if path.suffix.lower() in {".mp4", ".webm"} and not container.streams.video:
                raise UnreadableRecording("Видеодорожка отсутствует.")
            stream = container.streams.audio[0]
            origin = (container.start_time or 0) / av.time_base
            resampler = av.AudioResampler(format="s16", layout="mono", rate=SAMPLE_RATE)
            offset = 0
            decoded_until: int | None = None

            def write(chunk: av.AudioFrame) -> Iterator[tuple[int, NDArray[np.float32]]]:
                nonlocal filled, offset
                # The resampler above always emits signed 16-bit mono.
                data = cast(NDArray[np.int16], chunk.to_ndarray().ravel())
                while data.size:
                    count = min(data.size, samples.size - filled)
                    samples[filled : filled + count] = data[:count]
                    filled += count
                    data = data[count:]
                    if filled == samples.size:
                        cut = _quiet_cut(samples)
                        yield offset, samples[:cut].astype(np.float32) * np.float32(1 / 32768)
                        remaining = filled - cut
                        samples[:remaining] = samples[cut:filled]
                        filled = remaining
                        offset += cut

            for frame in container.decode(stream):
                if frame.time is not None:
                    position = max(0, round((frame.time - origin) * SAMPLE_RATE))
                    if decoded_until is None:
                        offset = position
                    elif position - decoded_until > SAMPLE_RATE // 20:
                        # Keep a discontinuity in the source timeline without buffering silence.
                        for tail in resampler.resample(None):
                            yield from write(tail)
                        if filled:
                            yield (
                                offset,
                                samples[:filled].astype(np.float32) * np.float32(1 / 32768),
                            )
                        offset, filled = position, 0
                        resampler = av.AudioResampler(format="s16", layout="mono", rate=SAMPLE_RATE)
                else:
                    position = decoded_until or 0
                decoded_until = position + round(frame.samples * SAMPLE_RATE / frame.sample_rate)
                frame.pts = None
                for chunk in resampler.resample(frame):
                    yield from write(chunk)
            for tail in resampler.resample(None):
                yield from write(tail)
            if filled:
                yield offset, samples[:filled].astype(np.float32) * np.float32(1 / 32768)
    except av.FFmpegError as error:
        raise UnreadableRecording("Ошибка декодирования аудиодорожки записи.") from error


class FasterWhisperRecognizer:
    def __init__(self, model_name: str, cpu_threads: int, language: str | None = None):
        self.model_name = model_name
        self.cpu_threads = cpu_threads
        self.language = language

    @cached_property
    def _model(self) -> WhisperModel:
        return WhisperModel(
            self.model_name, device="cpu", compute_type="int8", cpu_threads=self.cpu_threads
        )

    def transcribe(self, path: Path) -> Iterator[SpeechSegment]:
        language = self.language
        for offset, samples in iter_audio_windows(path):
            if not np.any(samples):
                continue
            segments, info = self._model.transcribe(samples, language=language, vad_filter=True)
            window_end = samples.size / SAMPLE_RATE
            for segment in segments:
                text = " ".join(segment.text.split())
                start = round((offset / SAMPLE_RATE + max(0, segment.start)) * 1000)
                end = round((offset / SAMPLE_RATE + min(window_end, segment.end)) * 1000)
                if text and end > start:
                    language = info.language
                    yield SpeechSegment(text, start, end)


@lru_cache(maxsize=1)
def get_speech_recognizer() -> SpeechRecognizer:
    """Select the adapter used by material processing."""
    settings = get_settings()
    return FasterWhisperRecognizer(
        model_name=settings.asr_model,
        cpu_threads=settings.asr_cpu_threads,
        language=settings.asr_language or None,
    )
