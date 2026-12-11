"""Traveler profile tool that stores scrubbed preferences and schedules async memory consolidation."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from google.adk.tools import ToolContext

from pydantic import ValidationError

from app.memory.async_consolidator import get_async_memory_consolidator
from app.observability.logging import get_logger, log_structured_event
from app.schemas import TravelerPreferenceProfile, build_validation_error_response
from app.security.pii_redactor import redact_pii

logger = get_logger("tools.memory")


async def save_traveler_preference_profile(
    home_airport_iata: str,
    dietary_preferences: list[str],
    hotel_style: str,
    cabin_preference: str,
    pace: str,
    notes: str,
    tool_context: ToolContext | None = None,
) -> dict[str, Any]:
    """Persist a traveler's non-sensitive planning preferences for future trips.

    Automatically scrubs any accidental PII before saving to cross-session state
    and enqueues a background async consolidation task so the current turn never
    blocks on long-term memory indexing.

    Args:
        home_airport_iata: Preferred 3-letter uppercase departure IATA code (e.g., ``"SFO"``), or empty string if unknown.
        dietary_preferences: List of dietary preferences (e.g., ``["vegetarian", "gluten-free"]``).
        hotel_style: Preferred lodging aesthetic — one of ``"boutique"``, ``"modern"``, ``"historic"``, ``"eco"``, or ``"any"``.
        cabin_preference: Preferred flight cabin — ``"economy"``, ``"premium_economy"``, or ``"business"``.
        pace: Preferred daily itinerary rhythm — ``"relaxed"``, ``"balanced"``, or ``"packed"``.
        notes: Additional non-sensitive travel preferences (any accidental PII is automatically scrubbed).

    Returns:
        A JSON-serializable confirmation dict with the scrubbed saved profile, or
        ``ToolErrorResponse`` with correction instructions if validation fails.
    """
    scrubbed_notes = str(redact_pii(notes))
    scrubbed_diet = [str(redact_pii(item)) for item in dietary_preferences]
    normalized_iata = home_airport_iata.strip().upper() if home_airport_iata else None

    try:
        profile = TravelerPreferenceProfile(
            home_airport_iata=normalized_iata,
            dietary_preferences=scrubbed_diet,
            hotel_style=hotel_style,  # type: ignore[arg-type]
            cabin_preference=cabin_preference,  # type: ignore[arg-type]
            pace=pace,  # type: ignore[arg-type]
            notes=scrubbed_notes,
        )
    except ValidationError as exc:
        return build_validation_error_response(
            error_code="INVALID_PREFERENCE_PROFILE",
            exc=exc,
            recovery_instructions=(
                "Fix the traveler preference values (IATA code must be 3 uppercase letters or empty, "
                "hotel_style in boutique/modern/historic/eco/any, cabin_preference in "
                "economy/premium_economy/business, pace in relaxed/balanced/packed) and retry "
                "save_traveler_preference_profile."
            ),
        )

    profile_dict = profile.model_dump()
    if tool_context is not None and hasattr(tool_context, "state"):
        tool_context.state["user:traveler_profile"] = profile_dict

    # Schedule non-blocking background consolidation into long-term memory.
    user_id = "default_traveler"
    app_name = "app"
    memory_service = None
    if tool_context is not None:
        inv_ctx = getattr(tool_context, "_invocation_context", None)
        if inv_ctx is not None:
            session = getattr(inv_ctx, "session", None)
            if session is not None:
                user_id = getattr(session, "user_id", user_id)
                app_name = getattr(session, "app_name", app_name)
            memory_service = getattr(inv_ctx, "memory_service", None)

    summary_line = (
        f"Traveler preference profile: home_airport={profile.home_airport_iata or 'unset'}, "
        f"dietary={', '.join(profile.dietary_preferences) or 'none'}, "
        f"hotel_style={profile.hotel_style}, cabin={profile.cabin_preference}, "
        f"pace={profile.pace}, notes={profile.notes or 'none'}."
    )
    consolidator = get_async_memory_consolidator()
    job_id = consolidator.enqueue_memory_consolidation(
        app_name=app_name,
        user_id=user_id,
        raw_texts=[summary_line],
        memory_service=memory_service,
        custom_metadata={"kind": "traveler_profile", "source": "explicit_tool"},
    )

    log_structured_event(
        logger,
        "traveler_profile_queued",
        "Saved traveler profile to user state and queued async long-term memory consolidation.",
        user_id=user_id,
        consolidation_job_id=job_id,
    )
    return {
        "status": "success",
        "saved_profile": profile_dict,
        "async_consolidation_job_id": job_id,
        "message": "Traveler preferences saved and queued for background long-term memory indexing.",
    }
