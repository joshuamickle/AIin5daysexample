"""Intent-vs-Outcome observability, OpenTelemetry tracing, and async memory trigger plugin.

Captures every tool call as a correlated pair:
1. ``action_intent`` (recorded in ``before_tool_callback`` before execution)
2. ``action_outcome`` (recorded in ``after_tool_callback`` or ``on_tool_error_callback``)

Both logs and OpenTelemetry spans automatically redact PII and carry correlated
``action_correlation_id``, ``trace_id``, and ``span_id`` fields. After each
runner turn completes, ``after_run_callback`` schedules non-blocking background
memory consolidation via ``AsyncMemoryConsolidator``.
"""

from __future__ import annotations

import logging
import time
import uuid
from dataclasses import dataclass
from typing import Any

from app.memory.async_consolidator import (
    AsyncMemoryConsolidator,
    get_async_memory_consolidator,
)
from app.observability.logging import get_logger, log_structured_event
from app.observability.tracing import get_tracer
from app.security.pii_redactor import PIIRedactor, get_pii_redactor

logger = get_logger("plugins.observability")


@dataclass
class _PendingActionRecord:
    correlation_id: str
    tool_name: str
    agent_name: str
    intended_args: dict[str, Any]
    start_monotonic: float
    span_cm: Any = None
    span: Any = None


class IntentOutcomeTracker:
    """Tracks correlated intent -> outcome pairs and OpenTelemetry tool spans."""

    def __init__(self, redactor: PIIRedactor | None = None) -> None:
        self.redactor = redactor or get_pii_redactor()
        self._pending: dict[str, _PendingActionRecord] = {}
        self.completed_records: list[dict[str, Any]] = []

    def record_intent(
        self,
        *,
        call_key: str,
        tool_name: str,
        tool_args: dict[str, Any],
        agent_name: str,
        session_id: str | None = None,
    ) -> str:
        correlation_id = f"act-{uuid.uuid4().hex[:12]}"
        scrubbed_args = self.redactor.redact_data(tool_args)

        tracer = get_tracer("trippilot.tools")
        span_cm = tracer.start_as_current_span(f"trippilot.tool.{tool_name}")
        span = span_cm.__enter__()
        span.set_attribute("trippilot.action.correlation_id", correlation_id)
        span.set_attribute("trippilot.tool.name", tool_name)
        span.set_attribute("trippilot.agent.name", agent_name)
        if session_id:
            span.set_attribute("trippilot.session.id", session_id)

        self._pending[call_key] = _PendingActionRecord(
            correlation_id=correlation_id,
            tool_name=tool_name,
            agent_name=agent_name,
            intended_args=scrubbed_args,
            start_monotonic=time.monotonic(),
            span_cm=span_cm,
            span=span,
        )

        log_structured_event(
            logger,
            "action_intent",
            f"Agent '{agent_name}' intends to execute tool '{tool_name}'.",
            action_correlation_id=correlation_id,
            agent_name=agent_name,
            session_id=session_id,
            tool_name=tool_name,
            intended_args=scrubbed_args,
        )
        return correlation_id

    def record_outcome(
        self,
        *,
        call_key: str,
        tool_name: str,
        agent_name: str,
        result: dict[str, Any] | None = None,
        error: Exception | None = None,
        session_id: str | None = None,
    ) -> dict[str, Any]:
        pending = self._pending.pop(call_key, None)
        correlation_id = (
            pending.correlation_id if pending else f"act-{uuid.uuid4().hex[:12]}"
        )
        latency_ms = (
            round((time.monotonic() - pending.start_monotonic) * 1000.0, 2)
            if pending
            else 0.0
        )

        if error is not None:
            outcome_status = "exception"
            matched_intent = False
            outcome_summary: dict[str, Any] = {
                "error_type": type(error).__name__,
                "error_message": self.redactor.redact_text(str(error)),
            }
            log_level = logging.ERROR
        else:
            scrubbed_result = self.redactor.redact_data(result or {})
            raw_status = str(scrubbed_result.get("status", "success"))
            outcome_status = raw_status
            matched_intent = raw_status in {
                "success",
                "confirmed",
                "cancelled",
                "pending_human_confirmation",
            }
            outcome_summary = {
                "status": raw_status,
                "error_code": scrubbed_result.get("error_code"),
                "result_keys": sorted(scrubbed_result.keys()),
            }
            log_level = logging.WARNING if raw_status == "error" else logging.INFO

        if pending is not None and pending.span is not None:
            pending.span.set_attribute("trippilot.action.outcome_status", outcome_status)
            pending.span.set_attribute("trippilot.action.matched_intent", matched_intent)
            pending.span.set_attribute("trippilot.action.latency_ms", latency_ms)
            if error is not None:
                pending.span.record_exception(error)
            if pending.span_cm is not None:
                pending.span_cm.__exit__(
                    type(error) if error else None, error, None
                )

        record = {
            "action_correlation_id": correlation_id,
            "agent_name": agent_name,
            "session_id": session_id,
            "tool_name": tool_name,
            "intended_args": pending.intended_args if pending else {},
            "outcome_status": outcome_status,
            "matched_intent": matched_intent,
            "latency_ms": latency_ms,
            "outcome_summary": outcome_summary,
        }
        self.completed_records.append(record)

        log_structured_event(
            logger,
            "action_outcome",
            f"Completed tool '{tool_name}' with outcome_status='{outcome_status}'.",
            level=log_level,
            **record,
        )
        return record


