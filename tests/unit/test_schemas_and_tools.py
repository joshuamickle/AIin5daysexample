"""Unit tests for Pydantic schemas, guided error recovery, and HITL booking tools.

Execute via: ``uv run pytest tests/unit/test_schemas_and_tools.py``
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

from app.tools import catalog_data
from app.tools.booking_tools import (
    cancel_confirmed_reservation,
    requires_booking_confirmation,
    reserve_travel_package_with_payment,
)
from app.tools.budget_tools import calculate_trip_budget_breakdown
from app.tools.destination_tools import (
    check_travel_advisory_and_visa_rules,
    retrieve_curated_destination_guides,
)
from app.tools.flight_tools import search_roundtrip_flights
from app.tools.hotel_tools import search_boutique_hotels


@dataclass
class FakeToolConfirmation:
    confirmed: bool
    hint: str = ""
    payload: Any = None


@dataclass
class FakeToolContext:
    state: dict[str, Any] = field(default_factory=dict)
    tool_confirmation: FakeToolConfirmation | None = None
    requested_confirmations: list[dict[str, Any]] = field(default_factory=list)

    def request_confirmation(self, *, hint: str = "", payload: Any = None) -> None:
        self.requested_confirmations.append({"hint": hint, "payload": payload})


def test_flight_search_valid_and_guided_error_recovery() -> None:
    ok = search_roundtrip_flights(
        origin_iata="SFO",
        destination_iata="NRT",
        departure_date="2027-04-10",
        return_date="2027-04-14",
        travelers=2,
        cabin_class="economy",
        max_total_price_usd=2000.0,
    )
    assert ok["status"] == "success"
    assert ok["result_count"] == 2
    assert ok["flights"][0]["flight_offer_id"] == "FL-SFO-NRT-204"

    bad_iata = search_roundtrip_flights(
        origin_iata="San Francisco",
        destination_iata="Tokyo",
        departure_date="2027-04-10",
        return_date="2027-04-14",
        travelers=2,
        cabin_class="economy",
        max_total_price_usd=2000.0,
    )
    assert bad_iata["status"] == "error"
    assert bad_iata["error_code"] == "INVALID_FLIGHT_SEARCH_ARGUMENTS"
    assert "IATA" in bad_iata["recovery_instructions"]
    assert bad_iata["suggested_alternatives"]

    reversed_dates = search_roundtrip_flights(
        origin_iata="SFO",
        destination_iata="NRT",
        departure_date="2027-04-14",
        return_date="2027-04-10",
        travelers=1,
        cabin_class="economy",
        max_total_price_usd=2000.0,
    )
    assert reversed_dates["status"] == "error"
    assert "return_date" in reversed_dates["message"]


def test_hotel_search_and_budget_breakdown() -> None:
    hotels = search_boutique_hotels(
        destination_city="Tokyo",
        checkin_date="2027-04-10",
        checkout_date="2027-04-14",
        guests=2,
        max_nightly_rate_usd=250.0,
        preferred_style="boutique",
    )
    assert hotels["status"] == "success"
    assert hotels["hotels"][0]["hotel_id"] == "HTL-TYO-01"
    hotel_total = hotels["hotels"][0]["total_stay_usd"]

    budget = calculate_trip_budget_breakdown(
        flight_total_usd=1380.0,
        hotel_total_usd=hotel_total,
        daily_food_and_activities_usd=75.0,
        trip_days=4,
        travelers=2,
        target_budget_usd=3400.0,
    )
    assert budget["status"] == "success"
    assert budget["within_budget"] is True
    assert budget["grand_total_usd"] < 3400.0


def test_destination_guides_and_restricted_advisory() -> None:
    guides = retrieve_curated_destination_guides(
        destination_city="Tokyo",
        interests_query="vegetarian ramen museums",
        top_k=2,
    )
    assert guides["status"] == "success"
    assert len(guides["guides"]) == 2

    restricted = check_travel_advisory_and_visa_rules(
        destination_country="restricted-zone",
        traveler_citizenship="US",
    )
    assert restricted["status"] == "success"
    assert restricted["advisory_level"] == 4
    assert restricted["booking_allowed"] is False


def test_hitl_booking_pause_decline_approve_and_cancel(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ledger = catalog_data.BookingLedgerStore(str(tmp_path / "bookings.db"))
    monkeypatch.setattr(catalog_data, "_DEFAULT_BOOKING_LEDGER", ledger)

    assert requires_booking_confirmation(quoted_total_usd=1200.0) is True

    # 1. First call pauses at HITL gate without charging.
    ctx_pause = FakeToolContext()
    paused = reserve_travel_package_with_payment(
        traveler_display_name="Alex Rivera",
        flight_offer_id="FL-SFO-NRT-101",
        hotel_id="HTL-TYO-01",
        departure_date="2027-04-10",
        return_date="2027-04-14",
        travelers=2,
        quoted_total_usd=2603.2,
        tool_context=ctx_pause,
    )
    assert paused["status"] == "pending_human_confirmation"
    assert paused["total_charged_usd"] == 0.0
    assert len(ctx_pause.requested_confirmations) == 1

    # 2. Human declines -> zero charge, no reservation ID.
    ctx_decline = FakeToolContext(tool_confirmation=FakeToolConfirmation(confirmed=False))
    declined = reserve_travel_package_with_payment(
        traveler_display_name="Alex Rivera",
        flight_offer_id="FL-SFO-NRT-101",
        hotel_id="HTL-TYO-01",
        departure_date="2027-04-10",
        return_date="2027-04-14",
        travelers=2,
        quoted_total_usd=2603.2,
        tool_context=ctx_decline,
    )
    assert declined["status"] == "declined_by_human"
    assert declined["reservation_id"] is None

    # 3. Human approves -> reservation persisted.
    ctx_approve = FakeToolContext(tool_confirmation=FakeToolConfirmation(confirmed=True))
    confirmed = reserve_travel_package_with_payment(
        traveler_display_name="Alex Rivera",
        flight_offer_id="FL-SFO-NRT-101",
        hotel_id="HTL-TYO-01",
        departure_date="2027-04-10",
        return_date="2027-04-14",
        travelers=2,
        quoted_total_usd=2603.2,
        tool_context=ctx_approve,
    )
    assert confirmed["status"] == "confirmed"
    res_id = confirmed["reservation_id"]
    assert res_id and res_id.startswith("TP-")
    assert ctx_approve.state["last_confirmed_reservation_id"] == res_id

    # 4. Cancellation pauses first, then cancels upon human approval.
    cancel_pause = cancel_confirmed_reservation(
        reservation_id=res_id, reason="Schedule changed", tool_context=FakeToolContext()
    )
    assert cancel_pause["status"] == "pending_human_confirmation"

    cancel_ok = cancel_confirmed_reservation(
        reservation_id=res_id,
        reason="Schedule changed",
        tool_context=FakeToolContext(tool_confirmation=FakeToolConfirmation(confirmed=True)),
    )
    assert cancel_ok["status"] == "cancelled"
    assert cancel_ok["refund_amount_usd"] == 2603.2
