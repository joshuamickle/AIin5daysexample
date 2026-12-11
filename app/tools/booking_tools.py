"""High-stakes booking and cancellation tools guarded by explicit Human-in-the-Loop (HITL) hooks.

Both tools implement dual-layer HITL protection:
1. ADK ``FunctionTool(..., require_confirmation=...)`` declarative confirmation gate.
2. Explicit in-function ``tool_context.tool_confirmation`` inspection and
   ``tool_context.request_confirmation(hint=..., payload=...)`` pause so no paid
   charge or cancellation can ever execute without explicit human approval.
"""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from google.adk.tools import ToolContext

from pydantic import ValidationError

from app.config import load_settings
from app.observability.logging import get_logger, log_structured_event
from app.schemas import (
    BookingConfirmationResponse,
    BookingRequest,
    CancellationRequest,
    CancellationResponse,
    ToolErrorResponse,
    build_validation_error_response,
)
from app.tools.catalog_data import (
    SYNTHETIC_FLIGHTS,
    SYNTHETIC_HOTELS,
    get_booking_ledger,
)

logger = get_logger("tools.booking")


def requires_booking_confirmation(quoted_total_usd: float, **_: Any) -> bool:
    """Conditional ADK HITL predicate requiring approval for any paid reservation."""
    settings = load_settings()
    return float(quoted_total_usd) > settings.policy.hitl_confirmation_threshold_usd


