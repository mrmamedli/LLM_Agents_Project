"""Extract all PDF pages, using OCR when text is embedded in images."""

# PyMuPDF only supplies inline annotations for part of its API.
# mypy: disable-error-code="no-untyped-call"

from __future__ import annotations

import logging
import re
from collections.abc import Iterator
from difflib import SequenceMatcher
from pathlib import Path

import pymupdf  # PyMuPDF

from studyhub_core.config import Settings, get_settings

logger = logging.getLogger(__name__)

# PyMuPDF returns a bounding box, word, block, line and word index.
type Word = tuple[float, float, float, float, str, int, int, int]
_TOKEN = re.compile(r'[«"(\[]*([A-Z\u0410-\u042fЁ$|\ufffd]{2,12})(-[0-9]+)?[.,:;!?»")\]]*')
_CYRILLIC = re.compile(r"[\u0400-\u04ff]")
_RUSSIAN_PHRASE = re.compile(r"\b[\u0400-\u04ff]{3,}\s+[\u0400-\u04ff]{3,}\b")


def _needs_english_retry(text: str, native: str) -> bool:
    """Distinguish isolated Cyrillic OCR errors from bilingual prose."""
    if not _CYRILLIC.search(text) or _CYRILLIC.search(native) or _RUSSIAN_PHRASE.search(text):
        return False
    letters = sum(c.isalpha() for c in text)
    latin = sum(c.isascii() and c.isalpha() for c in text)
    return letters >= 32 and latin >= 0.9 * letters


def _merge_english(text: str, retry: str) -> str:
    """Align runs between unchanged words, preserving the original page layout."""
    parts = re.split(r"(\s+)", text)
    positions = [i for i, part in enumerate(parts) if any(c.isalpha() for c in part)]
    before = [parts[i] for i in positions]
    after = [part for part in retry.split() if any(c.isalpha() for c in part)]
    alignment = SequenceMatcher(None, before, after)
    # Reject truncated or unrelated output, even when some words line up by chance.
    if alignment.ratio() < 0.8:
        return text
    for op, i, j, k, end in alignment.get_opcodes():
        if op != "replace" or j - i != end - k:
            continue
        for index, replacement in zip(positions[i:j], after[k:end], strict=True):
            original = parts[index]
            if (
                _CYRILLIC.search(original)
                and not _CYRILLIC.search(replacement)
                and re.findall(r"\d+", original) == re.findall(r"\d+", replacement)
            ):
                parts[index] = replacement
    return "".join(parts)


def _suspect(token: str) -> bool:
    match = _TOKEN.fullmatch(token)
    if not match:
        return False
    letters, number = match.groups()
    if not letters.isalpha():
        return any(char.isalpha() for char in letters)
    # Keep ordinary Russian abbreviations, even if English OCR sees Latin lookalikes.
    return not letters.isascii() and (number is not None or any(c.isascii() for c in letters))


def _overlap(first: Word, second: Word) -> float:
    # Most words are on other lines. Avoid constructing rectangles for those pairs.
    if first[3] <= second[1] or second[3] <= first[1]:
        return 0.0
    a, b = pymupdf.Rect(first[:4]), pymupdf.Rect(second[:4])
    intersection = abs(a & b)
    union = abs(a) + abs(b) - intersection
    return intersection / union if union else 0.0


def _correct_english(
    page: pymupdf.Page,
    primary: pymupdf.TextPage,
    recognized: str,
    native: str,
    settings: Settings,
    *,
    full: bool,
) -> str:
    def english_pass() -> pymupdf.TextPage:
        result: pymupdf.TextPage = page.get_textpage_ocr(
            language="eng", dpi=settings.ocr_dpi, full=full, tessdata=settings.tessdata_prefix
        )
        return result

    try:
        if _needs_english_retry(recognized, native):
            retry = page.get_text("text", textpage=english_pass(), sort=True)
            return _merge_english(recognized, retry)

        # For mixed pages, only attempt individual abbreviation and code corrections.
        parts = re.split(r"(\s+)", recognized)
        protected = set(native.split())
        candidates = [
            i for i in range(0, len(parts), 2) if parts[i] not in protected and _suspect(parts[i])
        ]
        if not candidates:
            return recognized
        words: list[Word] = page.get_text("words", textpage=primary, sort=True)
        # Touching boxes can be joined in plain text. Never guess offsets in that case.
        if [word[4] for word in words] != parts[::2]:
            return recognized
        alternatives: list[Word] = page.get_text("words", textpage=english_pass(), sort=True)
    except (RuntimeError, ValueError, OSError, pymupdf.mupdf.FzErrorBase):
        logger.warning("English OCR failed, keeping the primary text", exc_info=True)
        return recognized

    for i in candidates:
        word = words[i // 2]
        matches = [other[4] for other in alternatives if _overlap(word, other) >= 0.7]
        if len(matches) != 1:
            continue
        before = _TOKEN.fullmatch(parts[i])
        after = _TOKEN.fullmatch(matches[0])
        if not before or not after or before[2] != after[2]:
            continue
        if re.fullmatch("[A-Z]+", after[1]) and len(before[1]) == len(after[1]):
            parts[i] = parts[i].replace(before[1], after[1], 1)
    return "".join(parts)


def _page_text(page: pymupdf.Page) -> str:
    text = page.get_text("text", sort=True).strip()
    has_images = bool(page.get_image_info())
    sparse_text = sum(character.isalpha() for character in text) < 40
    if not has_images and (not sparse_text or not page.get_drawings()):
        return str(text)
    settings = get_settings()
    ocr_page = page.get_textpage_ocr(
        language=settings.ocr_language,
        dpi=settings.ocr_dpi,
        full=sparse_text,
        tessdata=settings.tessdata_prefix,
    )
    recognized = str(page.get_text("text", textpage=ocr_page, sort=True)).strip()
    if not recognized:
        return str(text)
    if {"rus", "eng"}.issubset(settings.ocr_language.split("+")):
        recognized = _correct_english(page, ocr_page, recognized, text, settings, full=sparse_text)
    if sparse_text:
        missing = [line for line in text.splitlines() if line.strip() not in recognized]
        return "\n".join([recognized, *missing])
    return recognized


def iter_page_text(pdf_path: Path) -> Iterator[tuple[int, str]]:
    """Read every page for retrieval, with the original one-based PDF numbering."""
    with pymupdf.open(pdf_path, filetype="pdf") as document:
        if document.needs_pass:
            raise ValueError("Password-protected PDF")
        for number, page in enumerate(document, start=1):
            yield number, _page_text(page)
