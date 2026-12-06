"""Application settings loaded from environment variables / .env."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")

_PLACEHOLDER_KEYS = {"", "your_groq_api_key_here", "your_gemini_api_key_here", "changeme"}


def _key(name: str) -> str | None:
    value = os.getenv(name, "").strip().strip('"').strip("'")
    return None if value.lower() in _PLACEHOLDER_KEYS else value


def _int(name: str, default: int, low: int, high: int) -> int:
    try:
        value = int(os.getenv(name, str(default)))
    except ValueError:
        value = default
    return max(low, min(high, value))


def _float(name: str, default: float, low: float, high: float) -> float:
    try:
        value = float(os.getenv(name, str(default)))
    except ValueError:
        value = default
    return max(low, min(high, value))


def _path(name: str, default: str) -> Path:
    raw = Path(os.getenv(name, default).strip() or default)
    return (raw if raw.is_absolute() else BASE_DIR / raw).resolve()


@dataclass(frozen=True)
class Settings:
    # repr=False keeps credentials out of logs and tracebacks.
    jwt_secret: str = field(default="", repr=False)
    groq_api_key: str | None = field(default=None, repr=False)
    gemini_api_key: str | None = field(default=None, repr=False)
    groq_model: str = "llama-3.3-70b-versatile"
    gemini_model: str = "gemini-2.5-flash"
    llm_timeout_seconds: float = 60.0
    llm_max_retries: int = 2
    llm_temperature: float = 0.3
    llm_max_tokens: int = 4096
    max_revisions: int = 2
    max_tasks: int = 6
    max_request_chars: int = 6000
    db_path: Path = BASE_DIR / "data" / "agent_state.db"
    output_dir: Path = BASE_DIR / "generated_documents"

    @property
    def groq_configured(self) -> bool:
        return bool(self.groq_api_key)

    @property
    def gemini_configured(self) -> bool:
        return bool(self.gemini_api_key)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings(
        jwt_secret=os.getenv("JWT_SECRET", "").strip(),
        groq_api_key=_key("GROQ_API_KEY"),
        gemini_api_key=_key("GEMINI_API_KEY"),
        groq_model=os.getenv("GROQ_MODEL", "llama-3.3-70b-versatile").strip() or "llama-3.3-70b-versatile",
        gemini_model=os.getenv("GEMINI_MODEL", "gemini-2.5-flash").strip() or "gemini-2.5-flash",
        llm_timeout_seconds=_float("LLM_TIMEOUT_SECONDS", 60, 5, 300),
        llm_max_retries=_int("LLM_MAX_RETRIES", 2, 0, 5),
        llm_temperature=_float("LLM_TEMPERATURE", 0.3, 0, 1.5),
        llm_max_tokens=_int("LLM_MAX_TOKENS", 4096, 512, 16000),
        max_revisions=_int("MAX_REVISIONS", 2, 0, 5),
        max_tasks=_int("MAX_TASKS", 6, 1, 10),
        max_request_chars=_int("MAX_REQUEST_CHARS", 6000, 200, 20000),
        db_path=_path("DB_PATH", "data/agent_state.db"),
        output_dir=_path("OUTPUT_DIR", "generated_documents"),
    )