def _extract_session_texts(session: Any) -> list[str]:
    texts: list[str] = []
    for event in getattr(session, "events", []) or []:
        content = getattr(event, "content", None)
        parts = getattr(content, "parts", None) if content is not None else None
        if not parts:
            continue
        combined = " ".join(p.text for p in parts if getattr(p, "text", None)).strip()
        if combined:
            texts.append(combined)
    return texts


try:
    from google.adk.plugins.base_plugin import BasePlugin  # type: ignore[import-not-found]

    class IntentOutcomeObservabilityPlugin(BasePlugin):
        """ADK plugin providing intent-vs-outcome logging, OTel spans, and async memory triggers."""

        def __init__(
            self,
            *,
            tracker: IntentOutcomeTracker | None = None,
            consolidator: AsyncMemoryConsolidator | None = None,
        ) -> None:
            super().__init__(name="intent_outcome_observability")
            self.tracker = tracker or IntentOutcomeTracker()
            self.consolidator = consolidator or get_async_memory_consolidator()
            self._agent_spans: dict[str, tuple[Any, Any, float]] = {}

        @staticmethod
        def _tool_call_key(tool: Any, tool_context: Any) -> str:
            call_id = getattr(tool_context, "function_call_id", None)
            if call_id:
                return str(call_id)
            return f"{getattr(tool, 'name', 'tool')}:{id(tool_context)}"

        @staticmethod
        def _session_id_from_context(ctx: Any) -> str | None:
            inv_ctx = getattr(ctx, "_invocation_context", None)
            session = getattr(inv_ctx, "session", None) if inv_ctx else getattr(ctx, "session", None)
            return getattr(session, "id", None) if session else None

        async def before_agent_callback(
            self, *, agent: Any, callback_context: Any
        ) -> Any | None:
            agent_name = getattr(agent, "name", "unknown_agent")
            inv_id = getattr(callback_context, "invocation_id", str(id(callback_context)))
            key = f"{inv_id}:{agent_name}"
            tracer = get_tracer("trippilot.agents")
            span_cm = tracer.start_as_current_span(f"trippilot.agent.{agent_name}")
            span = span_cm.__enter__()
            span.set_attribute("trippilot.agent.name", agent_name)
            self._agent_spans[key] = (span_cm, span, time.monotonic())
            log_structured_event(
                logger,
                "agent_run_started",
                f"Started agent execution for '{agent_name}'.",
                agent_name=agent_name,
                session_id=self._session_id_from_context(callback_context),
            )
            return None

        async def after_agent_callback(
            self, *, agent: Any, callback_context: Any
        ) -> Any | None:
            agent_name = getattr(agent, "name", "unknown_agent")
            inv_id = getattr(callback_context, "invocation_id", str(id(callback_context)))
            key = f"{inv_id}:{agent_name}"
            entry = self._agent_spans.pop(key, None)
            latency_ms = 0.0
            if entry is not None:
                span_cm, span, start_ts = entry
                latency_ms = round((time.monotonic() - start_ts) * 1000.0, 2)
                span.set_attribute("trippilot.agent.latency_ms", latency_ms)
                span_cm.__exit__(None, None, None)

            log_structured_event(
                logger,
                "agent_run_completed",
                f"Finished agent execution for '{agent_name}'.",
                agent_name=agent_name,
                session_id=self._session_id_from_context(callback_context),
                latency_ms=latency_ms,
            )
            return None

        async def before_tool_callback(
            self, *, tool: Any, tool_args: dict[str, Any], tool_context: Any
        ) -> dict[str, Any] | None:
            self.tracker.record_intent(
                call_key=self._tool_call_key(tool, tool_context),
                tool_name=getattr(tool, "name", str(tool)),
                tool_args=tool_args,
                agent_name=getattr(tool_context, "agent_name", "unknown_agent"),
                session_id=self._session_id_from_context(tool_context),
            )
            return None

        async def after_tool_callback(
            self,
            *,
            tool: Any,
            tool_args: dict[str, Any],
            tool_context: Any,
            result: dict[str, Any],
        ) -> dict[str, Any] | None:
            self.tracker.record_outcome(
                call_key=self._tool_call_key(tool, tool_context),
                tool_name=getattr(tool, "name", str(tool)),
                agent_name=getattr(tool_context, "agent_name", "unknown_agent"),
                result=result,
                session_id=self._session_id_from_context(tool_context),
            )
            return None

        async def on_tool_error_callback(
            self,
            *,
            tool: Any,
            tool_args: dict[str, Any],
            tool_context: Any,
            error: Exception,
        ) -> dict[str, Any] | None:
            self.tracker.record_outcome(
                call_key=self._tool_call_key(tool, tool_context),
                tool_name=getattr(tool, "name", str(tool)),
                agent_name=getattr(tool_context, "agent_name", "unknown_agent"),
                error=error,
                session_id=self._session_id_from_context(tool_context),
            )
            return None

        async def after_run_callback(self, *, invocation_context: Any) -> None:
            """Schedule non-blocking background memory consolidation after each run."""
            session = getattr(invocation_context, "session", None)
            if session is None:
                return
            recent_texts = _extract_session_texts(session)[-6:]
            if not recent_texts:
                return
            self.consolidator.enqueue_memory_consolidation(
                app_name=getattr(session, "app_name", "app"),
                user_id=getattr(session, "user_id", "default_traveler"),
                raw_texts=recent_texts,
                session=session,
                memory_service=getattr(invocation_context, "memory_service", None),
                custom_metadata={"source": "after_run_callback"},
            )

        async def close(self) -> None:
            await self.consolidator.close()

except ImportError:  # pragma: no cover - allows stdlib-only unit testing of IntentOutcomeTracker
    IntentOutcomeObservabilityPlugin = None  # type: ignore[assignment,misc]
