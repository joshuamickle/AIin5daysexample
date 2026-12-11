"""Deterministic trip budget calculation tool."""

from __future__ import annotations

from typing import Any

from pydantic import ValidationError

from app.schemas import (
    BudgetBreakdownRequest,
    BudgetBreakdownResponse,
    build_validation_error_response,
)

TRANSIT_PER_TRAVELER_PER_DAY_USD = 18.0
CONTINGENCY_RATIO = 0.08


def calculate_trip_budget_breakdown(
    flight_total_usd: float,
    hotel_total_usd: float,
    daily_food_and_activities_usd: float,
    trip_days: int,
    travelers: int,
    target_budget_usd: float,
) -> dict[str, Any]:
    """Compute an itemized trip budget including local transit and an 8% contingency buffer.

    Use this tool instead of mental arithmetic whenever evaluating whether a
    proposed flight + hotel + activities itinerary satisfies the traveler's budget.

    Args:
        flight_total_usd: Combined roundtrip airfare in USD across all travelers.
        hotel_total_usd: Total hotel stay cost in USD including taxes.
        daily_food_and_activities_usd: Estimated daily spend per traveler in USD for meals and museum/activity tickets.
        trip_days: Number of itinerary days (1 to 30).
        travelers: Number of travelers (1 to 9).
        target_budget_usd: Traveler's maximum total trip budget in USD.

    Returns:
        A JSON-serializable dict conforming to ``BudgetBreakdownResponse`` with
        ``within_budget`` and ``budget_delta_usd``, or ``ToolErrorResponse`` on invalid inputs.
    """
    try:
        request = BudgetBreakdownRequest(
            flight_total_usd=flight_total_usd,
            hotel_total_usd=hotel_total_usd,
            daily_food_and_activities_usd=daily_food_and_activities_usd,
            trip_days=trip_days,
            travelers=travelers,
            target_budget_usd=target_budget_usd,
        )
    except ValidationError as exc:
        return build_validation_error_response(
            error_code="INVALID_BUDGET_INPUTS",
            exc=exc,
            recovery_instructions=(
                "Ensure all cost inputs are non-negative numbers, target_budget_usd > 0, "
                "trip_days is 1-30, and travelers is 1-9, then retry calculate_trip_budget_breakdown."
            ),
        )

    activities_total = round(
        request.daily_food_and_activities_usd * request.trip_days * request.travelers, 2
    )
    transit_total = round(
        TRANSIT_PER_TRAVELER_PER_DAY_USD * request.trip_days * request.travelers, 2
    )
    subtotal = (
        request.flight_total_usd
        + request.hotel_total_usd
        + activities_total
        + transit_total
    )
    contingency = round(subtotal * CONTINGENCY_RATIO, 2)
    grand_total = round(subtotal + contingency, 2)
    per_traveler = round(grand_total / request.travelers, 2)
    delta = round(request.target_budget_usd - grand_total, 2)

    response = BudgetBreakdownResponse(
        flight_total_usd=round(request.flight_total_usd, 2),
        hotel_total_usd=round(request.hotel_total_usd, 2),
        activities_and_dining_total_usd=activities_total,
        local_transit_estimate_usd=transit_total,
        contingency_buffer_usd=contingency,
        grand_total_usd=grand_total,
        per_traveler_usd=per_traveler,
        target_budget_usd=round(request.target_budget_usd, 2),
        within_budget=grand_total <= request.target_budget_usd,
        budget_delta_usd=delta,
    )
    return response.model_dump()
