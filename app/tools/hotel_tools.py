"""Hotel search tool with strict schema validation and guided recovery."""

from __future__ import annotations

import datetime as dt
from typing import Any

from pydantic import ValidationError

from app.observability.logging import get_logger, log_structured_event
from app.schemas import (
    HotelOption,
    HotelSearchRequest,
    HotelSearchResponse,
    ToolErrorResponse,
    build_validation_error_response,
)
from app.tools.catalog_data import SYNTHETIC_HOTELS

logger = get_logger("tools.hotels")

TAX_RATE = 0.12


def search_boutique_hotels(
    destination_city: str,
    checkin_date: str,
    checkout_date: str,
    guests: int,
    max_nightly_rate_usd: float,
    preferred_style: str,
) -> dict[str, Any]:
    """Search synthetic curated hotels by city, dates, nightly cap, and hotel style.

    Calculates exact total stay cost including estimated 12% local lodging taxes
    so downstream budget calculations remain fully grounded.

    Args:
        destination_city: City name (e.g., ``"Tokyo"``, ``"Lisbon"``, ``"Paris"``, ``"Kyoto"``, ``"Reykjavik"``).
        checkin_date: Check-in date in ISO-8601 format (``YYYY-MM-DD``).
        checkout_date: Check-out date in ISO-8601 format (``YYYY-MM-DD``), strictly after ``checkin_date``.
        guests: Total guest count from 1 to 9.
        max_nightly_rate_usd: Maximum pre-tax nightly room rate in USD.
        preferred_style: Style preference — one of ``"boutique"``, ``"modern"``, ``"historic"``, ``"eco"``, or ``"any"``.

    Returns:
        A JSON-serializable dict conforming to ``HotelSearchResponse`` on success,
        or ``ToolErrorResponse`` with concrete ``recovery_instructions`` on failure.
    """
    try:
        request = HotelSearchRequest(
            destination_city=destination_city,
            checkin_date=checkin_date,
            checkout_date=checkout_date,
            guests=guests,
            max_nightly_rate_usd=max_nightly_rate_usd,
            preferred_style=preferred_style,  # type: ignore[arg-type]
        )
    except ValidationError as exc:
        return build_validation_error_response(
            error_code="INVALID_HOTEL_SEARCH_ARGUMENTS",
            exc=exc,
            recovery_instructions=(
                "Correct the hotel search parameters and retry search_boutique_hotels. "
                "Ensure dates use YYYY-MM-DD with checkout_date after checkin_date, and "
                "preferred_style is one of: boutique, modern, historic, eco, any."
            ),
            suggested_alternatives=sorted({h["city"] for h in SYNTHETIC_HOTELS}),
        )

    city_matches = [
        h for h in SYNTHETIC_HOTELS if h["city"].lower() == request.destination_city.lower()
    ]
    if not city_matches:
        supported_cities = sorted({h["city"] for h in SYNTHETIC_HOTELS})
        return ToolErrorResponse(
            error_code="UNSUPPORTED_HOTEL_CITY",
            message=f"No synthetic hotel catalog entries found for city '{request.destination_city}'.",
            recovery_instructions=(
                "Check the spelling of destination_city or suggest one of the supported "
                "destinations listed in suggested_alternatives."
            ),
            suggested_alternatives=supported_cities,
            retryable=True,
        ).model_dump()

    nights = (
        dt.date.fromisoformat(request.checkout_date)
        - dt.date.fromisoformat(request.checkin_date)
    ).days

    filtered: list[HotelOption] = []
    min_city_rate = min(float(h["nightly_rate_usd"]) for h in city_matches)
    for item in city_matches:
        if request.preferred_style != "any" and item["style"] != request.preferred_style:
            continue
        if float(item["nightly_rate_usd"]) > request.max_nightly_rate_usd:
            continue
        subtotal = float(item["nightly_rate_usd"]) * nights
        taxes = round(subtotal * TAX_RATE, 2)
        total_stay = round(subtotal + taxes, 2)
        filtered.append(
            HotelOption(
                hotel_id=item["hotel_id"],
                name=item["name"],
                city=item["city"],
                neighborhood=item["neighborhood"],
                style=item["style"],
                nightly_rate_usd=float(item["nightly_rate_usd"]),
                nights=nights,
                estimated_taxes_usd=taxes,
                total_stay_usd=total_stay,
                rating=float(item["rating"]),
                transit_minutes=int(item["transit_minutes"]),
                free_cancellation=bool(item["free_cancellation"]),
                amenities=list(item["amenities"]),
            )
        )

    if not filtered:
        return ToolErrorResponse(
            error_code="NO_HOTELS_MATCHING_FILTERS",
            message=(
                f"No hotels in {request.destination_city} matched style='{request.preferred_style}' "
                f"at <= ${request.max_nightly_rate_usd:.2f}/night. Lowest rate in this city is "
                f"${min_city_rate:.2f}/night."
            ),
            recovery_instructions=(
                f"Retry search_boutique_hotels with preferred_style='any' and/or set "
                f"max_nightly_rate_usd to at least {min_city_rate:.2f}."
            ),
            suggested_alternatives=[
                "Set preferred_style='any'",
                f"Raise max_nightly_rate_usd >= {min_city_rate:.2f}",
            ],
            retryable=True,
        ).model_dump()

    filtered.sort(key=lambda option: (-option.rating, option.nightly_rate_usd))
    response = HotelSearchResponse(
        destination_city=city_matches[0]["city"],
        nights=nights,
        result_count=len(filtered),
        hotels=filtered,
    )
    log_structured_event(
        logger,
        "hotel_search_completed",
        "Completed synthetic boutique hotel search.",
        city=response.destination_city,
        nights=nights,
        result_count=response.result_count,
    )
    return response.model_dump()
