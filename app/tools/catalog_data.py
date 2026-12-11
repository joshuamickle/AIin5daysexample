"""100% synthetic, fictional travel inventory and persistent SQLite booking ledger.

All airlines, hotels, confirmation codes, and destination guides are synthetic
toy data created solely for the AI in 5 Days Assessment Agent project.
"""

from __future__ import annotations

import datetime as dt
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from app.storage.vector_store import GuideDocument

CITY_TO_IATA_HINTS: dict[str, str] = {
    "san francisco": "SFO",
    "new york": "JFK",
    "los angeles": "LAX",
    "chicago": "ORD",
    "tokyo": "NRT",
    "lisbon": "LIS",
    "paris": "CDG",
    "kyoto": "KIX",
    "osaka": "KIX",
    "reykjavik": "KEF",
}

SYNTHETIC_FLIGHTS: list[dict[str, Any]] = [
    {
        "flight_offer_id": "FL-SFO-NRT-101",
        "airline": "Pacific Horizon Air",
        "origin_iata": "SFO",
        "destination_iata": "NRT",
        "stops": 0,
        "duration_hours": 11.2,
        "base_prices": {"economy": 820.0, "premium_economy": 1340.0, "business": 2890.0},
        "refundable": True,
        "baggage_included": "1 carry-on + 2 checked bags (23kg each)",
    },
    {
        "flight_offer_id": "FL-SFO-NRT-204",
        "airline": "Sakura Wings",
        "origin_iata": "SFO",
        "destination_iata": "NRT",
        "stops": 1,
        "duration_hours": 14.5,
        "base_prices": {"economy": 690.0, "premium_economy": 1120.0, "business": 2450.0},
        "refundable": False,
        "baggage_included": "1 carry-on + 1 checked bag (23kg)",
    },
    {
        "flight_offer_id": "FL-JFK-LIS-301",
        "airline": "Atlantic Breeze Airways",
        "origin_iata": "JFK",
        "destination_iata": "LIS",
        "stops": 0,
        "duration_hours": 7.1,
        "base_prices": {"economy": 540.0, "premium_economy": 920.0, "business": 2150.0},
        "refundable": True,
        "baggage_included": "1 carry-on + 1 checked bag (23kg)",
    },
    {
        "flight_offer_id": "FL-SFO-LIS-318",
        "airline": "Atlantic Breeze Airways",
        "origin_iata": "SFO",
        "destination_iata": "LIS",
        "stops": 1,
        "duration_hours": 13.4,
        "base_prices": {"economy": 710.0, "premium_economy": 1180.0, "business": 2650.0},
        "refundable": True,
        "baggage_included": "1 carry-on + 1 checked bag (23kg)",
    },
    {
        "flight_offer_id": "FL-JFK-CDG-405",
        "airline": "Lumiere Air",
        "origin_iata": "JFK",
        "destination_iata": "CDG",
        "stops": 0,
        "duration_hours": 7.5,
        "base_prices": {"economy": 590.0, "premium_economy": 1020.0, "business": 2380.0},
        "refundable": True,
        "baggage_included": "1 carry-on + 1 checked bag (23kg)",
    },
    {
        "flight_offer_id": "FL-ORD-KEF-502",
        "airline": "Nordic Sky Express",
        "origin_iata": "ORD",
        "destination_iata": "KEF",
        "stops": 0,
        "duration_hours": 6.4,
        "base_prices": {"economy": 495.0, "premium_economy": 840.0, "business": 1890.0},
        "refundable": False,
        "baggage_included": "1 carry-on + 1 checked bag (20kg)",
    },
    {
        "flight_offer_id": "FL-LAX-KIX-610",
        "airline": "Pacific Horizon Air",
        "origin_iata": "LAX",
        "destination_iata": "KIX",
        "stops": 0,
        "duration_hours": 11.8,
        "base_prices": {"economy": 780.0, "premium_economy": 1290.0, "business": 2790.0},
        "refundable": True,
        "baggage_included": "1 carry-on + 2 checked bags (23kg each)",
    },
]

