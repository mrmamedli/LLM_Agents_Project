# Cyrillic and Latin lookalikes are intentional OCR fixtures.
# ruff: noqa: RUF001

from unittest.mock import Mock, call

import pytest

from studyhub_core.config import Settings
from workers.extraction import pdf_reader


@pytest.fixture
def page(test_settings: Settings, monkeypatch: pytest.MonkeyPatch) -> Mock:
    test_settings.ocr_language = "rus+eng"
    test_settings.ocr_dpi = 180
    test_settings.tessdata_prefix = "/tessdata"
    monkeypatch.setattr(pdf_reader, "get_settings", lambda: test_settings)
    page = Mock()
    page.get_image_info.return_value = [{"width": 100}]
    return page


def word(x: int, text: str) -> tuple[int, int, int, int, str, int, int, int]:
    return (x, 0, x + 20, 10, text, 0, 0, 0)


def test_english_pass_corrects_by_location_preserving_layout(page: Mock) -> None:
    primary = [word(0, "ВШЭ"), word(30, "ВЕ$,"), word(60, "и"), word(90, "ВЕ$."), word(120, "МГУ")]
    english = [word(120, "MIY"), word(60, "VU"), word(0, "BLUS"), word(31, "BFS")]
    page.get_text.side_effect = ["", "ВШЭ  ВЕ$, и\nВЕ$. МГУ", primary, english]

    assert pdf_reader._page_text(page) == "ВШЭ  BFS, и\nВЕ$. МГУ"
    assert page.get_textpage_ocr.call_args_list == [
        call(language=lang, dpi=180, full=True, tessdata="/tessdata") for lang in ("rus+eng", "eng")
    ]


def test_corrections_require_unambiguous_overlap_and_unchanged_digits(page: Mock) -> None:
    primary = [word(0, "ОКРОМ-739."), word(30, "ОКРОМ-739"), word(60, "ВЕ$"), word(90, "ОЕ$")]
    english = [
        word(0, "ORION-739."),
        word(30, "ORION-738"),
        word(70, "BFS"),
        word(90, "DFS"),
        word(91, "DES"),
    ]
    page.get_text.side_effect = ["", "ОКРОМ-739. ОКРОМ-739 ВЕ$ ОЕ$", primary, english]
    assert pdf_reader._page_text(page) == "ORION-739. ОКРОМ-739 ВЕ$ ОЕ$"


def test_clean_ocr_skips_english_pass(page: Mock) -> None:
    text = "ВШЭ МГУ ГОСТ ООО ТЕСТ и BFS для ORION-739. Цена 100$."
    page.get_text.side_effect = ["", text]
    assert pdf_reader._page_text(page) == text
    page.get_textpage_ocr.assert_called_once()


def test_english_failure_keeps_first_pass_and_native_text(page: Mock) -> None:
    page.get_text.side_effect = ["Заголовок", "ВЕ$", [word(0, "ВЕ$")]]
    page.get_textpage_ocr.side_effect = [Mock(), RuntimeError("English OCR unavailable")]
    assert pdf_reader._page_text(page) == "ВЕ$\nЗаголовок"
    assert page.get_textpage_ocr.call_count == 2


def test_native_text_without_images_skips_ocr(page: Mock) -> None:
    page.get_image_info.return_value = []
    page.get_drawings.return_value = []
    page.get_text.return_value = "ВЕ$"
    assert pdf_reader._page_text(page) == "ВЕ$"
    page.get_textpage_ocr.assert_not_called()


def test_partial_ocr_protects_native_tokens(page: Mock) -> None:
    native = "Документ с доступным текстовым слоем и заголовком ВЕ$"
    primary = [word(i * 30, token) for i, token in enumerate(native.split())]
    x = len(primary) * 30
    primary.append(word(x, "АPI"))
    english = [word(x - 30, "BFS"), word(x, "API")]
    page.get_text.side_effect = [native, f"{native} АPI", primary, english]
    assert pdf_reader._page_text(page) == f"{native} API"
    assert page.get_textpage_ocr.call_args_list == [
        call(language=lang, dpi=180, full=False, tessdata="/tessdata")
        for lang in ("rus+eng", "eng")
    ]