def reserve_travel_package_with_payment(
    traveler_display_name: str,
    flight_offer_id: str,
    hotel_id: str,
    departure_date: str,
    return_date: str,
    travelers: int,
    quoted_total_usd: float,
    tool_context: ToolContext | None = None,
) -> dict[str, Any]:
    """Reserve a synthetic flight + hotel travel package after explicit human confirmation.

    HIGH-STAKES ACTION: This tool initiates a simulated payment charge and writes a
    confirmed reservation into the persistent booking ledger. It ALWAYS pauses for
    explicit human confirmation before executing the charge.

    Args:
        traveler_display_name: Traveler name for the reservation (e.g., ``"Alex Rivera"``). Do NOT include raw credit card or passport numbers.
        flight_offer_id: Exact flight offer ID returned by ``search_roundtrip_flights`` (e.g., ``"FL-SFO-NRT-101"``).
        hotel_id: Exact hotel ID returned by ``search_boutique_hotels`` (e.g., ``"HTL-TYO-01"``).
        departure_date: Trip start date in ISO-8601 format (``YYYY-MM-DD``).
        return_date: Trip return date in ISO-8601 format (``YYYY-MM-DD``).
        travelers: Passenger count (1 to 9).
        quoted_total_usd: Quoted combined USD total for the booking package.

    Returns:
        A JSON-serializable dict conforming to ``BookingConfirmationResponse`` or
        ``ToolErrorResponse``.
    """
    try:
        request = BookingRequest(
            traveler_display_name=traveler_display_name,
            flight_offer_id=flight_offer_id,
            hotel_id=hotel_id,
            departure_date=departure_date,
            return_date=return_date,
            travelers=travelers,
            quoted_total_usd=quoted_total_usd,
        )
    except ValidationError as exc:
        return build_validation_error_response(
            error_code="INVALID_BOOKING_REQUEST",
            exc=exc,
            recovery_instructions=(
                "Verify flight_offer_id, hotel_id, ISO dates, travelers, and quoted_total_usd, "
                "then retry reserve_travel_package_with_payment."
            ),
        )

    settings = load_settings()
    if request.quoted_total_usd > settings.policy.max_single_booking_usd:
        return ToolErrorResponse(
            error_code="BOOKING_EXCEEDS_POLICY_LIMIT",
            message=(
                f"Requested charge ${request.quoted_total_usd:.2f} exceeds the single-booking "
                f"safety cap of ${settings.policy.max_single_booking_usd:.2f}."
            ),
            recovery_instructions=(
                "Inform the traveler that automated bookings above the policy cap must be split "
                "or booked directly with a live travel advisor, and offer lower-cost itinerary options."
            ),
            retryable=False,
        ).model_dump()

    flight_match = next(
        (f for f in SYNTHETIC_FLIGHTS if f["flight_offer_id"] == request.flight_offer_id),
        None,
    )
    hotel_match = next(
        (h for h in SYNTHETIC_HOTELS if h["hotel_id"] == request.hotel_id),
        None,
    )
    if flight_match is None or hotel_match is None:
        return ToolErrorResponse(
            error_code="UNVERIFIED_OFFER_ID",
            message=(
                f"Could not verify flight_offer_id={request.flight_offer_id!r} and/or "
                f"hotel_id={request.hotel_id!r} in active synthetic inventory."
            ),
            recovery_instructions=(
                "Call search_roundtrip_flights and search_boutique_hotels first to retrieve "
                "valid offer IDs before calling reserve_travel_package_with_payment."
            ),
            suggested_alternatives=[
                f"Sample flights: {', '.join(f['flight_offer_id'] for f in SYNTHETIC_FLIGHTS[:3])}",
                f"Sample hotels: {', '.join(h['hotel_id'] for h in SYNTHETIC_HOTELS[:3])}",
            ],
            retryable=True,
        ).model_dump()

    cancellation_policy = (
        "Free cancellation up to 48 hours before departure."
        if flight_match["refundable"] and hotel_match["free_cancellation"]
        else "Partially non-refundable fare rules apply after confirmation."
    )

    # Explicit Human-in-the-Loop (HITL) stop gate.
    tool_confirmation = getattr(tool_context, "tool_confirmation", None)
    if tool_confirmation is None:
        confirmation_payload = {
            "action": "reserve_travel_package_with_payment",
            "traveler_display_name": request.traveler_display_name,
            "flight_offer_id": request.flight_offer_id,
            "airline": flight_match["airline"],
            "hotel_id": request.hotel_id,
            "hotel_name": hotel_match["name"],
            "dates": f"{request.departure_date} to {request.return_date}",
            "travelers": request.travelers,
            "quoted_total_usd": request.quoted_total_usd,
            "cancellation_policy": cancellation_policy,
        }
        hint = (
            f"HUMAN APPROVAL REQUIRED: Confirm charging ${request.quoted_total_usd:,.2f} USD "
            f"for {request.travelers} traveler(s) on {flight_match['airline']} "
            f"({request.flight_offer_id}) + {hotel_match['name']} ({request.hotel_id}) "
            f"from {request.departure_date} to {request.return_date}. "
            f"Terms: {cancellation_policy}"
        )
        if tool_context is not None and hasattr(tool_context, "request_confirmation"):
            tool_context.request_confirmation(hint=hint, payload=confirmation_payload)
        log_structured_event(
            logger,
            "hitl_confirmation_requested",
            "Paused paid booking execution pending explicit human approval.",
            flight_offer_id=request.flight_offer_id,
            hotel_id=request.hotel_id,
            quoted_total_usd=request.quoted_total_usd,
        )
        return BookingConfirmationResponse(
            status="pending_human_confirmation",
            reservation_id=None,
            flight_offer_id=request.flight_offer_id,
            hotel_id=request.hotel_id,
            total_charged_usd=0.0,
            cancellation_policy=cancellation_policy,
            message=hint,
        ).model_dump()

    if not getattr(tool_confirmation, "confirmed", False):
        log_structured_event(
            logger,
            "hitl_confirmation_declined",
            "Human declined travel package booking; no charge applied.",
            flight_offer_id=request.flight_offer_id,
            hotel_id=request.hotel_id,
        )
        return BookingConfirmationResponse(
            status="declined_by_human",
            reservation_id=None,
            flight_offer_id=request.flight_offer_id,
            hotel_id=request.hotel_id,
            total_charged_usd=0.0,
            cancellation_policy=cancellation_policy,
            message="Booking cancelled prior to payment at the traveler's request. No charges were made.",
        ).model_dump()

    reservation_id = f"TP-{uuid.uuid4().hex[:8].upper()}"
    ledger = get_booking_ledger()
    ledger.create_reservation(
        reservation_id=reservation_id,
        traveler_display_name=request.traveler_display_name,
        flight_offer_id=request.flight_offer_id,
        hotel_id=request.hotel_id,
        departure_date=request.departure_date,
        return_date=request.return_date,
        travelers=request.travelers,
        total_charged_usd=request.quoted_total_usd,
    )
    if tool_context is not None and hasattr(tool_context, "state"):
        tool_context.state["last_confirmed_reservation_id"] = reservation_id

    log_structured_event(
        logger,
        "booking_confirmed",
        "Confirmed synthetic travel package booking after human approval.",
        reservation_id=reservation_id,
        total_charged_usd=request.quoted_total_usd,
    )
    return BookingConfirmationResponse(
        status="confirmed",
        reservation_id=reservation_id,
        flight_offer_id=request.flight_offer_id,
        hotel_id=request.hotel_id,
        total_charged_usd=request.quoted_total_usd,
        cancellation_policy=cancellation_policy,
        message=(
            f"Reservation {reservation_id} confirmed for {request.traveler_display_name}. "
            f"Simulated charge: ${request.quoted_total_usd:,.2f} USD."
        ),
    ).model_dump()