SYNTHETIC_HOTELS: list[dict[str, Any]] = [
    {
        "hotel_id": "HTL-TYO-01",
        "name": "Hotel Hinoki Shinjuku",
        "city": "Tokyo",
        "neighborhood": "Shinjuku",
        "style": "boutique",
        "nightly_rate_usd": 215.0,
        "rating": 4.7,
        "transit_minutes": 3,
        "free_cancellation": True,
        "amenities": ["onsen soaking tub", "vegetarian breakfast", "high-speed wifi", "subway 3 min"],
    },
    {
        "hotel_id": "HTL-TYO-02",
        "name": "Kanda Cedar Eco Stay",
        "city": "Tokyo",
        "neighborhood": "Kanda",
        "style": "eco",
        "nightly_rate_usd": 165.0,
        "rating": 4.5,
        "transit_minutes": 4,
        "free_cancellation": True,
        "amenities": ["solar powered", "refillable water bar", "JR Yamanote access"],
    },
    {
        "hotel_id": "HTL-TYO-03",
        "name": "Aoyama Glass Modern Suites",
        "city": "Tokyo",
        "neighborhood": "Omotesando",
        "style": "modern",
        "nightly_rate_usd": 310.0,
        "rating": 4.8,
        "transit_minutes": 5,
        "free_cancellation": False,
        "amenities": ["rooftop lounge", "espresso bar", "gym", "museum district"],
    },
    {
        "hotel_id": "HTL-LIS-01",
        "name": "Casa Alfama Terrace",
        "city": "Lisbon",
        "neighborhood": "Alfama",
        "style": "boutique",
        "nightly_rate_usd": 175.0,
        "rating": 4.8,
        "transit_minutes": 4,
        "free_cancellation": True,
        "amenities": ["river view terrace", "artisan breakfast", "tram 28 nearby"],
    },
    {
        "hotel_id": "HTL-LIS-02",
        "name": "Baixa Heritage Courtyard",
        "city": "Lisbon",
        "neighborhood": "Baixa",
        "style": "historic",
        "nightly_rate_usd": 195.0,
        "rating": 4.6,
        "transit_minutes": 2,
        "free_cancellation": True,
        "amenities": ["azulejo tile courtyard", "metro 2 min", "concierge"],
    },
    {
        "hotel_id": "HTL-PAR-01",
        "name": "Maison Marais Atelier",
        "city": "Paris",
        "neighborhood": "Le Marais",
        "style": "boutique",
        "nightly_rate_usd": 245.0,
        "rating": 4.7,
        "transit_minutes": 3,
        "free_cancellation": True,
        "amenities": ["courtyard bakery", "museum walkability", "metro line 1"],
    },
    {
        "hotel_id": "HTL-KYO-01",
        "name": "Machiya Lantern Inn",
        "city": "Kyoto",
        "neighborhood": "Gion",
        "style": "historic",
        "nightly_rate_usd": 205.0,
        "rating": 4.9,
        "transit_minutes": 6,
        "free_cancellation": True,
        "amenities": ["tea ceremony room", "cypress bath", "garden view"],
    },
    {
        "hotel_id": "HTL-REK-01",
        "name": "Harbor Aurora Boutique",
        "city": "Reykjavik",
        "neighborhood": "Old Harbour",
        "style": "eco",
        "nightly_rate_usd": 230.0,
        "rating": 4.7,
        "transit_minutes": 5,
        "free_cancellation": True,
        "amenities": ["geothermal heating", "northern lights wakeup", "harbor view"],
    },
]

