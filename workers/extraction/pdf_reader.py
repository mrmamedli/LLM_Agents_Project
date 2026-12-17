"""Extract all PDF pages, using OCR when text is embedded in images."""

# PyMuPDF only supplies inline annotations for part of its API.
# mypy: disable-error-code="no-untyped-call"

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pymupdf  # PyMuPDF

from studyhub_core.config import get_settings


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
