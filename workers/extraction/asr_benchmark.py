"""Measure word error rate and processing time on a reference transcript."""

import argparse
import json
import re
from pathlib import Path
from time import perf_counter

from jiwer import process_words

from studyhub_core.config import get_settings

from .asr import FasterWhisperRecognizer, recording_duration


def normalize(text: str) -> str:
    """Compare words without punctuation, capitalization or diacritics on the Russian letter ye."""
    return " ".join(re.findall(r"[^\W_]+", text.casefold().replace("ё", "е")))  # noqa: RUF001


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("recording", type=Path)
    parser.add_argument("reference", type=Path, help="Manually verified UTF-8 transcript")
    parser.add_argument("--model")
    parser.add_argument("--threads", type=int)
    parser.add_argument("--language", help="Whisper language code, e.g. ru")
    args = parser.parse_args()
    settings = get_settings()
    model = args.model or settings.asr_model
    threads = settings.asr_cpu_threads if args.threads is None else args.threads
    language = args.language if args.language is not None else settings.asr_language
    if threads <= 0:
        parser.error("--threads must be positive")
    reference = normalize(args.reference.read_text(encoding="utf-8-sig"))
    if not reference:
        parser.error("The reference transcript is empty")
    duration = recording_duration(args.recording)
    recognizer = FasterWhisperRecognizer(model, threads, language or None)

    started = perf_counter()
    segments = list(recognizer.transcribe(args.recording))
    elapsed = perf_counter() - started
    hypothesis = normalize(" ".join(segment.text for segment in segments))
    errors = process_words(reference, hypothesis)
    print(
        json.dumps(
            {
                "model": model,
                "device": "cpu",
                "compute_type": "int8",
                "threads": threads,
                "language": language or "auto",
                "duration_seconds": round(duration, 3),
                "processing_seconds": round(elapsed, 3),
                "segments": len(segments),
                "wer": round(errors.wer, 4),
                "substitutions": errors.substitutions,
                "deletions": errors.deletions,
                "insertions": errors.insertions,
                "rtf": round(elapsed / duration, 4),
            },
            ensure_ascii=False,
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