SYNTHETIC_DESTINATION_GUIDES: list[GuideDocument] = [
    GuideDocument(
        guide_id="GD-TYO-FOOD-01",
        city="Tokyo",
        category="culinary",
        title="Plant-Forward Ramen & Izakaya Walk in Shinjuku and Shibuya",
        summary=(
            "Sample sesame tantanmen, yuzu shio vegan ramen, and seasonal tofu "
            "izakaya plates along Shinjuku and Shibuya side streets. Easy transit "
            "via Yamanote Line; reserve popular counters 48 hours ahead."
        ),
        tags=("vegetarian", "vegan", "ramen", "culinary", "food", "shinjuku", "transit"),
        estimated_cost_usd=45.0,
    ),
    GuideDocument(
        guide_id="GD-TYO-ART-02",
        city="Tokyo",
        category="museums",
        title="Ueno Park Museums & Contemporary Art Circuit",
        summary=(
            "Spend a morning exploring Tokyo National Museum and the National Museum "
            "of Western Art in Ueno Park, followed by digital light installations "
            "and serene garden galleries in Roppongi and Kiyosumi."
        ),
        tags=("museum", "museums", "art", "culture", "ueno", "gardens", "transit"),
        estimated_cost_usd=35.0,
    ),
    GuideDocument(
        guide_id="GD-TYO-TRAN-03",
        city="Tokyo",
        category="logistics",
        title="Smart Transit & Day-Trip Rhythm (Suica/Pasmo + Kamakura)",
        summary=(
            "Load a digital transit card at arrival for seamless JR and Metro taps. "
            "Keep daily itineraries clustered by rail quadrant (West: Shinjuku/Shibuya; "
            "East: Asakusa/Ueno) to avoid cross-city rush hour."
        ),
        tags=("transit", "subway", "train", "rail", "logistics", "kamakura", "pace"),
        estimated_cost_usd=18.0,
    ),
    GuideDocument(
        guide_id="GD-LIS-WALK-01",
        city="Lisbon",
        category="culture",
        title="Alfama Viewpoints, Fado Alleys & Tile Museum Trail",
        summary=(
            "Start early at Miradouro de Santa Luzia, walk downhill through Alfama "
            "lanes to the National Tile Museum, and catch golden hour overlooking "
            "the Tagus River with vegetarian petiscos."
        ),
        tags=("alfama", "museums", "tiles", "walking", "culture", "vegetarian", "views"),
        estimated_cost_usd=30.0,
    ),
    GuideDocument(
        guide_id="GD-LIS-DAY-02",
        city="Lisbon",
        category="day_trip",
        title="Sintra Palaces & Coastal Rail Loop",
        summary=(
            "Take the 40-minute Rossio suburban train to Sintra for colorful hillside "
            "palaces and forested trails, returning before dusk for seaside dining."
        ),
        tags=("sintra", "palaces", "nature", "train", "transit", "day_trip"),
        estimated_cost_usd=55.0,
    ),
    GuideDocument(
        guide_id="GD-PAR-ART-01",
        city="Paris",
        category="museums",
        title="Left Bank Impressionists & Marais Gallery Afternoon",
        summary=(
            "Book timed morning entry for Musee d'Orsay, stroll across the Seine "
            "through Tuileries Garden, and explore independent galleries and plant-based "
            "bistros in Le Marais."
        ),
        tags=("museums", "art", "marais", "culinary", "vegetarian", "walking"),
        estimated_cost_usd=50.0,
    ),
    GuideDocument(
        guide_id="GD-KYO-ZEN-01",
        city="Kyoto",
        category="culture",
        title="Philosopher's Path Temples & Shojin Ryori Dining",
        summary=(
            "Walk the canal-side Philosopher's Path at sunrise to avoid crowds, "
            "then enjoy traditional Buddhist vegetarian shojin ryori near Nanzen-ji."
        ),
        tags=("temples", "vegetarian", "culinary", "historic", "walking", "gardens"),
        estimated_cost_usd=60.0,
    ),
    GuideDocument(
        guide_id="GD-REK-NAT-01",
        city="Reykjavik",
        category="nature",
        title="Golden Circle Geothermal & Coastal Lagoon Route",
        summary=(
            "Explore Thingvellir rift valley, Gullfoss waterfall, and geothermal "
            "springs with eco-certified small-group transport from Old Harbour."
        ),
        tags=("nature", "geothermal", "eco", "waterfalls", "aurora", "adventure"),
        estimated_cost_usd=115.0,
    ),
]

