"""Root Coordinator agent routing traveler requests across planning, memory, and booking specialists."""

from __future__ import annotations

from typing import Any

from google.adk.agents import Agent
from google.adk.agents.callback_context import CallbackContext
from google.adk.tools.preload_memory_tool import PreloadMemoryTool
from google.genai import types as genai_types

from app.agents.booking_agent import build_booking_concierge_agent
from app.agents.planning_pipeline import build_trip_planning_pipeline
from app.prompts import COORDINATOR_INSTRUCTION
from app.routing.model_router import ModelRouter, TaskComplexity, get_model_router
from app.tools.destination_tools import check_travel_advisory_and_visa_rules
from app.tools.memory_tools import save_traveler_preference_profile


async def initialize_session_defaults(callback_context: CallbackContext) -> None:
    """Seed baseline session state keys so downstream prompt templates never KeyError."""
    state = callback_context.state
    defaults: dict[str, Any] = {
        "flight_options": "Not yet researched.",
        "hotel_options": "Not yet researched.",
        "destination_brief": "Not yet researched.",
        "draft_itinerary": "",
        "self_eval_report": {},
    }
    for key, value in defaults.items():
        if key not in state:
            state[key] = value
    if "user:traveler_profile" not in state:
        state["user:traveler_profile"] = "No saved traveler profile yet."
    return None


def build_trip_coordinator(router: ModelRouter | None = None) -> Agent:
    """Create the root ``trip_coordinator`` orchestrating specialist agents and memory tools."""
    model_router = router or get_model_router()
    fast_model = model_router.select_for_task(TaskComplexity.FAST_TRIAGE).model_name

    planning_pipeline = build_trip_planning_pipeline(router=model_router)
    booking_agent = build_booking_concierge_agent(router=model_router)

    return Agent(
        name="trip_coordinator",
        model=fast_model,
        description=(
            "Primary TripPilot Concierge coordinator routing trip planning, preference memory, "
            "travel advisories, and HITL-protected bookings."
        ),
        instruction=COORDINATOR_INSTRUCTION,
        generate_content_config=genai_types.GenerateContentConfig(temperature=0.2),
        tools=[
            PreloadMemoryTool(),
            save_traveler_preference_profile,
            check_travel_advisory_and_visa_rules,
        ],
        sub_agents=[
            planning_pipeline,
            booking_agent,
        ],
        before_agent_callback=initialize_session_defaults,
    )
