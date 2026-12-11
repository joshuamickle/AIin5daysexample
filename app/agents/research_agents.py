"""Parallel research fan-out agents (flights, boutique hotels, destination guides & advisories)."""

from __future__ import annotations

from google.adk.agents import Agent, ParallelAgent
from google.genai import types as genai_types

from app.prompts import (
    DESTINATION_RESEARCH_INSTRUCTION,
    FLIGHT_RESEARCH_INSTRUCTION,
    HOTEL_RESEARCH_INSTRUCTION,
)
from app.routing.model_router import ModelRouter, TaskComplexity, get_model_router
from app.tools.destination_tools import (
    check_travel_advisory_and_visa_rules,
    retrieve_curated_destination_guides,
)
from app.tools.flight_tools import search_roundtrip_flights
from app.tools.hotel_tools import search_boutique_hotels


def build_research_fanout(router: ModelRouter | None = None) -> ParallelAgent:
    """Create the ``ParallelAgent`` executing flight, hotel, and destination lookups concurrently.

    Each sub-agent writes to a distinct ``output_key`` to avoid state races across
    parallel branches. All three run on the low-latency Flash model tier.
    """
    model_router = router or get_model_router()
    fast_model = model_router.select_for_task(TaskComplexity.PARALLEL_RESEARCH).model_name

    flight_research_agent = Agent(
        name="flight_research_agent",
        model=fast_model,
        description="Searches synthetic roundtrip flights matching IATA route, dates, cabin, and budget.",
        instruction=FLIGHT_RESEARCH_INSTRUCTION,
        generate_content_config=genai_types.GenerateContentConfig(temperature=0.1),
        tools=[search_roundtrip_flights],
        output_key="flight_options",
    )

    hotel_research_agent = Agent(
        name="hotel_research_agent",
        model=fast_model,
        description="Searches synthetic boutique, eco, historic, and modern hotels with tax-inclusive pricing.",
        instruction=HOTEL_RESEARCH_INSTRUCTION,
        generate_content_config=genai_types.GenerateContentConfig(temperature=0.1),
        tools=[search_boutique_hotels],
        output_key="hotel_options",
    )

    destination_research_agent = Agent(
        name="destination_research_agent",
        model=fast_model,
        description="Retrieves curated destination guides from persistent vector storage and checks travel advisories.",
        instruction=DESTINATION_RESEARCH_INSTRUCTION,
        generate_content_config=genai_types.GenerateContentConfig(temperature=0.1),
        tools=[
            retrieve_curated_destination_guides,
            check_travel_advisory_and_visa_rules,
        ],
        output_key="destination_brief",
    )

    return ParallelAgent(
        name="research_fanout",
        description="Concurrently researches roundtrip flights, boutique hotels, curated guides, and travel advisories.",
        sub_agents=[
            flight_research_agent,
            hotel_research_agent,
            destination_research_agent,
        ],
    )
