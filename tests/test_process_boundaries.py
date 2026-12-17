"""Keep imports compatible with the separate API and worker images."""

import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize(
    ("module", "forbidden"),
    [
        ("studyhub_core.models", ("app", "studyhub_mcp", "workers", "fastapi")),
        ("app.main", ("workers", "faster_whisper", "av", "pymupdf")),
        ("workers.extraction.pipeline", ("app", "studyhub_mcp", "fastapi", "langchain_openai")),
        ("workers.analysis", ("app", "studyhub_mcp", "fastapi", "faster_whisper", "pymupdf")),
        (
            "workers.embedding",
            ("app", "studyhub_mcp", "fastapi", "faster_whisper", "langchain_openai"),
        ),
    ],
)
def test_process_imports(module: str, forbidden: tuple[str, ...]) -> None:
    # pytest already imported both sides in conftest and integration tests.
    check = """
import importlib, sys
importlib.import_module(sys.argv[1])
unexpected = set(sys.argv[2:]).intersection(sys.modules)
if unexpected:
    raise SystemExit(f"{sys.argv[1]} pulled in {sorted(unexpected)}")
"""
    subprocess.run([sys.executable, "-c", check, module, *forbidden], cwd=ROOT, check=True)