def test_unaligned_text_keeps_first_pass(page: Mock) -> None:
    page.get_text.side_effect = ["", "BFS ВЕ$", [word(0, "ВЕ$")]]
    assert pdf_reader._page_text(page) == "BFS ВЕ$"
    page.get_textpage_ocr.assert_called_once()


def test_english_page_changes_only_cyrillic_errors(page: Mock) -> None:
    primary = "Retrieval puts the right text in front of the model.\nUse ВМ25  оп queries. Page 57"
    english = "Retrieval puts the right text in front of the model.\nUse BM25 on queries. Page 37"
    page.get_text.side_effect = ["", primary, english]
    assert pdf_reader._page_text(page) == primary.replace("ВМ25", "BM25").replace("оп", "on")
    assert page.get_textpage_ocr.call_args_list == [
        call(language=lang, dpi=180, full=True, tessdata="/tessdata") for lang in ("rus+eng", "eng")
    ]


@pytest.mark.parametrize(
    "text",
    [
        "ВШЭ RAG",
        "Российский университет и языковые модели. Retrieval and ranking.",
        "The document is a long discussion about retrieval and ranking. " * 5 + "Поиск данных",
        "A model knows what it was trained on and how to use retrieval.",
    ],
)
def test_no_page_retry_for_short_mixed_or_clean_text(page: Mock, text: str) -> None:
    page.get_text.side_effect = ["", text]
    assert pdf_reader._page_text(page) == text
    page.get_textpage_ocr.assert_called_once()


@pytest.mark.parametrize("retry", ["", "BEIR", "The model uses BM26 to find relevant documents."])
def test_english_retry_cannot_lose_text_or_change_numbers(page: Mock, retry: str) -> None:
    text = "The model uses ВМ25 to find relevant documents."
    page.get_text.side_effect = ["", text, retry]
    assert pdf_reader._page_text(page) == text
    assert page.get_textpage_ocr.call_count == 2


def test_native_russian_label_on_english_page_is_preserved(page: Mock) -> None:
    native = "Автор"
    text = "Автор. This lecture introduces retrieval and the fundamentals of ranking."
    page.get_text.side_effect = [native, text]
    assert pdf_reader._page_text(page) == text
    page.get_textpage_ocr.assert_called_once()


def test_english_page_retry_failure_retains_first_pass(page: Mock) -> None:
    text = "Keep the sparse index for out of domain queries. ВЕК, 18 datasets."
    page.get_text.side_effect = ["", text]
    page.get_textpage_ocr.side_effect = [Mock(), RuntimeError("English OCR unavailable")]
    assert pdf_reader._page_text(page) == text
    assert page.get_textpage_ocr.call_count == 2


def test_english_page_skips_ambiguous_split_and_corrects_aligned_word(page: Mock) -> None:
    primary = (
        "We can search for documents оп the server and display the results for each query ВМ25."
    )
    retry = primary.replace("оп", "right on").replace("ВМ25", "BM25")
    page.get_text.side_effect = ["", primary, retry]
    assert pdf_reader._page_text(page) == primary.replace("ВМ25", "BM25")


@pytest.mark.parametrize("language", ["eng", "rus"])
def test_explicit_single_language_disables_retry(
    page: Mock, language: str, test_settings: Settings
) -> None:
    test_settings.ocr_language = language
    text = "Keep the sparse index for out of domain queries. ВЕК, 18 datasets."
    page.get_text.side_effect = ["", text]
    assert pdf_reader._page_text(page) == text
    page.get_textpage_ocr.assert_called_once_with(
        language=language, dpi=180, full=True, tessdata="/tessdata"
    )
