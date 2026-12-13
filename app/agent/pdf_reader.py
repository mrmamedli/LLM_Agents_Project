"""Постраничное чтение PDF через PyMuPDF (pymupdf).

Чистая утилита — не зависит от storage/БД. Принимает либо путь к PDF напрямую,
либо бинарь в bytes. Используется инструментом read_pdf, который достаёт путь
через Repository (см. tools.py).
"""

# PyMuPDF only supplies inline annotations for part of its API.
# mypy: disable-error-code="no-untyped-call"

from __future__ import annotations

import os
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import Any

import pymupdf  # PyMuPDF

# Лимит символов на страницу — чтобы не раздувать контекст модели.
MAX_CHARS_PER_PAGE = 8000
# Если запросили слишком много страниц — обрезаем и помечаем truncated.
MAX_PAGES_PER_CALL = 20


def _page_text(page: pymupdf.Page) -> str:
    text = page.get_text("text", sort=True).strip()
    has_images = bool(page.get_image_info())
    sparse_text = sum(character.isalpha() for character in text) < 40
    if not has_images and (not sparse_text or not page.get_drawings()):
        return str(text)
    ocr_page = page.get_textpage_ocr(
        language="rus+eng", dpi=180, full=sparse_text, tessdata=os.getenv("TESSDATA_PREFIX")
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


def _normalize_pages(pages: Iterable[int] | None, total: int) -> list[int]:
    if pages is None:
        return list(range(1, total + 1))
    out: list[int] = []
    for p in pages:
        if not isinstance(p, int):
            try:
                p = int(p)
            except (TypeError, ValueError):
                continue
        if 1 <= p <= total:
            out.append(p)
    return sorted(set(out))


def read_pdf(
    file_id: str,
    pages: Iterable[int] | None = None,
    *,
    pdf_path: Path | None = None,
    pdf_bytes: bytes | None = None,
) -> dict[str, Any]:
    """Читает указанные страницы PDF и возвращает текст постранично.

    Способы получить бинарь (в порядке приоритета):
      1. pdf_path — путь к файлу на диске (Repository.get_pdf_path());
      2. pdf_bytes — бинарь в памяти (если файлы в S3, качаете их в обработчике
         и передаёте сюда).

    Возвращает dict: {file_id, total_pages, requested_pages, returned,
    truncated, pages:[{page, chars, text}]} — либо {file_id, error}.
    """
    if pdf_path is None and pdf_bytes is None:
        return {"file_id": file_id, "error": "Укажите pdf_path или pdf_bytes"}

    try:
        if pdf_path is not None:
            doc = pymupdf.open(pdf_path)
        else:
            doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    except Exception as e:
        return {"file_id": file_id, "error": f"Ошибка открытия PDF: {e}"}

    with doc:
        total = doc.page_count
        requested = _normalize_pages(pages, total)

        truncated = False
        if len(requested) > MAX_PAGES_PER_CALL:
            requested = requested[:MAX_PAGES_PER_CALL]
            truncated = True

        out_pages = []
        for pn in requested:
            page = doc.load_page(pn - 1)
            text = _page_text(page)
            if len(text) > MAX_CHARS_PER_PAGE:
                text = text[:MAX_CHARS_PER_PAGE] + f"\n…[обрезано, всего {len(text)} символов]"
            out_pages.append({"page": pn, "chars": len(text), "text": text})

    return {
        "file_id": file_id,
        "total_pages": total,
        "requested_pages": requested,
        "returned": len(out_pages),
        "truncated": truncated,
        "pages": out_pages,
    }


def page_count(*, pdf_path: Path | None = None, pdf_bytes: bytes | None = None) -> int | None:
    """Быстро возвращает количество страниц в PDF."""
    try:
        if pdf_path is not None:
            doc = pymupdf.open(pdf_path)
        elif pdf_bytes is not None:
            doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
        else:
            return None
        n = doc.page_count
        doc.close()
        return int(n)
    except Exception:
        return None
