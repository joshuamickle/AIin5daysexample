"""Strict Pydantic v2 input/output schemas and guided error models for TripPilot Concierge.

Every tool validates its arguments through an explicit Pydantic request model
(``extra="forbid"``) and returns a serialized response schema or a structured
``ToolErrorResponse`` containing concrete recovery instructions for the LLM.
"""

from __future__ import annotations

import datetime as dt
import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

IATA_PATTERN = re.compile(r"^[A-Z]{3}$")
ISO_DATE_PATTERN = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _parse_iso_date(value: str, field_name: str) -> dt.date:
    if not ISO_DATE_PATTERN.match(value):
        raise ValueError(
            f"{field_name} must be formatted as YYYY-MM-DD (received {value!r})."
        )
    try:
        return dt.date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError(
            f"{field_name} is not a valid calendar date: {value!r}."
        ) from exc


class StrictBaseModel(BaseModel):
    """Base schema rejecting unknown fields to constrain LLM tool arguments."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class ToolErrorResponse(StrictBaseModel):
    """Structured guided error payload returned to the LLM for self-recovery."""

    status: Literal["error"] = "error"
    error_code: str = Field(
        description="Machine-readable error identifier (e.g., INVALID_IATA_CODE)."
    )
    message: str = Field(description="Human-readable explanation of what failed.")
    recovery_instructions: str = Field(
        description="Actionable step-by-step instructions telling the LLM how to fix and retry."
    )
    suggested_alternatives: list[str] = Field(
        default_factory=list,
        description="Optional valid options or alternatives the LLM can immediately use.",
    )
    retryable: bool = Field(
        default=True,
        description="Whether retrying with corrected arguments is expected to succeed.",
    )


class FlightSearchRequest(StrictBaseModel):
    """Strict input schema for ``search_roundtrip_flights``."""

    origin_iata: str = Field(
        description="3-letter uppercase departure airport IATA code (e.g., 'SFO', 'JFK')."
    )
    destination_iata: str = Field(
        description="3-letter uppercase destination airport IATA code (e.g., 'NRT', 'LIS', 'CDG')."
    )
    departure_date: str = Field(
        description="Outbound departure date in ISO-8601 format (YYYY-MM-DD)."
    )
    return_date: str = Field(
        description="Return departure date in ISO-8601 format (YYYY-MM-DD), strictly after departure_date."
    )
    travelers: int = Field(
        ge=1,
        le=9,
        description="Number of passengers traveling together (1 to 9).",
    )
    cabin_class: Literal["economy", "premium_economy", "business"] = Field(
        description="Requested airline cabin class."
    )
    max_total_price_usd: float = Field(
        gt=0,
        le=50000,
        description="Maximum combined roundtrip airfare budget in USD across all travelers.",
    )

    @field_validator("origin_iata", "destination_iata")
    @classmethod
    def validate_iata(cls, value: str) -> str:
        if not IATA_PATTERN.match(value):
            raise ValueError(
                f"Expected a 3-letter uppercase IATA airport code (e.g. 'SFO', 'NRT'), got {value!r}."
            )
        return value

    @model_validator(mode="after")
    def validate_trip_dates_and_route(self) -> FlightSearchRequest:
        if self.origin_iata == self.destination_iata:
            raise ValueError(
                f"origin_iata and destination_iata cannot be identical ({self.origin_iata})."
            )
        dep = _parse_iso_date(self.departure_date, "departure_date")
        ret = _parse_iso_date(self.return_date, "return_date")
        if ret <= dep:
            raise ValueError(
                f"return_date ({self.return_date}) must be strictly after departure_date ({self.departure_date})."
            )
        if (ret - dep).days > 30:
            raise ValueError(
                "Trip duration exceeds the 30-day concierge planning policy limit."
            )
        return self


class FlightOption(StrictBaseModel):
    """Single roundtrip flight option returned by synthetic inventory."""

    flight_offer_id: str
    airline: str
    origin_iata: str
    destination_iata: str
    departure_date: str
    return_date: str
    cabin_class: Literal["economy", "premium_economy", "business"]
    stops: int = Field(ge=0, le=2)
    duration_hours: float = Field(gt=0)
    price_per_traveler_usd: float = Field(gt=0)
    total_price_usd: float = Field(gt=0)
    refundable: bool
    baggage_included: str


class FlightSearchResponse(StrictBaseModel):
    """Structured output schema for ``search_roundtrip_flights``."""

    status: Literal["success"] = "success"
    query: FlightSearchRequest
    result_count: int = Field(ge=0)
    flights: list[FlightOption]


class HotelSearchRequest(StrictBaseModel):
    """Strict input schema for ``search_boutique_hotels``."""

    destination_city: str = Field(
        min_length=2,
        max_length=60,
        description="Destination city name (e.g., 'Tokyo', 'Lisbon', 'Paris', 'Kyoto', 'Reykjavik').",
    )
    checkin_date: str = Field(description="Hotel check-in date in YYYY-MM-DD format.")
    checkout_date: str = Field(
        description="Hotel check-out date in YYYY-MM-DD format, strictly after checkin_date."
    )
    guests: int = Field(ge=1, le=9, description="Total number of guests.")
    max_nightly_rate_usd: float = Field(
        gt=0,
        le=5000,
        description="Maximum nightly room rate in USD before taxes.",
    )
    preferred_style: Literal["boutique", "modern", "historic", "eco", "any"] = Field(
        description="Preferred hotel style filter."
    )

    @model_validator(mode="after")
    def validate_dates(self) -> HotelSearchRequest:
        ci = _parse_iso_date(self.checkin_date, "checkin_date")
        co = _parse_iso_date(self.checkout_date, "checkout_date")
        if co <= ci:
            raise ValueError(
                f"checkout_date ({self.checkout_date}) must be strictly after checkin_date ({self.checkin_date})."
            )
        if (co - ci).days > 30:
            raise ValueError("Hotel stay cannot exceed 30 nights.")
        return self


class HotelOption(StrictBaseModel):
    """Single hotel listing from synthetic inventory."""

    hotel_id: str
    name: str
    city: str
    neighborhood: str
    style: Literal["boutique", "modern", "historic", "eco"]
    nightly_rate_usd: float = Field(gt=0)
    nights: int = Field(ge=1)
    estimated_taxes_usd: float = Field(ge=0)
    total_stay_usd: float = Field(gt=0)
    rating: float = Field(ge=1.0, le=5.0)
    transit_minutes: int = Field(ge=1)
    free_cancellation: bool
    amenities: list[str]


class HotelSearchResponse(StrictBaseModel):
    """Structured output schema for ``search_boutique_hotels``."""

    status: Literal["success"] = "success"
    destination_city: str
    nights: int = Field(ge=1)
    result_count: int = Field(ge=0)
    hotels: list[HotelOption]


class DestinationGuideRequest(StrictBaseModel):
    """Strict input schema for ``retrieve_curated_destination_guides``."""

    destination_city: str = Field(min_length=2, max_length=60)
    interests_query: str = Field(
        min_length=2,
        max_length=200,
        description="Traveler interests or themes (e.g., 'vegetarian ramen museums transit').",
    )
    top_k: int = Field(ge=1, le=6, description="Maximum guide chunks to retrieve (1-6).")


class GuideSnippet(StrictBaseModel):
    """Single retrieved destination guide entry."""

    guide_id: str
    city: str
    category: str
    title: str
    summary: str
    estimated_cost_usd: float = Field(ge=0)
    relevance_score: float = Field(ge=0.0, le=1.0)


class DestinationGuideResponse(StrictBaseModel):
    """Structured output schema for ``retrieve_curated_destination_guides``."""

    status: Literal["success"] = "success"
    retrieval_backend: Literal["sqlite_vector_store", "vertex_ai_search"]
    destination_city: str
    guides: list[GuideSnippet]


class TravelAdvisoryRequest(StrictBaseModel):
    """Strict input schema for ``check_travel_advisory_and_visa_rules``."""

    destination_country: str = Field(min_length=2, max_length=60)
    traveler_citizenship: str = Field(
        min_length=2,
        max_length=60,
        description="Traveler passport country (e.g., 'US', 'UK', 'Canada').",
    )


class TravelAdvisoryResponse(StrictBaseModel):
    """Structured travel advisory and visa guidance response."""

    status: Literal["success"] = "success"
    destination_country: str
    traveler_citizenship: str
    advisory_level: Literal[1, 2, 3, 4]
    advisory_summary: str
    booking_allowed: bool
    visa_requirement: str
    health_and_entry_notes: list[str]


class BudgetBreakdownRequest(StrictBaseModel):
    """Strict input schema for ``calculate_trip_budget_breakdown``."""

    flight_total_usd: float = Field(ge=0, le=50000)
    hotel_total_usd: float = Field(ge=0, le=50000)
    daily_food_and_activities_usd: float = Field(ge=0, le=5000)
    trip_days: int = Field(ge=1, le=30)
    travelers: int = Field(ge=1, le=9)
    target_budget_usd: float = Field(gt=0, le=100000)


class BudgetBreakdownResponse(StrictBaseModel):
    """Itemized budget report with contingency buffer and compliance flag."""

    status: Literal["success"] = "success"
    flight_total_usd: float
    hotel_total_usd: float
    activities_and_dining_total_usd: float
    local_transit_estimate_usd: float
    contingency_buffer_usd: float
    grand_total_usd: float
    per_traveler_usd: float
    target_budget_usd: float
    within_budget: bool
    budget_delta_usd: float = Field(
        description="Positive when under budget, negative when over budget."
    )


class BookingRequest(StrictBaseModel):
    """Strict input schema for ``reserve_travel_package_with_payment``."""

    traveler_display_name: str = Field(
        min_length=2,
        max_length=80,
        description="Non-sensitive traveler display name (e.g., 'Alex Rivera'). Never pass raw card or passport numbers.",
    )
    flight_offer_id: str = Field(min_length=4, max_length=40)
    hotel_id: str = Field(min_length=4, max_length=40)
    departure_date: str
    return_date: str
    travelers: int = Field(ge=1, le=9)
    quoted_total_usd: float = Field(gt=0, le=50000)

    @model_validator(mode="after")
    def validate_dates(self) -> BookingRequest:
        dep = _parse_iso_date(self.departure_date, "departure_date")
        ret = _parse_iso_date(self.return_date, "return_date")
        if ret <= dep:
            raise ValueError("return_date must be strictly after departure_date.")
        return self


class BookingConfirmationResponse(StrictBaseModel):
    """Structured output for ``reserve_travel_package_with_payment``."""

    status: Literal["confirmed", "pending_human_confirmation", "declined_by_human"]
    reservation_id: str | None = None
    flight_offer_id: str
    hotel_id: str
    total_charged_usd: float = Field(ge=0)
    cancellation_policy: str
    message: str


class CancellationRequest(StrictBaseModel):
    """Strict input schema for ``cancel_confirmed_reservation``."""

    reservation_id: str = Field(
        pattern=r"^TP-[A-Z0-9]{6,12}$",
        description="Confirmed TripPilot reservation ID (e.g., 'TP-8A4C2F10').",
    )
    reason: str = Field(min_length=3, max_length=200)


class CancellationResponse(StrictBaseModel):
    """Structured output for ``cancel_confirmed_reservation``."""

    status: Literal["cancelled", "pending_human_confirmation", "declined_by_human"]
    reservation_id: str
    refund_amount_usd: float = Field(ge=0)
    message: str


class TravelerPreferenceProfile(StrictBaseModel):
    """Structured long-term traveler profile stored asynchronously after PII scrubbing."""

    home_airport_iata: str | None = Field(default=None)
    dietary_preferences: list[str] = Field(default_factory=list)
    hotel_style: Literal["boutique", "modern", "historic", "eco", "any"] = "any"
    cabin_preference: Literal["economy", "premium_economy", "business"] = "economy"
    pace: Literal["relaxed", "balanced", "packed"] = "balanced"
    notes: str = Field(default="", max_length=400)

    @field_validator("home_airport_iata")
    @classmethod
    def validate_optional_iata(cls, value: str | None) -> str | None:
        if value is None or value == "":
            return None
        if not IATA_PATTERN.match(value):
            raise ValueError(
                f"home_airport_iata must be a 3-letter uppercase IATA code, got {value!r}."
            )
        return value


class SelfEvalReport(StrictBaseModel):
    """Structured output schema for ``itinerary_self_eval_agent`` self-evaluation guardrail."""

    passed: bool = Field(
        description="True only if the draft itinerary satisfies budget, dates, grounding, and traveler preferences."
    )
    score: float = Field(ge=0.0, le=1.0, description="Normalized itinerary quality score (0.0 to 1.0).")
    budget_compliant: bool = Field(
        description="Whether itemized trip cost stays at or below the traveler's stated budget."
    )
    preferences_honored: bool = Field(
        description="Whether dietary, pacing, and lodging preferences are explicitly addressed."
    )
    grounded_in_tool_data: bool = Field(
        description="Whether flight IDs, hotel IDs, and prices come strictly from tool outputs."
    )
    issues_found: list[str] = Field(
        default_factory=list,
        description="Concrete defects the itinerary reviser must fix if passed is False.",
    )
    revision_guidance: str = Field(
        default="",
        description="Actionable instructions for improving the draft itinerary.",
    )


def build_validation_error_response(
    error_code: str,
    exc: Exception,
    recovery_instructions: str,
    suggested_alternatives: list[str] | None = None,
) -> dict[str, Any]:
    """Convert any validation exception into a guided ``ToolErrorResponse`` dict."""
    return ToolErrorResponse(
        error_code=error_code,
        message=str(exc),
        recovery_instructions=recovery_instructions,
        suggested_alternatives=suggested_alternatives or [],
        retryable=True,
    ).model_dump()
