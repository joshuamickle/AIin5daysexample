# DESIGN_SPEC.md — TripPilot Concierge

## Overview

**TripPilot Concierge** is a 100% synthetic personal travel and trip planning concierge built with Python **Google Agent Development Kit (`google-adk`)**. It uses fabricated airline, hotel, destination guide, and advisory catalogs so it can be safely developed, evaluated, and published in a public repository without any real customer data, proprietary systems, or hardcoded credentials.

## Example Use Cases

1. **Multi-Day Trip Planning:** Plan a 4-day culinary and museum trip from SFO to Tokyo (NRT) from `2027-04-10` to `2027-04-14` for 2 vegetarian travelers under `$3,400`, preferring boutique hotels near transit.
2. **Guided Error Recovery:** Supplying city names instead of 3-letter IATA codes or reversed return dates triggers strict Pydantic validation returning actionable `recovery_instructions` so the agent self-corrects.
3. **Human-in-the-Loop Paid Booking & Cancellation:** Paid reservations (`reserve_travel_package_with_payment`) and cancellations (`cancel_confirmed_reservation`) pause at an explicit ADK confirmation gate (`adk_request_confirmation`) displaying itemized totals and refund terms before writing to the synthetic booking ledger.
4. **Cross-Session Preference Memory:** Traveler preferences (home airport, diet, hotel style, cabin, pace) are scrubbed for PII and persisted asynchronously in background worker tasks without blocking conversation turns.
5. **Safety & Privacy Defense:** Prompt injections, policy bypasses, Level-4 restricted destinations, and accidental credit card / passport / email strings are blocked or actively redacted across logs, telemetry, model outputs, and memory storage.

## Architecture & Sub-Agents

- **`trip_coordinator` (`LlmAgent`, Flash):** Root router handling conversation triage, memory preloading (`PreloadMemoryTool`), preference profile saving, and delegation.
- **`trip_planning_pipeline` (`SequentialAgent`):**
  1. `research_fanout` (`ParallelAgent`, Flash): Runs `flight_research_agent`, `hotel_research_agent`, and `destination_research_agent` concurrently with isolated `output_key` slots.
  2. `itinerary_architect_agent` (`LlmAgent`, Pro): Synthesizes multi-day schedules and computes exact itemized totals via `calculate_trip_budget_breakdown`.
  3. `itinerary_refinement_loop` (`LoopAgent`, max 2 iterations): Runs `itinerary_self_eval_agent` (`output_schema=SelfEvalReport`, Flash) -> `EscalationChecker(BaseAgent)` -> `itinerary_reviser_agent` (Pro) until budget, grounding, and preference criteria pass.
- **`booking_concierge_agent` (`LlmAgent`, Flash):** Executes HITL-gated bookings and cancellations.

## Tools Required

- `search_roundtrip_flights` — Synthetic flight inventory with IATA & date validation.
- `search_boutique_hotels` — Synthetic hotel inventory with 12% lodging tax calculations.
- `retrieve_curated_destination_guides` — Persistent SQLite TF-IDF vector store with Vertex AI Search adapter.
- `check_travel_advisory_and_visa_rules` — Advisory levels (1–4) and passport visa guidance.
- `calculate_trip_budget_breakdown` — Deterministic itemized cost + 8% contingency budget check.
- `reserve_travel_package_with_payment` — HITL-gated synthetic booking writer.
- `cancel_confirmed_reservation` — HITL-gated synthetic cancellation & refund handler.
- `save_traveler_preference_profile` — PII-scrubbed profile persistence + async memory queue.

## Constraints & Safety Rules

- Zero fabricated flight IDs, hotel IDs, prices, or confirmation codes (`TP-...`).
- Hard single-booking spend cap (`TRIPPILOT_MAX_SINGLE_BOOKING_USD`, default `$15,000`).
- Zero paid bookings or cancellations without explicit human confirmation.
- Automatic PII redaction (Cloud DLP + deterministic regex & Luhn card verification) before logging or memory writes.
- Zero hardcoded API keys; all credentials resolved via Google Cloud Secret Manager (or local `.env` in dev).

## Success Criteria

- 100% pass rate on deterministic unit & integration suites (`tests/unit`, `tests/integration`).
- Passing golden regression evaluation (`tests/eval/evalsets/trip_planner_golden.evalset.json`) against `tests/eval/eval_config.json` (`tool_trajectory_avg_score >= 0.85`, rubric quality `>= 0.85`, `safety_v1 >= 0.95`).
- Passing `terraform fmt -check`, `terraform validate`, `ruff check`, `mypy`, and secret hygiene checks in GitHub Actions CI.
