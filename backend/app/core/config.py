"""Application configuration — single source of all env configuration (TASK-005, CON-005)."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

# Anchor .env to the repo root so the server finds it regardless of CWD
# (README launches uvicorn from backend/, where a relative ".env" would not resolve).
_REPO_ROOT = Path(__file__).resolve().parents[3]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(_REPO_ROOT / ".env"), env_file_encoding="utf-8", extra="ignore"
    )

    # LLM (SEC-003: key exists only in server env)
    llm_api_key: str = ""
    llm_base_url: str = "https://api.openai.com/v1"
    llm_model: str = "gpt-4o-mini"
    llm_timeout: int = 180
    llm_reasoning_effort: str = ""  # empty = omit; e.g. low | medium | high

    # Sandbox (SEC-001)
    sandbox_image: str = "curation-sandbox:latest"
    sandbox_timeout_seconds: int = 60
    sandbox_memory_limit: str = "1536m"
    sandbox_cpus: float = 1.0

    # Retention (REQ-013, REQ-025)
    data_ttl_hours: int = 24

    # Uploads (SEC-004)
    max_upload_mb: int = 50

    # Storage
    log_dir: str = "./logs"
    data_dir: str = "./data"

    # Redaction (REQ-021)
    data_redaction: str = "pseudonymize"  # off | pseudonymize | suppress

    # Server (SEC-005)
    cors_origin: str = "http://localhost:5173,http://localhost:8000"
    api_port: int = 8000

    @property
    def cors_origins(self) -> list[str]:
        return [o.strip() for o in self.cors_origin.split(",") if o.strip()]

    @property
    def max_upload_bytes(self) -> int:
        return self.max_upload_mb * 1024 * 1024


@lru_cache
def get_settings() -> Settings:
    return Settings()
