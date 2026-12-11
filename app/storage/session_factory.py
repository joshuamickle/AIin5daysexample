"""Session service factory supporting SQLite, Cloud SQL PostgreSQL, and Vertex AI Sessions."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from app.config import AppSettings, load_settings
from app.observability.logging import get_logger, log_structured_event

logger = get_logger("storage.session_factory")


def create_session_service(settings: AppSettings | None = None) -> Any:
    """Instantiate the configured ADK persistent session service.

    Resolution order:
    1. ``VertexAiSessionService`` when ``AGENT_ENGINE_ID`` and ``GOOGLE_CLOUD_PROJECT`` are set.
    2. ``DatabaseSessionService`` when ``SESSION_SERVICE_URI`` points to SQLite or Cloud SQL PostgreSQL.
    3. ``InMemorySessionService`` when ``SESSION_SERVICE_URI=memory://`` (e.g. fast unit tests).
    """
    cfg = settings or load_settings()

    if cfg.storage.agent_engine_id and cfg.gcp_project_id:
        from google.adk.sessions import VertexAiSessionService  # type: ignore[import-not-found]

        log_structured_event(
            logger,
            "session_service_initialized",
            "Initialized VertexAiSessionService.",
            backend="vertex_ai_sessions",
            project=cfg.gcp_project_id,
            location=cfg.gcp_location,
        )
        return VertexAiSessionService(
            project=cfg.gcp_project_id,
            location=cfg.gcp_location,
            agent_engine_id=cfg.storage.agent_engine_id,
        )

    uri = cfg.storage.session_service_uri.strip()
    if uri.startswith("memory://"):
        from google.adk.sessions import InMemorySessionService  # type: ignore[import-not-found]

        log_structured_event(
            logger,
            "session_service_initialized",
            "Initialized InMemorySessionService.",
            backend="in_memory",
        )
        return InMemorySessionService()

    if uri.startswith("sqlite"):
        # Ensure the local SQLite parent directory exists before SQLAlchemy connects.
        db_fragment = uri.split("///", maxsplit=1)[-1]
        if db_fragment and db_fragment != ":memory:":
            Path(db_fragment).parent.mkdir(parents=True, exist_ok=True)

    from google.adk.sessions import DatabaseSessionService  # type: ignore[import-not-found]

    backend_type = "cloud_sql_postgres" if "postgres" in uri else "sqlite_database"
    log_structured_event(
        logger,
        "session_service_initialized",
        "Initialized DatabaseSessionService for persistent session state.",
        backend=backend_type,
    )
    return DatabaseSessionService(db_url=uri)
