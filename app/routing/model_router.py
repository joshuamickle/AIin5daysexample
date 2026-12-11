"""Strategic model routing for TripPilot Concierge.

Routes tasks to the most cost-effective and capable Gemini model tier:
- **Fast tier (``gemini-2.5-flash``):** intent triage, parallel flight/hotel/guide
  tool calling, booking execution, self-evaluation judging, and event compaction.
- **Reasoning tier (``gemini-2.5-pro``):** complex multi-day itinerary synthesis,
  budget trade-off optimization, and dynamic runtime escalation when a user
  submits a multi-city or deeply constrained planning prompt.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from app.config import AppSettings, load_settings
from app.observability.logging import get_logger, log_structured_event

logger = get_logger("routing.model_router")

COMPLEX_ESCALATION_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?i)\bmulti[- ]?city\b"),
    re.compile(r"(?i)\bcompare\b.*\b(cities|destinations|itineraries)\b"),
    re.compile(r"(?i)\boptimize\b.*\b(budget|route|layover|schedule)\b"),
    re.compile(r"(?i)\b(3|4|5)\s+(cities|countries)\b"),
)


class TaskComplexity(StrEnum):
    """Canonical agent task tiers used for static and dynamic model routing."""

    FAST_TRIAGE = "fast_triage"
    PARALLEL_RESEARCH = "parallel_research"
    COMPLEX_SYNTHESIS = "complex_synthesis"
    SELF_EVALUATION = "self_evaluation"
    BOOKING_EXECUTION = "booking_execution"
    HISTORY_COMPACTION = "history_compaction"


@dataclass(frozen=True)
class ModelRoutingDecision:
    """Auditable model selection decision."""

    model_name: str
    tier: str
    task_complexity: TaskComplexity
    rationale: str
    escalated: bool = False


class ModelRouter:
    """Determines optimal Gemini model tier statically by agent role and dynamically by prompt complexity."""

    def __init__(self, settings: AppSettings | None = None) -> None:
        self._settings = settings or load_settings()

    def select_for_task(self, task: TaskComplexity) -> ModelRoutingDecision:
        """Select the static model tier for a known specialist agent role."""
        if task == TaskComplexity.COMPLEX_SYNTHESIS:
            return ModelRoutingDecision(
                model_name=self._settings.models.reasoning_model,
                tier="reasoning",
                task_complexity=task,
                rationale="Multi-day constraint synthesis and budget optimization require Pro reasoning.",
            )
        if task == TaskComplexity.HISTORY_COMPACTION:
            return ModelRoutingDecision(
                model_name=self._settings.models.compaction_model,
                tier="fast",
                task_complexity=task,
                rationale="Sliding-window event summarization uses low-latency Flash.",
            )
        return ModelRoutingDecision(
            model_name=self._settings.models.fast_model,
            tier="fast",
            task_complexity=task,
            rationale=f"Task '{task.value}' is latency-sensitive and well-served by Flash.",
        )

    def evaluate_dynamic_escalation(
        self, *, agent_name: str, current_model: str, prompt_text: str
    ) -> ModelRoutingDecision:
        """Optionally escalate a coordinator turn to Pro for complex multi-city reasoning."""
        is_already_pro = current_model == self._settings.models.reasoning_model
        should_escalate = (
            agent_name == "trip_coordinator"
            and not is_already_pro
            and (
                len(prompt_text) >= 600
                or any(p.search(prompt_text) for p in COMPLEX_ESCALATION_PATTERNS)
            )
        )
        if should_escalate:
            return ModelRoutingDecision(
                model_name=self._settings.models.reasoning_model,
                tier="reasoning",
                task_complexity=TaskComplexity.COMPLEX_SYNTHESIS,
                rationale="Escalated to Pro due to multi-city or multi-constraint complexity heuristics.",
                escalated=True,
            )

        tier = "reasoning" if is_already_pro else "fast"
        return ModelRoutingDecision(
            model_name=current_model,
            tier=tier,
            task_complexity=(
                TaskComplexity.COMPLEX_SYNTHESIS
                if is_already_pro
                else TaskComplexity.FAST_TRIAGE
            ),
            rationale="Retained statically assigned agent model tier.",
            escalated=False,
        )


def _extract_latest_user_text(llm_request: Any) -> str:
    contents = getattr(llm_request, "contents", None) or []
    for content in reversed(contents):
        if getattr(content, "role", None) == "user":
            parts = getattr(content, "parts", None) or []
            return " ".join(p.text for p in parts if getattr(p, "text", None)).strip()
    return ""


try:
    from google.adk.plugins.base_plugin import BasePlugin  # type: ignore[import-not-found]

    class ModelRoutingPlugin(BasePlugin):
        """ADK plugin that logs strategic model routing and performs dynamic Pro escalation."""

        def __init__(self, router: ModelRouter | None = None) -> None:
            super().__init__(name="strategic_model_router")
            self.router = router or get_model_router()

        async def before_model_callback(
            self, *, callback_context: Any, llm_request: Any
        ) -> Any | None:
            agent_name = getattr(callback_context, "agent_name", "unknown_agent")
            current_model = str(getattr(llm_request, "model", "") or "")
            prompt_text = _extract_latest_user_text(llm_request)

            decision = self.router.evaluate_dynamic_escalation(
                agent_name=agent_name,
                current_model=current_model,
                prompt_text=prompt_text,
            )
            if decision.escalated and hasattr(llm_request, "model"):
                llm_request.model = decision.model_name

            if hasattr(callback_context, "state"):
                callback_context.state["temp:active_model_tier"] = decision.tier
                callback_context.state["temp:active_model_name"] = decision.model_name

            log_structured_event(
                logger,
                "model_routing_decision",
                "Resolved Gemini model tier for LLM invocation.",
                agent_name=agent_name,
                selected_model=decision.model_name,
                model_tier=decision.tier,
                escalated=decision.escalated,
                rationale=decision.rationale,
            )
            return None

except ImportError:  # pragma: no cover - allows stdlib-only unit testing of ModelRouter
    ModelRoutingPlugin = None  # type: ignore[assignment,misc]


_DEFAULT_ROUTER: ModelRouter | None = None


def get_model_router() -> ModelRouter:
    """Return the process-wide ``ModelRouter`` singleton."""
    global _DEFAULT_ROUTER
    if _DEFAULT_ROUTER is None:
        _DEFAULT_ROUTER = ModelRouter()
    return _DEFAULT_ROUTER
