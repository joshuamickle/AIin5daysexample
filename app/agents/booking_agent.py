"""Booking and cancellation specialist agent guarded by HITL confirmation hooks."""

from __future__ import annotations

from google.adk.agents import Agent
from google.genai import types as genai_types

from app.prompts import BOOKING_CONCIERGE_INSTRUCTION
from app.routing.model_router import ModelRouter, TaskComplexity, get_model_router
from app.tools.booking_tools import build_hitl_booking_tools


def build_booking_concierge_agent(router: ModelRouter | None = None) -> Agent:
    """Create the specialist ``LlmAgent`` handling HITL-gated bookings and cancellations."""
    model_router = router or get_model_router()
    fast_model = model_router.select_for_task(
        TaskComplexity.BOOKING_EXECUTION
    ).model_name

    return Agent(
        name="booking_concierge_agent",
        model=fast_model,
        description=(
            "Executes synthetic travel package bookings and reservation cancellations "
            "behind explicit Human-in-the-Loop (HITL) approval gates."
        ),
        instruction=BOOKING_CONCIERGE_INSTRUCTION,
        generate_content_config=genai_types.GenerateContentConfig(temperature=0.0),
        tools=build_hitl_booking_tools(),
    )
