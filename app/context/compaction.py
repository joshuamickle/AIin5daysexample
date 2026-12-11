"""ADK history compaction and context caching builders for TripPilot Concierge.

Prevents context window bloat on long multi-turn trip planning conversations by
combining:
1. Sliding-window + token-threshold event compaction (``EventsCompactionConfig``)
   powered by a fast Gemini ``LlmEventSummarizer``.
2. Prompt/context caching (``ContextCacheConfig``) to reuse large system
   instructions and tool schemas across turns.
"""

from __future__ import annotations

from typing import Any

from app.config import AppSettings, load_settings

COMPACTION_PROMPT_TEMPLATE = (
    "You are summarizing an ongoing travel planning conversation for TripPilot Concierge. "
    "Preserve ALL confirmed constraints: origin/destination IATA codes, travel dates, "
    "traveler count, hard budget ceiling, dietary/hotel preferences, selected flight_offer_id "
    "and hotel_id values, any pending human confirmation status, and exact tool names called. "
    "NEVER include raw credit card numbers, passport numbers, emails, or phone numbers.\n\n"
    "{conversation_history}"
)


def build_events_compaction_config(settings: AppSettings | None = None) -> Any:
    """Build ADK ``EventsCompactionConfig`` with sliding-window & token triggers."""
    from google.adk.apps.app import EventsCompactionConfig  # type: ignore[import-not-found]
    from google.adk.apps.llm_event_summarizer import (  # type: ignore[import-not-found]
        LlmEventSummarizer,
    )
    from google.adk.models import Gemini  # type: ignore[import-not-found]

    cfg = settings or load_settings()
    summarizer = LlmEventSummarizer(
        llm=Gemini(model=cfg.models.compaction_model),
        prompt_template=COMPACTION_PROMPT_TEMPLATE,
    )
    return EventsCompactionConfig(
        compaction_interval=cfg.compaction.compaction_interval,
        overlap_size=cfg.compaction.overlap_size,
        token_threshold=cfg.compaction.token_threshold,
        event_retention_size=cfg.compaction.event_retention_size,
        summarizer=summarizer,
    )


def build_context_cache_config(settings: AppSettings | None = None) -> Any:
    """Build ADK ``ContextCacheConfig`` to cache stable instructions and schemas."""
    from google.adk.agents.context_cache_config import (  # type: ignore[import-not-found]
        ContextCacheConfig,
    )

    cfg = settings or load_settings()
    return ContextCacheConfig(
        min_tokens=cfg.compaction.cache_min_tokens,
        ttl_seconds=cfg.compaction.cache_ttl_seconds,
        cache_intervals=cfg.compaction.cache_intervals,
    )
