"""Domain-specific travel tools with strict Pydantic schemas and guided error handling."""

from __future__ import annotations

__all__ = [
    "build_hitl_booking_tools",
    "calculate_trip_budget_breakdown",
    "cancel_confirmed_reservation",
    "check_travel_advisory_and_visa_rules",
    "requires_booking_confirmation",
    "reserve_travel_package_with_payment",
    "retrieve_curated_destination_guides",
    "save_traveler_preference_profile",
    "search_boutique_hotels",
    "search_roundtrip_flights",
]

_EXPORT_MAP = {
    "build_hitl_booking_tools": ("booking_tools", "build_hitl_booking_tools"),
    "cancel_confirmed_reservation": ("booking_tools", "cancel_confirmed_reservation"),
    "requires_booking_confirmation": ("booking_tools", "requires_booking_confirmation"),
    "reserve_travel_package_with_payment": (
        "booking_tools",
        "reserve_travel_package_with_payment",
    ),
    "calculate_trip_budget_breakdown": (
        "budget_tools",
        "calculate_trip_budget_breakdown",
    ),
    "check_travel_advisory_and_visa_rules": (
        "destination_tools",
        "check_travel_advisory_and_visa_rules",
    ),
    "retrieve_curated_destination_guides": (
        "destination_tools",
        "retrieve_curated_destination_guides",
    ),
    "search_roundtrip_flights": ("flight_tools", "search_roundtrip_flights"),
    "search_boutique_hotels": ("hotel_tools", "search_boutique_hotels"),
    "save_traveler_preference_profile": (
        "memory_tools",
        "save_traveler_preference_profile",
    ),
}


def __getattr__(name: str):
    if name in _EXPORT_MAP:
        import importlib

        mod_name, attr_name = _EXPORT_MAP[name]
        module = importlib.import_module(f".{mod_name}", __name__)
        return getattr(module, attr_name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
