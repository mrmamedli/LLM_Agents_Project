"""Test suite package."""

import os
from pathlib import Path

# studyhub_core.db reads settings at import time, before pytest can run fixtures.
os.environ.setdefault("STUDYHUB_ENV_FILE", str(Path(__file__).resolve().parents[1] / ".env.test"))
