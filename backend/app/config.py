"""Application configuration loaded from environment variables."""

import os
from functools import lru_cache
from typing import Literal, Optional

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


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

    # ASR engine selection
    asr_engine: Literal["openai", "deepgram"] = Field(
        default="openai",
        description="Default ASR backend engine (openai | deepgram); the client can override per session",
    )

    # Deepgram live transcription settings
    deepgram_api_key: Optional[str] = Field(
        default=None,
        description="Deepgram API key for streaming transcription",
    )
    deepgram_model: str = Field(default="nova-3")
    deepgram_url: str = Field(default="wss://api.deepgram.com/v1/listen")
    deepgram_language: Optional[str] = Field(default="en")
    deepgram_endpointing_ms: int = Field(default=300, ge=10, le=5000)
    deepgram_keyterms: str = Field(
        default="",
        description="Comma-separated domain terms to boost (Nova-3 keyterm prompting)",
    )

    # OpenAI live transcription settings
    openai_api_key: Optional[str] = Field(
        default=None,
        description="OpenAI API key for Realtime live transcription",
    )
    openai_transcription_model: str = Field(
        default="gpt-4o-transcribe",
        description="OpenAI live transcription model (e.g. gpt-4o-transcribe, gpt-4o-mini-transcribe)",
    )
    openai_realtime_url: str = Field(
        default="wss://api.openai.com/v1/realtime?intent=transcription",
        description="OpenAI Realtime transcription WebSocket URL",
    )
    openai_language: Optional[str] = Field(
        default="en",
        description="Optional ISO language code for OpenAI live transcription",
    )

    # Commit strategy. "client" = backend commits audio itself every few seconds (lowest
    # latency for continuous meeting speech). "server_vad" = let OpenAI VAD decide turns.
    openai_commit_mode: Literal["client", "server_vad"] = Field(default="client")
    openai_commit_min_ms: int = Field(default=1200, ge=300, le=10000)
    openai_commit_max_ms: int = Field(default=3500, ge=500, le=15000)
    openai_commit_silence_rms: float = Field(default=0.01, ge=0.0, le=0.5)

    # Turn detection tuning (only used when OPENAI_COMMIT_MODE=server_vad)
    openai_vad_type: Literal["server_vad", "semantic_vad"] = Field(default="server_vad")
    openai_vad_threshold: float = Field(default=0.4, ge=0.0, le=1.0)
    openai_vad_silence_ms: int = Field(default=250, ge=100, le=2000)
    openai_vad_prefix_padding_ms: int = Field(default=300, ge=0, le=2000)
    openai_semantic_vad_eagerness: Literal["low", "medium", "high", "auto"] = Field(default="high")

    # Audio & streaming pipeline settings
    target_sample_rate: int = Field(default=16000, ge=8000, le=48000)
    chunk_interval_ms: int = Field(default=250, ge=100, le=10000)
    max_queue_size: int = Field(default=16, ge=1, le=128)
    max_buffer_seconds: float = Field(default=60.0, ge=15.0, le=300.0)

    # Server settings
    host: str = Field(default="127.0.0.1")
    port: int = Field(default=8000, ge=1, le=65535)
    cors_origins: str = Field(default="http://localhost:5173,http://127.0.0.1:5173,transcript-grab-production.up.railway.app")
    log_level: str = Field(default="INFO")

    @field_validator(
        "openai_api_key", "openai_language", "deepgram_api_key", "deepgram_language", mode="before"
    )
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
    def deepgram_configured(self) -> bool:
        """Return True if a Deepgram API key is configured."""
        return bool(self.deepgram_api_key and self.deepgram_api_key.strip())

    @property
    def deepgram_keyterm_list(self) -> list[str]:
        """Parse comma-separated Deepgram keyterms."""
        return [t.strip() for t in self.deepgram_keyterms.split(",") if t.strip()]

    def engine_configured(self, engine: str) -> bool:
        """Return True if the given engine has credentials configured."""
        if engine == "deepgram":
            return self.deepgram_configured
        return self.openai_configured

    def model_name_for(self, engine: str) -> str:
        """Return the model name used by the given engine."""
        return self.deepgram_model if engine == "deepgram" else self.openai_transcription_model

    @property
    def active_model_name(self) -> str:
        """Return the active model name for the default ASR engine."""
        return self.model_name_for(self.asr_engine)

    @property
    def active_device(self) -> str:
        """Return the active inference device."""
        return "cloud"

    @property
    def active_language(self) -> Optional[str]:
        """Return the active language code for the default engine."""
        return self.deepgram_language if self.asr_engine == "deepgram" else self.openai_language

    @property
    def cors_origin_list(self) -> list[str]:
        """Parse comma-separated CORS origins."""
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached application settings."""
    return Settings(_env_file=_resolve_env_files())
