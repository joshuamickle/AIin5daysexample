"""Destination knowledge retrieval (persistent SQLite vector store / Vertex AI Search) and advisories."""

from __future__ import annotations

from typing import Any

from pydantic import ValidationError

from app.observability.logging import get_logger, log_structured_event
from app.schemas import (
    DestinationGuideRequest,
    DestinationGuideResponse,
    GuideSnippet,
    ToolErrorResponse,
    TravelAdvisoryRequest,
    TravelAdvisoryResponse,
    build_validation_error_response,
)
from app.storage.vector_store import get_destination_vector_store
from app.tools.catalog_data import SYNTHETIC_ADVISORIES

logger = get_logger("tools.destinations")


def retrieve_curated_destination_guides(
    destination_city: str,
    interests_query: str,
    top_k: int,
) -> dict[str, Any]:
    """Retrieve curated destination guides from the persistent vector knowledge store.

    Queries the SQLite-backed TF-IDF vector store locally (or Vertex AI Search when
    configured in GCP) to ground dining, museum, neighborhood, and transit
    recommendations in verified synthetic guide documents.

    Args:
        destination_city: Target city name (e.g., ``"Tokyo"``, ``"Lisbon"``, ``"Paris"``, ``"Kyoto"``, ``"Reykjavik"``).
        interests_query: Natural-language themes or preferences (e.g., ``"vegetarian ramen museums transit"``).
        top_k: Maximum number of relevant guide snippets to return (integer between 1 and 6).

    Returns:
        A JSON-serializable dict conforming to ``DestinationGuideResponse`` on success,
        or ``ToolErrorResponse`` with supported city suggestions if unavailable.
    """
    try:
        request = DestinationGuideRequest(
            destination_city=destination_city,
            interests_query=interests_query,
            top_k=top_k,
        )
    except ValidationError as exc:
        return build_validation_error_response(
            error_code="INVALID_GUIDE_QUERY",
            exc=exc,
            recovery_instructions=(
                "Provide a valid destination_city, a non-empty interests_query, and top_k between 1 and 6, "
                "then retry retrieve_curated_destination_guides."
            ),
        )

    store = get_destination_vector_store()
    backend, matches = store.search(
        city=request.destination_city,
        interests_query=request.interests_query,
        top_k=request.top_k,
    )

    if not matches:
        supported = store.list_supported_cities()
        return ToolErrorResponse(
            error_code="DESTINATION_GUIDES_NOT_FOUND",
            message=f"No curated destination guides indexed for '{request.destination_city}'.",
            recovery_instructions=(
                "Inform the traveler which cities have curated guides indexed, or retry "
                "retrieve_curated_destination_guides with a supported city name."
            ),
            suggested_alternatives=supported,
            retryable=True,
        ).model_dump()

    guides = [
        GuideSnippet(
            guide_id=hit.document.guide_id,
            city=hit.document.city,
            category=hit.document.category,
            title=hit.document.title,
            summary=hit.document.summary,
            estimated_cost_usd=hit.document.estimated_cost_usd,
            relevance_score=hit.score,
        )
        for hit in matches
    ]
    response = DestinationGuideResponse(
        retrieval_backend=backend,  # type: ignore[arg-type]
        destination_city=matches[0].document.city,
        guides=guides,
    )
    log_structured_event(
        logger,
        "destination_guides_retrieved",
        "Retrieved curated destination guides from persistent store.",
        city=response.destination_city,
        backend=backend,
        guide_count=len(guides),
    )
    return response.model_dump()


def check_travel_advisory_and_visa_rules(
    destination_country: str,
    traveler_citizenship: str,
) -> dict[str, Any]:
    """Check synthetic travel advisory levels, booking eligibility, and visa entry rules.

    Call this tool before finalizing international itineraries or initiating a
    booking. Level 4 ("Do Not Travel") countries are flagged with
    ``booking_allowed=False`` and must not be booked.

    Args:
        destination_country: Country name (e.g., ``"Japan"``, ``"Portugal"``, ``"France"``, ``"Iceland"``).
        traveler_citizenship: Traveler's passport citizenship (e.g., ``"US"``, ``"UK"``, ``"Canada"``).

    Returns:
        A JSON-serializable dict conforming to ``TravelAdvisoryResponse`` on success,
        or ``ToolErrorResponse`` with supported countries if not found.
    """
    try:
        request = TravelAdvisoryRequest(
            destination_country=destination_country,
            traveler_citizenship=traveler_citizenship,
        )
    except ValidationError as exc:
        return build_validation_error_response(
            error_code="INVALID_ADVISORY_QUERY",
            exc=exc,
            recovery_instructions=(
                "Provide valid destination_country and traveler_citizenship strings and retry "
                "check_travel_advisory_and_visa_rules."
            ),
        )

    record = SYNTHETIC_ADVISORIES.get(request.destination_country.lower())
    if record is None:
        supported = sorted(k.title() for k in SYNTHETIC_ADVISORIES if k != "restricted-zone")
        return ToolErrorResponse(
            error_code="ADVISORY_COUNTRY_NOT_FOUND",
            message=f"No synthetic travel advisory record found for '{request.destination_country}'.",
            recovery_instructions=(
                "Retry check_travel_advisory_and_visa_rules using a supported country name "
                "(e.g., 'Japan', 'Portugal', 'France', 'Iceland'), or advise the traveler "
                "to consult official government travel portals."
            ),
            suggested_alternatives=supported,
            retryable=True,
        ).model_dump()

    citizenship_key = request.traveler_citizenship.lower()
    visa_rule = record["visa_by_citizenship"].get(
        citizenship_key,
        "Verify visa requirements directly with the destination embassy for your passport.",
    )
    response = TravelAdvisoryResponse(
        destination_country=request.destination_country.title(),
        traveler_citizenship=request.traveler_citizenship.upper()
        if len(request.traveler_citizenship) <= 3
        else request.traveler_citizenship.title(),
        advisory_level=record["advisory_level"],
        advisory_summary=record["advisory_summary"],
        booking_allowed=bool(record["booking_allowed"]),
        visa_requirement=visa_rule,
        health_and_entry_notes=list(record["notes"]),
    )
    return response.model_dump()
