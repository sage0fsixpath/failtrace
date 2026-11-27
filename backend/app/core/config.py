"""Application settings loaded from environment variables (prefix ``FAILTRACE_``)."""

from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_INSECURE_DEFAULT_SECRET = "dev-insecure-secret-change-me"  # noqa: S105 - placeholder, rejected in prod


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="FAILTRACE_", env_file=".env", extra="ignore")

    env: Literal["development", "test", "production"] = "development"
    database_url: str = "sqlite:///./failtrace.db"

    jwt_secret: str = _INSECURE_DEFAULT_SECRET
    jwt_algorithm: str = "HS256"
    jwt_ttl_minutes: int = Field(default=60, ge=5, le=24 * 60)

    cors_origins: list[str] = ["http://localhost:3000"]

    max_upload_bytes: int = Field(default=10 * 1024 * 1024, ge=1024)
    max_files_per_incident: int = Field(default=20, ge=1)
    store_raw_uploads: bool = False

    inference_backend: Literal["rule_based", "hf_local", "llama_cpp", "remote"] = "rule_based"
    # FailTrace-SLM inference server (inference_server/server.py); loopback only.
    slm_url: str = "http://127.0.0.1:8765"
    slm_token: str | None = None
    slm_timeout_s: float = Field(default=120.0, gt=0, le=600)

    @field_validator("slm_url")
    @classmethod
    def _loopback_only(cls, value: str) -> str:
        from urllib.parse import urlparse

        u = urlparse(value)
        if u.scheme != "http" or u.hostname not in ("127.0.0.1", "localhost", "::1"):
            raise ValueError("slm_url must be an http:// loopback address (the model server runs locally)")
        return value

    @field_validator("cors_origins", mode="before")
    @classmethod
    def _split_origins(cls, value: object) -> object:
        if isinstance(value, str) and not value.startswith("["):
            return [o.strip() for o in value.split(",") if o.strip()]
        return value

    def assert_safe_for_production(self) -> None:
        if self.env != "production":
            return
        if self.jwt_secret == _INSECURE_DEFAULT_SECRET or len(self.jwt_secret) < 32:
            raise RuntimeError("FAILTRACE_JWT_SECRET must be set to a strong value in production")
        if "*" in self.cors_origins:
            raise RuntimeError("Wildcard CORS origins are not allowed in production")


@lru_cache
def get_settings() -> Settings:
    settings = Settings()
    settings.assert_safe_for_production()
    return settings
