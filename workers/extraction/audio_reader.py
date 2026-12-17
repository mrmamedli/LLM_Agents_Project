"""Transcribe lecture recordings into time-aligned study passages."""

from collections.abc import Iterator
from pathlib import Path

from studyhub_core.models import MaterialPassage

from .asr import SpeechRecognizer, get_speech_recognizer


def iter_audio_passages(
    path: Path, max_chars: int, *, recognizer: SpeechRecognizer | None = None
) -> Iterator[MaterialPassage]:
    reader = recognizer if recognizer is not None else get_speech_recognizer()
    pending: MaterialPassage | None = None
    for segment in reader.transcribe(path):
        text = " ".join(segment.text.split())
        if not text:
            continue
        start = segment.start_ms
        end = segment.end_ms
        if (
            pending is not None
            and end - pending["start_ms"] <= 25_000
            and start - pending["end_ms"] <= 3_000
            and len(pending["text"]) + len(text) + 1 <= max_chars
        ):
            pending["text"] += " " + text
            pending["end_ms"] = end
        else:
            if pending is not None:
                yield pending
            pending = {"text": text, "start_ms": start, "end_ms": end}
    if pending is not None:
        yield pending