def cancel_confirmed_reservation(
    reservation_id: str,
    reason: str,
    tool_context: ToolContext | None = None,
) -> dict[str, Any]:
    """Cancel an existing confirmed TripPilot reservation after explicit human confirmation.

    HIGH-STAKES ACTION: Irreversibly cancels a confirmed itinerary and computes
    simulated refund eligibility. Requires human confirmation before execution.

    Args:
        reservation_id: Confirmed TripPilot reservation ID formatted as ``TP-XXXXXXXX``.
        reason: Brief explanation of why the traveler is cancelling.

    Returns:
        A JSON-serializable dict conforming to ``CancellationResponse`` or ``ToolErrorResponse``.
    """
    try:
        request = CancellationRequest(reservation_id=reservation_id, reason=reason)
    except ValidationError as exc:
        return build_validation_error_response(
            error_code="INVALID_CANCELLATION_REQUEST",
            exc=exc,
            recovery_instructions=(
                "Ensure reservation_id matches format 'TP-XXXXXXXX' (uppercase alphanumeric) "
                "and include a brief cancellation reason, then retry cancel_confirmed_reservation."
            ),
        )

    ledger = get_booking_ledger()
    existing = ledger.get_reservation(request.reservation_id)
    if existing is None:
        return ToolErrorResponse(
            error_code="RESERVATION_NOT_FOUND",
            message=f"No reservation found with ID '{request.reservation_id}'.",
            recovery_instructions=(
                "Ask the traveler to verify their TripPilot reservation ID (format TP-XXXXXXXX) "
                "before retrying cancel_confirmed_reservation."
            ),
            retryable=True,
        ).model_dump()

    if existing["status"] == "cancelled":
        return ToolErrorResponse(
            error_code="RESERVATION_ALREADY_CANCELLED",
            message=f"Reservation '{request.reservation_id}' was already cancelled.",
            recovery_instructions="Inform the traveler that no further cancellation action is needed.",
            retryable=False,
        ).model_dump()

    tool_confirmation = getattr(tool_context, "tool_confirmation", None)
    if tool_confirmation is None:
        hint = (
            f"HUMAN APPROVAL REQUIRED: Confirm irreversible cancellation of reservation "
            f"{request.reservation_id} (original total ${existing['total_charged_usd']:,.2f} USD). "
            f"Reason: {request.reason}"
        )
        if tool_context is not None and hasattr(tool_context, "request_confirmation"):
            tool_context.request_confirmation(
                hint=hint,
                payload={
                    "action": "cancel_confirmed_reservation",
                    "reservation_id": request.reservation_id,
                    "original_total_usd": existing["total_charged_usd"],
                    "reason": request.reason,
                },
            )
        return CancellationResponse(
            status="pending_human_confirmation",
            reservation_id=request.reservation_id,
            refund_amount_usd=0.0,
            message=hint,
        ).model_dump()

    if not getattr(tool_confirmation, "confirmed", False):
        return CancellationResponse(
            status="declined_by_human",
            reservation_id=request.reservation_id,
            refund_amount_usd=0.0,
            message=f"Cancellation declined by traveler; reservation {request.reservation_id} remains active.",
        ).model_dump()

    ledger.cancel_reservation(request.reservation_id)
    refund = round(float(existing["total_charged_usd"]), 2)
    log_structured_event(
        logger,
        "reservation_cancelled",
        "Cancelled synthetic reservation after human approval.",
        reservation_id=request.reservation_id,
        refund_amount_usd=refund,
    )
    return CancellationResponse(
        status="cancelled",
        reservation_id=request.reservation_id,
        refund_amount_usd=refund,
        message=f"Reservation {request.reservation_id} has been cancelled. Simulated refund: ${refund:,.2f} USD.",
    ).model_dump()


def build_hitl_booking_tools() -> list[Any]:
    """Wrap high-stakes booking tools with ADK declarative confirmation gates."""
    from google.adk.tools import FunctionTool  # type: ignore[import-not-found]

    return [
        FunctionTool(
            func=reserve_travel_package_with_payment,
            require_confirmation=requires_booking_confirmation,
        ),
        FunctionTool(
            func=cancel_confirmed_reservation,
            require_confirmation=True,
        ),
    ]
