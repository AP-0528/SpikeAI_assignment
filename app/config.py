"""Settings read from environment variables or the env file."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()


@dataclass(frozen=True)
class Settings:
    fixtures_dir: Path
    llm_base_url: str
    llm_api_key: str
    llm_model: str


def get_settings() -> Settings:
    return Settings(
        fixtures_dir=Path(os.getenv("FIXTURES_DIR", "./fixtures")).expanduser().resolve(),
        llm_base_url=os.getenv("LLM_BASE_URL", ""),
        llm_api_key=os.getenv("LLM_API_KEY", ""),
        llm_model=os.getenv("LLM_MODEL", "claude-haiku-5-5"),
    )


DEFAULT_MODEL_CHOICES = "claude-sonnet-5-5,claude-haiku-5-5,gemini-3.8-flash"


def model_choices() -> list[str]:
    """Models a user can pick per question, the default model always comes first."""
    default = get_settings().llm_model
    names = [m.strip() for m in os.getenv("LLM_MODEL_CHOICES", DEFAULT_MODEL_CHOICES).split(",")]
    return [default] + [m for m in names if m and m != default]

