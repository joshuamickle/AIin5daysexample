"""Flight research tool with strict Pydantic validation and guided error recovery."""

from __future__ import annotations

from typing import Any

from pydantic import ValidationError

from app.observability.logging import get_logger, log_structured_event
from app.schemas import (
    FlightOption,
    FlightSearchRequest,
    FlightSearchResponse,
    ToolErrorResponse,
    build_validation_error_response,
)
from app.tools.catalog_data import CITY_TO_IATA_HINTS, SYNTHETIC_FLIGHTS

logger = get_logger("tools.flights")


def search_roundtrip_flights(
    origin_iata: str,
    destination_iata: str,
    departure_date: str,
    return_date: str,
    travelers: int,
    cabin_class: str,
    max_total_price_usd: float,
) -> dict[str, Any]:
    """Search synthetic roundtrip flight offers matching route, dates, cabin, and total budget.

    Use this tool whenever a traveler needs airfare pricing or route comparisons.
    All airport codes MUST be 3-letter uppercase IATA codes (e.g., ``"SFO"`` for
    San Francisco, ``"NRT"`` for Tokyo Narita, ``"LIS"`` for Lisbon, ``"CDG"``
    for Paris, ``"KIX"`` for Kyoto/Osaka, ``"KEF"`` for Reykjavik).

    Args:
        origin_iata: 3-letter uppercase departure airport IATA code (e.g., ``"SFO"``).
        destination_iata: 3-letter uppercase arrival airport IATA code (e.g., ``"NRT"``).
        departure_date: Outbound flight date in ISO-8601 format (``YYYY-MM-DD``).
        return_date: Return flight date in ISO-8601 format (``YYYY-MM-DD``), strictly after ``departure_date``.
        travelers: Total passenger count from 1 to 9.
        cabin_class: Cabin tier — one of ``"economy"``, ``"premium_economy"``, or ``"business"``.
        max_total_price_usd: Maximum combined roundtrip airfare budget in USD for all travelers.

    Returns:
        A JSON-serializable dict conforming to ``FlightSearchResponse`` on success,
        or ``ToolErrorResponse`` with actionable ``recovery_instructions`` on validation
        or no-match errors.
    """
    try:
        request = FlightSearchRequest(
            origin_iata=origin_iata,
            destination_iata=destination_iata,
            departure_date=departure_date,
            return_date=return_date,
            travelers=travelers,
            cabin_class=cabin_class,  # type: ignore[arg-type]
            max_total_price_usd=max_total_price_usd,
        )
    except ValidationError as exc:
        hints = [
            f"{city.title()} -> {code}" for city, code in sorted(CITY_TO_IATA_HINTS.items())
        ]
        return build_validation_error_response(
            error_code="INVALID_FLIGHT_SEARCH_ARGUMENTS",
            exc=exc,
            recovery_instructions=(
                "Fix the invalid argument(s) and retry search_roundtrip_flights. "
                "Convert city names to 3-letter uppercase IATA codes (e.g. 'San Francisco' -> 'SFO', "
                "'Tokyo' -> 'NRT'), ensure dates use YYYY-MM-DD with return_date strictly after "
                "departure_date, and choose cabin_class from economy, premium_economy, or business."
            ),
            suggested_alternatives=hints,
        )

    route_matches = [
        item
        for item in SYNTHETIC_FLIGHTS
        if item["origin_iata"] == request.origin_iata
        and item["destination_iata"] == request.destination_iata
    ]

    if not route_matches:
        supported_routes = sorted(
            {f"{f['origin_iata']}->{f['destination_iata']}" for f in SYNTHETIC_FLIGHTS}
        )
        return ToolErrorResponse(
            error_code="UNSUPPORTED_FLIGHT_ROUTE",
            message=(
                f"No synthetic nonstop/1-stop flights found from {request.origin_iata} "
                f"to {request.destination_iata}."
            ),
            recovery_instructions=(
                "Inform the traveler that direct inventory is unavailable for this exact pair, "
                "or retry search_roundtrip_flights using one of the supported hub routes listed "
                "in suggested_alternatives."
            ),
            suggested_alternatives=supported_routes,
            retryable=True,
        ).model_dump()

    flights: list[FlightOption] = []
    cheapest_total = float("inf")
    for item in route_matches:
        per_traveler = float(item["base_prices"][request.cabin_class])
        total_price = round(per_traveler * request.travelers, 2)
        cheapest_total = min(cheapest_total, total_price)
        if total_price <= request.max_total_price_usd:
            flights.append(
                FlightOption(
                    flight_offer_id=item["flight_offer_id"],
                    airline=item["airline"],
                    origin_iata=item["origin_iata"],
                    destination_iata=item["destination_iata"],
                    departure_date=request.departure_date,
                    return_date=request.return_date,
                    cabin_class=request.cabin_class,
                    stops=item["stops"],
                    duration_hours=item["duration_hours"],
                    price_per_traveler_usd=per_traveler,
                    total_price_usd=total_price,
                    refundable=item["refundable"],
                    baggage_included=item["baggage_included"],
                )
            )

    if not flights:
        return ToolErrorResponse(
            error_code="NO_FLIGHTS_WITHIN_BUDGET",
            message=(
                f"Found {len(route_matches)} flight(s) for {request.origin_iata}->{request.destination_iata} "
                f"in {request.cabin_class}, but the lowest total fare for {request.travelers} traveler(s) "
                f"is ${cheapest_total:.2f}, exceeding max_total_price_usd=${request.max_total_price_usd:.2f}."
            ),
            recovery_instructions=(
                f"Retry search_roundtrip_flights with cabin_class='economy' or increase "
                f"max_total_price_usd to at least {cheapest_total:.2f}, and explain the budget trade-off."
            ),
            suggested_alternatives=[
                f"Set max_total_price_usd >= {cheapest_total:.2f}",
                "Switch cabin_class to 'economy'",
            ],
            retryable=True,
        ).model_dump()

    flights.sort(key=lambda option: (option.total_price_usd, option.stops))
    response = FlightSearchResponse(
        query=request,
        result_count=len(flights),
        flights=flights,
    )
    log_structured_event(
        logger,
        "flight_search_completed",
        "Completed synthetic roundtrip flight search.",
        route=f"{request.origin_iata}->{request.destination_iata}",
        result_count=response.result_count,
    )
    return response.model_dump()
