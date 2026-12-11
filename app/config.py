"""Centralized runtime configuration for TripPilot Concierge.

All sensitive credentials are resolved through ``app.security.secrets.SecretManagerClient``
rather than hardcoded in source control.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field


def _env_bool(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    return int(raw)


def _env_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    return float(raw)


@dataclass(frozen=True)
class ModelConfig:
    """Strategic model tiers for fast vs. high-reasoning tasks."""

    fast_model: str = field(
        default_factory=lambda: os.getenv("TRIPPILOT_FAST_MODEL", "gemini-2.5-flash")
    )
    reasoning_model: str = field(
        default_factory=lambda: os.getenv("TRIPPILOT_REASONING_MODEL", "gemini-2.5-pro")
    )
    compaction_model: str = field(
        default_factory=lambda: os.getenv(
            "TRIPPILOT_COMPACTION_MODEL",
            os.getenv("TRIPPILOT_FAST_MODEL", "gemini-2.5-flash"),
        )
    )
    eval_judge_model: str = field(
        default_factory=lambda: os.getenv("TRIPPILOT_JUDGE_MODEL", "gemini-2.5-flash")
    )


@dataclass(frozen=True)
class CompactionSettings:
    """Context compaction and caching parameters for ADK App."""

    compaction_interval: int = field(
        default_factory=lambda: _env_int("TRIPPILOT_COMPACTION_INTERVAL", 6)
    )
    overlap_size: int = field(
        default_factory=lambda: _env_int("TRIPPILOT_COMPACTION_OVERLAP", 2)
    )
    token_threshold: int = field(
        default_factory=lambda: _env_int("TRIPPILOT_COMPACTION_TOKEN_THRESHOLD", 12000)
    )
    event_retention_size: int = field(
        default_factory=lambda: _env_int("TRIPPILOT_COMPACTION_RETENTION_SIZE", 4)
    )
    cache_min_tokens: int = field(
        default_factory=lambda: _env_int("TRIPPILOT_CACHE_MIN_TOKENS", 2048)
    )
    cache_ttl_seconds: int = field(
        default_factory=lambda: _env_int("TRIPPILOT_CACHE_TTL_SECONDS", 1800)
    )
    cache_intervals: int = field(
        default_factory=lambda: _env_int("TRIPPILOT_CACHE_INTERVALS", 5)
    )


@dataclass(frozen=True)
class PolicySettings:
    """Hard spending, booking, and safety policy boundaries."""

    max_single_booking_usd: float = field(
        default_factory=lambda: _env_float("TRIPPILOT_MAX_SINGLE_BOOKING_USD", 15000.0)
    )
    hitl_confirmation_threshold_usd: float = field(
        default_factory=lambda: _env_float("TRIPPILOT_HITL_THRESHOLD_USD", 0.0)
    )
    max_trip_days: int = field(
        default_factory=lambda: _env_int("TRIPPILOT_MAX_TRIP_DAYS", 30)
    )
    enable_model_armor: bool = field(
        default_factory=lambda: _env_bool("ENABLE_MODEL_ARMOR", False)
    )
    model_armor_template_id: str | None = field(
        default_factory=lambda: os.getenv("MODEL_ARMOR_TEMPLATE_ID") or None
    )
    enable_cloud_dlp: bool = field(
        default_factory=lambda: _env_bool("ENABLE_CLOUD_DLP", False)
    )


@dataclass(frozen=True)
class StorageSettings:
    """Persistent session, memory, and destination knowledge storage config."""

    data_dir: str = field(default_factory=lambda: os.getenv("TRIPPILOT_DATA_DIR", "./data"))
    session_service_uri: str = field(
        default_factory=lambda: os.getenv(
            "SESSION_SERVICE_URI",
            "sqlite+aiosqlite:///./data/trippilot_sessions.db",
        )
    )
    memory_db_path: str = field(
        default_factory=lambda: os.getenv(
            "TRIPPILOT_MEMORY_DB_PATH", "./data/trippilot_memory.db"
        )
    )
    vector_db_path: str = field(
        default_factory=lambda: os.getenv(
            "TRIPPILOT_VECTOR_DB_PATH", "./data/trippilot_guides_vector.db"
        )
    )
    booking_db_path: str = field(
        default_factory=lambda: os.getenv(
            "TRIPPILOT_BOOKING_DB_PATH", "./data/trippilot_bookings.db"
        )
    )
    agent_engine_id: str | None = field(
        default_factory=lambda: os.getenv("AGENT_ENGINE_ID") or None
    )
    vertex_search_datastore_id: str | None = field(
        default_factory=lambda: os.getenv("VERTEX_SEARCH_DATASTORE_ID") or None
    )


@dataclass(frozen=True)
class ObservabilitySettings:
    """Structured JSON logging and OpenTelemetry tracing configuration."""

    service_name: str = field(
        default_factory=lambda: os.getenv("OTEL_SERVICE_NAME", "trippilot-concierge")
    )
    log_level: str = field(default_factory=lambda: os.getenv("LOG_LEVEL", "INFO"))
    otel_to_cloud: bool = field(
        default_factory=lambda: _env_bool("OTEL_TO_CLOUD", False)
    )
    otel_console_export: bool = field(
        default_factory=lambda: _env_bool("OTEL_CONSOLE_EXPORT", False)
    )
    otlp_endpoint: str | None = field(
        default_factory=lambda: os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT") or None
    )


@dataclass(frozen=True)
class AppSettings:
    """Top-level immutable application settings."""

    app_name: str = "app"
    environment: str = field(
        default_factory=lambda: os.getenv("ENVIRONMENT", "local")
    )
    gcp_project_id: str | None = field(
        default_factory=lambda: os.getenv("GOOGLE_CLOUD_PROJECT") or None
    )
    gcp_location: str = field(
        default_factory=lambda: os.getenv("GOOGLE_CLOUD_LOCATION", "us-central1")
    )
    use_vertex_ai: bool = field(
        default_factory=lambda: _env_bool("GOOGLE_GENAI_USE_VERTEXAI", False)
    )
    models: ModelConfig = field(default_factory=ModelConfig)
    compaction: CompactionSettings = field(default_factory=CompactionSettings)
    policy: PolicySettings = field(default_factory=PolicySettings)
    storage: StorageSettings = field(default_factory=StorageSettings)
    observability: ObservabilitySettings = field(default_factory=ObservabilitySettings)


def load_settings() -> AppSettings:
    """Build a fresh ``AppSettings`` snapshot from the active environment."""
    return AppSettings()
