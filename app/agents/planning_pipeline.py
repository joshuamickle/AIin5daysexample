"""Sequential trip planning pipeline with Pro synthesis and LoopAgent self-evaluation."""

from __future__ import annotations

from collections.abc import AsyncGenerator
from typing import Any

from google.adk.agents import Agent, BaseAgent, LoopAgent, SequentialAgent
from google.adk.agents.invocation_context import InvocationContext
from google.adk.events import Event, EventActions
from google.genai import types as genai_types

from app.agents.research_agents import build_research_fanout
from app.observability.logging import get_logger, log_structured_event
from app.prompts import (
    ITINERARY_ARCHITECT_INSTRUCTION,
    ITINERARY_REVISER_INSTRUCTION,
    ITINERARY_SELF_EVAL_INSTRUCTION,
)
from app.routing.model_router import ModelRouter, TaskComplexity, get_model_router
from app.schemas import SelfEvalReport
from app.tools.budget_tools import calculate_trip_budget_breakdown

logger = get_logger("agents.planning_pipeline")


def _did_self_eval_pass(raw_report: Any) -> bool:
    """Safely inspect ``self_eval_report`` stored as dict, Pydantic model, or JSON string."""
    if raw_report is None:
        return False
    if isinstance(raw_report, SelfEvalReport):
        return bool(raw_report.passed)
    if isinstance(raw_report, dict):
        return bool(raw_report.get("passed", False))
    if isinstance(raw_report, str):
        try:
            parsed = SelfEvalReport.model_validate_json(raw_report)
            return bool(parsed.passed)
        except Exception:
            return False
    return bool(getattr(raw_report, "passed", False))


class EscalationChecker(BaseAgent):
    """Custom ``BaseAgent`` that exits the ``LoopAgent`` as soon as self-evaluation passes."""

    async def _run_async_impl(
        self, ctx: InvocationContext
    ) -> AsyncGenerator[Event, None]:
        raw_report = ctx.session.state.get("self_eval_report")
        passed = _did_self_eval_pass(raw_report)
        log_structured_event(
            logger,
            "self_eval_gate_checked",
            "Evaluated itinerary self-evaluation guardrail report.",
            passed=passed,
            session_id=ctx.session.id,
        )
        if passed:
            yield Event(author=self.name, actions=EventActions(escalate=True))
        else:
            yield Event(author=self.name)


def build_trip_planning_pipeline(router: ModelRouter | None = None) -> SequentialAgent:
    """Build the multi-stage ``SequentialAgent`` for end-to-end itinerary design.

    Pipeline stages:
    1. ``research_fanout`` (``ParallelAgent``, Flash): concurrent flights + hotels + guides/advisories.
    2. ``itinerary_architect_agent`` (``LlmAgent``, Pro): high-reasoning synthesis + budget calculation.
    3. ``itinerary_refinement_loop`` (``LoopAgent``, max 2 iterations):
       - ``itinerary_self_eval_agent`` (Flash + ``output_schema=SelfEvalReport``)
       - ``EscalationChecker`` (``BaseAgent`` exiting loop when ``passed=True``)
       - ``itinerary_reviser_agent`` (Pro) repairing any budget or preference defects
    """
    model_router = router or get_model_router()
    fast_model = model_router.select_for_task(TaskComplexity.SELF_EVALUATION).model_name
    reasoning_model = model_router.select_for_task(
        TaskComplexity.COMPLEX_SYNTHESIS
    ).model_name

    research_fanout = build_research_fanout(router=model_router)

    itinerary_architect_agent = Agent(
        name="itinerary_architect_agent",
        model=reasoning_model,
        description="High-reasoning architect synthesizing multi-day itineraries and itemized budgets.",
        instruction=ITINERARY_ARCHITECT_INSTRUCTION,
        generate_content_config=genai_types.GenerateContentConfig(temperature=0.3),
        tools=[calculate_trip_budget_breakdown],
        output_key="draft_itinerary",
    )

    # Note: output_schema disables tool calls on this agent by design in ADK.
    itinerary_self_eval_agent = Agent(
        name="itinerary_self_eval_agent",
        model=fast_model,
        description="Structured self-evaluation guardrail auditing itinerary budget, grounding, and preferences.",
        instruction=ITINERARY_SELF_EVAL_INSTRUCTION,
        generate_content_config=genai_types.GenerateContentConfig(temperature=0.0),
        output_schema=SelfEvalReport,
        output_key="self_eval_report",
    )

    escalation_checker = EscalationChecker(
        name="self_eval_escalation_checker",
        description="Exits the refinement loop immediately when SelfEvalReport.passed is True.",
    )

    itinerary_reviser_agent = Agent(
        name="itinerary_reviser_agent",
        model=reasoning_model,
        description="Revises the draft itinerary to address every defect flagged by self-evaluation.",
        instruction=ITINERARY_REVISER_INSTRUCTION,
        generate_content_config=genai_types.GenerateContentConfig(temperature=0.2),
        tools=[calculate_trip_budget_breakdown],
        output_key="draft_itinerary",
    )

    refinement_loop = LoopAgent(
        name="itinerary_refinement_loop",
        description="Self-evaluates and iteratively refines the draft itinerary until quality & budget pass.",
        sub_agents=[
            itinerary_self_eval_agent,
            escalation_checker,
            itinerary_reviser_agent,
        ],
        max_iterations=2,
    )

    return SequentialAgent(
        name="trip_planning_pipeline",
        description=(
            "Full end-to-end travel planning pipeline: parallel flight/hotel/guide research, "
            "Pro itinerary synthesis, and structured self-evaluation refinement loop."
        ),
        sub_agents=[
            research_fanout,
            itinerary_architect_agent,
            refinement_loop,
        ],
    )
