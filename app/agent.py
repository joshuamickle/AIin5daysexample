"""ADK entrypoint exporting ``root_agent`` and ``app`` for CLI, evals, and Cloud Run.

Configures:
- Structured JSON logging and OpenTelemetry distributed tracing
- Runtime secret resolution via GCP Secret Manager (zero hardcoded API keys)
- Multi-agent coordinator + Parallel/Sequential/Loop orchestration
- ADK ``EventsCompactionConfig`` + ``ContextCacheConfig``
- ``ResumabilityConfig(is_resumable=True)`` for Human-in-the-Loop pause/resume
- App-level plugins: GlobalInstruction, Policy/Guardrails, Strategic Model Router,
  Intent-vs-Outcome Observability (+ async memory consolidation), and Reflect & Retry.
"""

from __future__ import annotations

import os

from google.adk.apps import App, ResumabilityConfig
from google.adk.plugins.global_instruction_plugin import GlobalInstructionPlugin
from google.adk.plugins.reflect_retry_tool_plugin import ReflectAndRetryToolPlugin

from app.agents.coordinator import build_trip_coordinator
from app.config import AppSettings, load_settings
from app.context.compaction import (
    build_context_cache_config,
    build_events_compaction_config,
)
from app.observability.logging import configure_structured_logging, get_logger, log_structured_event
from app.observability.tracing import configure_tracing
from app.plugins.guardrails import PolicyAndSafetyGuardrailPlugin
from app.plugins.observability import IntentOutcomeObservabilityPlugin
from app.prompts import GLOBAL_CONSTITUTION
from app.routing.model_router import ModelRouter, ModelRoutingPlugin
from app.security.secrets import get_secret_manager


def _bootstrap_runtime_credentials(settings: AppSettings) -> None:
    """Resolve optional Gemini API key via Secret Manager when not using Vertex AI ADC."""
    if settings.use_vertex_ai:
        return
    if os.getenv("GOOGLE_API_KEY"):
        return
    secret_client = get_secret_manager()
    api_key = secret_client.get_secret(
        secret_id="trippilot-google-api-key",
        env_var="GOOGLE_API_KEY",
        required=False,
    )
    if api_key:
        os.environ["GOOGLE_API_KEY"] = api_key


def create_app(settings: AppSettings | None = None) -> App:
    """Construct the fully wired TripPilot Concierge ADK ``App``."""
    cfg = settings or load_settings()
    configure_structured_logging(
        level=cfg.observability.log_level,
        service_name=cfg.observability.service_name,
        gcp_project_id=cfg.gcp_project_id,
    )
    configure_tracing(
        service_name=cfg.observability.service_name,
        otel_to_cloud=cfg.observability.otel_to_cloud,
        gcp_project_id=cfg.gcp_project_id,
        console_export=cfg.observability.otel_console_export,
        otlp_endpoint=cfg.observability.otlp_endpoint,
    )
    _bootstrap_runtime_credentials(cfg)

    router = ModelRouter(settings=cfg)
    coordinator = build_trip_coordinator(router=router)

    adk_app = App(
        name=cfg.app_name,  # Matches directory name "app" for ADK eval & CLI discovery.
        root_agent=coordinator,
        events_compaction_config=build_events_compaction_config(cfg),
        context_cache_config=build_context_cache_config(cfg),
        resumability_config=ResumabilityConfig(is_resumable=True),
        plugins=[
            GlobalInstructionPlugin(global_instruction=GLOBAL_CONSTITUTION),
            PolicyAndSafetyGuardrailPlugin(),
            ModelRoutingPlugin(router=router),
            IntentOutcomeObservabilityPlugin(),
            ReflectAndRetryToolPlugin(max_retries=2),
        ],
    )

    logger = get_logger("agent")
    log_structured_event(
        logger,
        "trippilot_app_initialized",
        "TripPilot Concierge ADK App initialized successfully.",
        environment=cfg.environment,
        fast_model=cfg.models.fast_model,
        reasoning_model=cfg.models.reasoning_model,
        otel_to_cloud=cfg.observability.otel_to_cloud,
    )
    return adk_app


app: App = create_app()
root_agent = app.root_agent
