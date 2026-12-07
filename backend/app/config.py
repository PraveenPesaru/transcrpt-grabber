"""Application configuration loaded from environment variables."""

import os
from functools import lru_cache
from typing import Literal, Optional

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


DEFAULT_KEYTERMS = (
    "RAG,MCP,LLM,LangChain,LangGraph,FastAPI,Kubernetes,Terraform,"
    "Azure AI Search,SQL Server,WPF,.NET"
)


def _resolve_env_files() -> tuple[str, ...]:
    """Return env file paths in load order based on ENV_FILE or APP_ENV."""
    explicit = os.getenv("ENV_FILE", "").strip()
    if explicit:
        return (explicit,)
    app_env = os.getenv("APP_ENV", "").strip()
    if app_env:
        return (".env", f".env.{app_env}")
    return (".env",)


class Settings(BaseSettings):
    """Backend configuration settings."""

    model_config = SettingsConfigDict(
        env_file=_resolve_env_files(),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Primary ASR engine selection ("moonshine", "openai", or "faster_whisper" for rollback)
    asr_engine: Literal["moonshine", "openai", "faster_whisper"] = Field(
        default="moonshine",
        description="ASR backend engine: moonshine (default), openai (live), or faster_whisper (rollback)",
    )
    asr_language: str = Field(default="en", description="ASR language code (e.g. 'en')")
    asr_device: str = Field(default="cpu", description="Inference device (Moonshine runs on cpu)")
    asr_model: str = Field(
        default="medium-streaming",
        description="Moonshine model architecture (medium-streaming, small-streaming, base-streaming, tiny-streaming)",
    )
    asr_update_interval: float = Field(
        default=0.4,
        ge=0.1,
        le=5.0,
        description="Moonshine streaming update interval in seconds",
    )
    asr_keyterms: str = Field(
        default=DEFAULT_KEYTERMS,
        description="Comma-separated technical terms to bias Moonshine streaming decoder",
    )
    asr_keyterm_boost: Optional[float] = Field(
        default=None,
        ge=0.0,
        le=20.0,
        description="Optional Moonshine keyterm_boost strength",
    )
    asr_model_cache_dir: Optional[str] = Field(
        default=None,
        description="Optional custom cache directory for Moonshine models",
    )

    # Faster-Whisper rollback settings
    whisper_model: str = Field(default="small", description="Faster-Whisper model size or path")
    whisper_device: str = Field(default="cpu", description="Inference device: cpu, cuda, or auto")
    whisper_compute_type: str = Field(default="int8", description="CTranslate2 compute type")
    whisper_language: Optional[str] = Field(
        default=None,
        description="Optional ISO language code (None for auto-detection)",
    )
    whisper_beam_size: int = Field(default=1, ge=1, le=10)
    whisper_vad_filter: bool = Field(default=True)
    whisper_word_timestamps: bool = Field(default=False)
    whisper_cpu_threads: int = Field(default=0, ge=0, le=64)

    # OpenAI live transcription settings (used when engine="openai")
    openai_api_key: Optional[str] = Field(
        default=None,
        description="OpenAI API key for Realtime live transcription",
    )
    openai_transcription_model: str = Field(
        default="gpt-4o-transcribe",
        description="OpenAI live transcription model (e.g. gpt-4o-transcribe, gpt-4o-mini-transcribe, whisper-1)",
    )
    openai_realtime_url: str = Field(
        default="wss://api.openai.com/v1/realtime?intent=transcription",
        description="OpenAI Realtime transcription WebSocket URL",
    )
    openai_language: Optional[str] = Field(
        default="en",
        description="Optional ISO language code for OpenAI live transcription",
    )

    # Audio & streaming pipeline settings
    target_sample_rate: int = Field(default=16000, ge=8000, le=48000)
    chunk_interval_ms: int = Field(default=250, ge=100, le=10000)
    window_seconds: float = Field(default=12.0, ge=5.0, le=60.0)
    finalize_tail_seconds: float = Field(default=2.5, ge=1.0, le=15.0)
    context_overlap_seconds: float = Field(default=0.8, ge=0.0, le=5.0)
    min_transcribe_seconds: float = Field(default=1.5, ge=0.3, le=10.0)
    max_queue_size: int = Field(default=16, ge=1, le=128)
    max_buffer_seconds: float = Field(default=60.0, ge=15.0, le=300.0)

    # Server settings
    host: str = Field(default="127.0.0.1")
    port: int = Field(default=8000, ge=1, le=65535)
    cors_origins: str = Field(default="http://localhost:5173,http://127.0.0.1:5173")
    log_level: str = Field(default="INFO")

    @field_validator("asr_model", mode="before")
    @classmethod
    def _normalize_asr_model(cls, value: str) -> str:
        return str(value).strip().lower().replace("_", "-")

    @field_validator("asr_keyterm_boost", mode="before")
    @classmethod
    def _empty_boost_to_none(cls, value: Optional[str | float]) -> Optional[float]:
        if value is None or (isinstance(value, str) and not value.strip()):
            return None
        return float(value)

    @field_validator("asr_model_cache_dir", mode="before")
    @classmethod
    def _empty_cache_to_none(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        stripped = value.strip()
        return stripped if stripped else None

    @field_validator("whisper_language", mode="before")
    @classmethod
    def _empty_lang_to_none(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        stripped = value.strip()
        return stripped if stripped else None

    @field_validator("openai_api_key", "openai_language", mode="before")
    @classmethod
    def _empty_openai_str_to_none(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        stripped = value.strip()
        return stripped if stripped else None

    @property
    def openai_configured(self) -> bool:
        """Return True if an OpenAI API key is configured."""
        return bool(self.openai_api_key and self.openai_api_key.strip())

    @property
    def asr_keyterms_list(self) -> list[str]:
        """Parse comma-separated technical key terms."""
        return [term.strip() for term in self.asr_keyterms.split(",") if term.strip()]

    @property
    def active_model_name(self) -> str:
        """Return the active model name for the configured ASR engine."""
        if self.asr_engine == "faster_whisper":
            return self.whisper_model
        if self.asr_engine == "openai":
            return self.openai_transcription_model
        return self.asr_model

    @property
    def active_device(self) -> str:
        """Return the active inference device."""
        if self.asr_engine == "faster_whisper":
            return self.whisper_device
        if self.asr_engine == "openai":
            return "cloud"
        return "cpu"

    @property
    def active_language(self) -> Optional[str]:
        """Return the active language code."""
        if self.asr_engine == "faster_whisper":
            return self.whisper_language
        if self.asr_engine == "openai":
            return self.openai_language
        return self.asr_language

    @property
    def cors_origin_list(self) -> list[str]:
        """Parse comma-separated CORS origins."""
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached application settings."""
    return Settings(_env_file=_resolve_env_files())
