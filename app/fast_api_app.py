"""Production FastAPI server entrypoint for Cloud Run and local development.

Uses ADK's ``get_fast_api_app`` with persistent session storage, OpenTelemetry
Cloud Trace export (``otel_to_cloud=True`` when deployed), and graceful async
memory draining on shutdown.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from google.adk.cli.fast_api import get_fast_api_app

from app.config import load_settings
from app.memory.async_consolidator import get_async_memory_consolidator
from app.observability.logging import configure_structured_logging, get_logger, log_structured_event
from app.observability.tracing import configure_tracing
from app.security.pii_redactor import get_pii_redactor

settings = load_settings()
configure_structured_logging(
    level=settings.observability.log_level,
    service_name=settings.observability.service_name,
    gcp_project_id=settings.gcp_project_id,
)
configure_tracing(
    service_name=settings.observability.service_name,
    otel_to_cloud=settings.observability.otel_to_cloud,
    gcp_project_id=settings.gcp_project_id,
    console_export=settings.observability.otel_console_export,
    otlp_endpoint=settings.observability.otlp_endpoint,
)
logger = get_logger("fast_api_app")


@asynccontextmanager
async def _lifespan(_: FastAPI) -> AsyncIterator[None]:
    log_structured_event(
        logger,
        "server_starting",
        "Starting TripPilot Concierge FastAPI server.",
        environment=settings.environment,
        otel_to_cloud=settings.observability.otel_to_cloud,
    )
    try:
        yield
    finally:
        await get_async_memory_consolidator().close()
        log_structured_event(
            logger,
            "server_stopped",
            "Gracefully drained async memory workers and stopped TripPilot server.",
        )


AGENTS_DIR = str(Path(__file__).resolve().parent.parent)

app: FastAPI = get_fast_api_app(
    agents_dir=AGENTS_DIR,
    session_service_uri=settings.storage.session_service_uri,
    web=True,
    otel_to_cloud=settings.observability.otel_to_cloud,
    lifespan=_lifespan,
    auto_create_session=True,
)


@app.get("/healthz")
async def healthz() -> dict[str, str]:
    """Liveness and readiness probe for Cloud Run."""
    return {
        "status": "ok",
        "service": settings.observability.service_name,
        "environment": settings.environment,
    }


@app.get("/observability/redaction-stats")
async def redaction_stats() -> dict[str, int]:
    """Expose aggregate PII redaction counters (never raw values) for ops dashboards."""
    stats = get_pii_redactor().stats
    return {
        "total_redactions": stats.total_redactions,
        "emails_redacted": stats.emails_redacted,
        "credit_cards_redacted": stats.credit_cards_redacted,
        "ssns_redacted": stats.ssns_redacted,
        "phones_redacted": stats.phones_redacted,
        "passports_redacted": stats.passports_redacted,
        "secrets_redacted": stats.secrets_redacted,
        "cloud_dlp_invocations": stats.cloud_dlp_invocations,
    }
