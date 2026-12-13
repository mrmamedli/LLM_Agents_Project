"""Model settings shared by material analysis and subject questions."""

import os
from dataclasses import dataclass
from functools import lru_cache

from dotenv import load_dotenv


@dataclass(frozen=True)
class LLMSettings:
    api_key: str
    base_url: str
    model_name: str


@lru_cache(maxsize=1)
def get_llm_settings() -> LLMSettings:
    load_dotenv()
    api_key = os.getenv("OPENAI_API_KEY")
    if not api_key:
        raise RuntimeError("Set OPENAI_API_KEY in the environment or in .env.")
    return LLMSettings(
        api_key=api_key,
        base_url=os.getenv("OPENAI_BASE_URL", "http://localhost:11434/v1"),
        model_name=os.getenv("MODEL_NAME", "qwen2.5:latest"),
    )