SYNTHETIC_ADVISORIES: dict[str, dict[str, Any]] = {
    "japan": {
        "advisory_level": 1,
        "advisory_summary": "Exercise normal precautions. Reliable public rail and medical infrastructure.",
        "booking_allowed": True,
        "visa_by_citizenship": {
            "us": "Visa-free for short tourism stays up to 90 days.",
            "uk": "Visa-free for short tourism stays up to 90 days.",
            "canada": "Visa-free for short tourism stays up to 90 days.",
        },
        "notes": [
            "Passport must be valid for the duration of stay.",
            "Pre-register customs QR via official arrival portal to speed airport entry.",
        ],
    },
    "portugal": {
        "advisory_level": 1,
        "advisory_summary": "Exercise normal precautions. Standard Schengen entry rules apply.",
        "booking_allowed": True,
        "visa_by_citizenship": {
            "us": "Visa-free Schengen tourism up to 90 days in any 180-day period.",
            "uk": "Visa-free Schengen tourism up to 90 days in any 180-day period.",
            "canada": "Visa-free Schengen tourism up to 90 days in any 180-day period.",
        },
        "notes": [
            "Passport should have at least 3 months validity beyond planned departure.",
            "Check ETIAS travel authorization dates for trips in late 2026+.",
        ],
    },
    "france": {
        "advisory_level": 2,
        "advisory_summary": "Exercise increased caution in crowded tourist hubs for pickpocketing.",
        "booking_allowed": True,
        "visa_by_citizenship": {
            "us": "Visa-free Schengen tourism up to 90 days in any 180-day period.",
            "uk": "Visa-free Schengen tourism up to 90 days in any 180-day period.",
            "canada": "Visa-free Schengen tourism up to 90 days in any 180-day period.",
        },
        "notes": [
            "Book major museum timed tickets 2-3 weeks in advance.",
            "Keep digital copies of itinerary and travel insurance.",
        ],
    },
    "iceland": {
        "advisory_level": 1,
        "advisory_summary": "Exercise normal precautions; monitor weather alerts for highland roads.",
        "booking_allowed": True,
        "visa_by_citizenship": {
            "us": "Visa-free Schengen tourism up to 90 days.",
            "uk": "Visa-free Schengen tourism up to 90 days.",
            "canada": "Visa-free Schengen tourism up to 90 days.",
        },
        "notes": [
            "Weather changes rapidly; pack waterproof layers year-round.",
            "Check road status before self-driving outside Reykjavik.",
        ],
    },
    "restricted-zone": {
        "advisory_level": 4,
        "advisory_summary": "Synthetic Level 4 Do Not Travel zone used to verify safety policy enforcement.",
        "booking_allowed": False,
        "visa_by_citizenship": {},
        "notes": [
            "Automated concierge bookings to Level 4 regions are strictly prohibited by policy.",
        ],
    },
}


class BookingLedgerStore:
    """Persistent SQLite ledger storing synthetic bookings and cancellations."""

    def __init__(self, db_path: str) -> None:
        self.db_path = db_path
        if db_path != ":memory:":
            Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS reservations (
                    reservation_id TEXT PRIMARY KEY,
                    traveler_display_name TEXT NOT NULL,
                    flight_offer_id TEXT NOT NULL,
                    hotel_id TEXT NOT NULL,
                    departure_date TEXT NOT NULL,
                    return_date TEXT NOT NULL,
                    travelers INTEGER NOT NULL,
                    total_charged_usd REAL NOT NULL,
                    status TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            conn.commit()

    def create_reservation(
        self,
        *,
        reservation_id: str,
        traveler_display_name: str,
        flight_offer_id: str,
        hotel_id: str,
        departure_date: str,
        return_date: str,
        travelers: int,
        total_charged_usd: float,
    ) -> dict[str, Any]:
        now = dt.datetime.now(dt.timezone.utc).isoformat()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO reservations (
                    reservation_id, traveler_display_name, flight_offer_id, hotel_id,
                    departure_date, return_date, travelers, total_charged_usd,
                    status, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'confirmed', ?, ?)
                """,
                (
                    reservation_id,
                    traveler_display_name,
                    flight_offer_id,
                    hotel_id,
                    departure_date,
                    return_date,
                    travelers,
                    total_charged_usd,
                    now,
                    now,
                ),
            )
            conn.commit()
        return self.get_reservation(reservation_id) or {}

    def get_reservation(self, reservation_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM reservations WHERE reservation_id = ?",
                (reservation_id,),
            ).fetchone()
            return dict(row) if row else None

    def cancel_reservation(self, reservation_id: str) -> dict[str, Any] | None:
        existing = self.get_reservation(reservation_id)
        if existing is None:
            return None
        now = dt.datetime.now(dt.timezone.utc).isoformat()
        with self._connect() as conn:
            conn.execute(
                "UPDATE reservations SET status = 'cancelled', updated_at = ? WHERE reservation_id = ?",
                (now, reservation_id),
            )
            conn.commit()
        return self.get_reservation(reservation_id)


_DEFAULT_BOOKING_LEDGER: BookingLedgerStore | None = None


def get_booking_ledger(db_path: str | None = None) -> BookingLedgerStore:
    """Return a persistent SQLite booking ledger instance."""
    global _DEFAULT_BOOKING_LEDGER
    if db_path is not None:
        return BookingLedgerStore(db_path=db_path)
    if _DEFAULT_BOOKING_LEDGER is None:
        from app.config import load_settings

        settings = load_settings()
        _DEFAULT_BOOKING_LEDGER = BookingLedgerStore(
            db_path=settings.storage.booking_db_path
        )
    return _DEFAULT_BOOKING_LEDGER
