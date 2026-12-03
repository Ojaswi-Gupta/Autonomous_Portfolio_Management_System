"""Application configuration and security invariants for APMS."""

from functools import lru_cache
from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Typed application settings loaded from environment and optional .env file."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # PostgreSQL 18 connection strings
    database_url: str = Field(
        default="postgresql+psycopg://apms:apms@localhost:5432/apms",
        description="Runtime SQLAlchemy/psycopg connection URL (pooled PgBouncer in Neon).",
    )
    direct_database_url: str = Field(
        default="postgresql+psycopg://apms:apms@localhost:5432/apms",
        description="Direct non-pooled PostgreSQL URL for Alembic DDL migrations.",
    )

    # Mandatory LangGraph checkpointer serialization security flag
    langgraph_strict_msgpack: bool = Field(
        default=True,
        description="Must remain True to enforce strict msgpack deserialization in LangGraph.",
    )

    # LLM routing policy
    llm_mode: Literal["deterministic", "hybrid"] = Field(
        default="deterministic",
        description=(
            "deterministic = zero external API calls; hybrid = Groq primary + Gemini fallback."
        ),
    )
    groq_api_key: str = Field(default="")
    google_api_key: str = Field(default="")
    groq_primary_model: str = Field(default="openai/gpt-oss-120b")
    groq_fallback_model: str = Field(default="openai/gpt-oss-20b")
    gemini_primary_model: str = Field(default="gemini-3.8-flash")
    gemini_fallback_model: str = Field(default="gemini-3.5-flash-lite")

    # Simulation & server defaults
    default_accounts: int = Field(default=50, ge=1)
    trading_days: int = Field(default=504, ge=21)
    max_concurrency: int = Field(default=8, ge=1, le=64)
    port: int = Field(default=8000, ge=1, le=65535)
    log_level: str = Field(default="INFO")

    @field_validator("langgraph_strict_msgpack")
    @classmethod
    def _enforce_strict_msgpack(cls, value: bool) -> bool:
        if not value:
            raise ValueError("LANGGRAPH_STRICT_MSGPACK must be true for checkpointer safety.")
        return value

    @property
    def psycopg_pool_dsn(self) -> str:
        """Return a libpq-compatible DSN for psycopg_pool.AsyncConnectionPool."""
        return self.database_url.replace("postgresql+psycopg://", "postgresql://", 1)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached singleton Settings instance."""
    return Settings()
