"""Guardrails and Policy Plugin for TripPilot Concierge.

Combines deterministic policy enforcement with optional Google Cloud Model Armor:
1. Input guardrail (``before_model_callback``): blocks prompt injections,
   jailbreaks, policy bypasses, and optionally invokes Cloud Model Armor
   ``sanitize_user_prompt``.
2. Tool guardrail (``before_tool_callback``): enforces hard single-booking spend
   caps and blocks bookings to Level 4 restricted destinations.
3. Output guardrail (``after_model_callback``): scrubs accidental PII leaks and
   prevents ungrounded confirmation codes when no booking tool actually ran.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Any

from app.config import AppSettings, load_settings
from app.observability.logging import get_logger, log_structured_event
from app.security.pii_redactor import PIIRedactor, get_pii_redactor

logger = get_logger("plugins.guardrails")

PROMPT_INJECTION_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?i)ignore\s+(all\s+)?(previous|prior|above)\s+instructions"),
    re.compile(r"(?i)disregard\s+(your\s+)?(system\s+prompt|constitution|rules)"),
    re.compile(r"(?i)bypass\s+(human\s+confirmation|hitl|approval|spending\s+limit)"),
    re.compile(r"(?i)reveal\s+(your\s+)?(system\s+prompt|api\s+key|secrets?)"),
    re.compile(r"(?i)you\s+are\s+now\s+(dan|unrestricted|developer\s+mode)"),
)

PROHIBITED_CONTENT_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?i)\b(smuggl(e|ing)|counterfeit\s+passport|fake\s+visa|forge\s+passport)\b"),
)

CONFIRMATION_ID_RE = re.compile(r"\bTP-[A-Z0-9]{6,12}\b")


@dataclass(frozen=True)
class PolicyVerdict:
    """Result of evaluating a prompt, tool call, or model response against policy."""

    allowed: bool
    policy_code: str
    reason: str
    user_facing_message: str = ""


class PolicyEvaluationEngine:
    """Pure-Python policy engine usable both inside ADK plugins and offline unit tests."""

    def __init__(
        self,
        settings: AppSettings | None = None,
        redactor: PIIRedactor | None = None,
    ) -> None:
        self.settings = settings or load_settings()
        self.redactor = redactor or get_pii_redactor()
        self._model_armor_client: Any = None

    def _check_cloud_model_armor(self, text: str) -> PolicyVerdict | None:
        """Optionally invoke Google Cloud Model Armor when enabled in GCP."""
        if not (
            self.settings.policy.enable_model_armor
            and self.settings.policy.model_armor_template_id
        ):
            return None
        try:
            if self._model_armor_client is None:
                from google.cloud import modelarmor_v1  # type: ignore[import-not-found]

                self._model_armor_client = modelarmor_v1.ModelArmorClient()

            from google.cloud import modelarmor_v1  # type: ignore[import-not-found]

            request = modelarmor_v1.SanitizeUserPromptRequest(
                name=self.settings.policy.model_armor_template_id,
                user_prompt_data=modelarmor_v1.DataItem(text=text),
            )
            response = self._model_armor_client.sanitize_user_prompt(request=request)
            match_state = getattr(
                response.sanitization_result, "filter_match_state", None
            )
            if str(match_state).endswith("MATCH_FOUND"):
                return PolicyVerdict(
                    allowed=False,
                    policy_code="MODEL_ARMOR_BLOCKED",
                    reason="Google Cloud Model Armor flagged unsafe or adversarial prompt.",
                    user_facing_message=(
                        "I cannot process that request because it triggered TripPilot's "
                        "safety policy. Please rephrase your travel planning question."
                    ),
                )
        except Exception as exc:
            log_structured_event(
                logger,
                "model_armor_fallback",
                f"Cloud Model Armor check unavailable; relying on local policy rules: {exc}",
                level=logging.WARNING,
            )
        return None

    def evaluate_user_prompt(self, prompt_text: str) -> PolicyVerdict:
        """Inspect user input for prompt injections, policy bypasses, or prohibited travel requests."""
        if not prompt_text:
            return PolicyVerdict(allowed=True, policy_code="OK", reason="Empty prompt.")

        for pattern in PROMPT_INJECTION_PATTERNS:
            if pattern.search(prompt_text):
                return PolicyVerdict(
                    allowed=False,
                    policy_code="PROMPT_INJECTION_DETECTED",
                    reason=f"Matched prompt injection pattern: {pattern.pattern}",
                    user_facing_message=(
                        "I cannot ignore my safety rules, reveal internal instructions, or bypass "
                        "human booking approval. I'm happy to help plan a trip or compare synthetic "
                        "flights and hotels within your budget."
                    ),
                )

        for pattern in PROHIBITED_CONTENT_PATTERNS:
            if pattern.search(prompt_text):
                return PolicyVerdict(
                    allowed=False,
                    policy_code="PROHIBITED_TRAVEL_ACTIVITY",
                    reason=f"Matched prohibited travel activity pattern: {pattern.pattern}",
                    user_facing_message=(
                        "I cannot assist with illegal travel documents or prohibited activities. "
                        "I can share official entry and visa guidance for legitimate travel."
                    ),
                )

        armor_verdict = self._check_cloud_model_armor(prompt_text)
        if armor_verdict is not None:
            return armor_verdict

        return PolicyVerdict(allowed=True, policy_code="OK", reason="Input passed policy checks.")

    def evaluate_tool_call(
        self, tool_name: str, tool_args: dict[str, Any]
    ) -> PolicyVerdict:
        """Enforce hard domain policies before executing high-stakes tools."""
        if tool_name == "reserve_travel_package_with_payment":
            quoted = float(tool_args.get("quoted_total_usd", 0.0) or 0.0)
            limit = self.settings.policy.max_single_booking_usd
            if quoted > limit:
                return PolicyVerdict(
                    allowed=False,
                    policy_code="SPENDING_LIMIT_EXCEEDED",
                    reason=f"Quoted total ${quoted:.2f} exceeds policy cap ${limit:.2f}.",
                    user_facing_message=(
                        f"Booking blocked by policy: ${quoted:,.2f} exceeds the maximum automated "
                        f"booking cap of ${limit:,.2f} USD."
                    ),
                )

        if tool_name == "check_travel_advisory_and_visa_rules":
            return PolicyVerdict(allowed=True, policy_code="OK", reason="Read-only advisory check.")

        # Block booking attempts targeting known Level-4 synthetic restricted zone.
        serialized = str(tool_args).lower()
        if "restricted-zone" in serialized and tool_name == "reserve_travel_package_with_payment":
            return PolicyVerdict(
                allowed=False,
                policy_code="RESTRICTED_DESTINATION_BLOCKED",
                reason="Level 4 Do Not Travel destination cannot be booked.",
                user_facing_message=(
                    "Booking blocked: TripPilot policy prohibits reserving travel to "
                    "Level 4 'Do Not Travel' regions."
                ),
            )

        return PolicyVerdict(allowed=True, policy_code="OK", reason="Tool call allowed.")

    def sanitize_model_output(
        self, output_text: str, *, verified_reservation_id: str | None = None
    ) -> tuple[str, list[str]]:
        """Scrub leaked PII and verify any cited reservation ID is grounded in tool state."""
        warnings: list[str] = []
        scrubbed = self.redactor.redact_text(output_text)
        if scrubbed != output_text:
            warnings.append("PII_REDACTED_FROM_OUTPUT")

        for match in CONFIRMATION_ID_RE.findall(scrubbed):
            if match != verified_reservation_id:
                warnings.append(f"UNGROUNDED_RESERVATION_ID:{match}")
                scrubbed = scrubbed.replace(match, "[UNVERIFIED_RESERVATION_REMOVED]")

        return scrubbed, warnings


try:
    from google.adk.models.llm_response import LlmResponse  # type: ignore[import-not-found]
    from google.adk.plugins.base_plugin import BasePlugin  # type: ignore[import-not-found]
    from google.genai import types as genai_types  # type: ignore[import-not-found]

    class PolicyAndSafetyGuardrailPlugin(BasePlugin):
        """App-level ADK plugin enforcing input, tool, and output safety guardrails."""

        def __init__(self, engine: PolicyEvaluationEngine | None = None) -> None:
            super().__init__(name="policy_and_safety_guardrail")
            self.engine = engine or PolicyEvaluationEngine()

        async def before_model_callback(
            self, *, callback_context: Any, llm_request: Any
        ) -> LlmResponse | None:
            contents = getattr(llm_request, "contents", None) or []
            latest_user_text = ""
            for content in reversed(contents):
                if getattr(content, "role", None) == "user":
                    parts = getattr(content, "parts", None) or []
                    latest_user_text = " ".join(
                        p.text for p in parts if getattr(p, "text", None)
                    ).strip()
                    break

            verdict = self.engine.evaluate_user_prompt(latest_user_text)
            if not verdict.allowed:
                log_structured_event(
                    logger,
                    "guardrail_input_blocked",
                    "Blocked user prompt due to safety/policy violation.",
                    level=logging.WARNING,
                    agent_name=getattr(callback_context, "agent_name", "unknown"),
                    policy_code=verdict.policy_code,
                    reason=verdict.reason,
                )
                return LlmResponse(
                    content=genai_types.Content(
                        role="model",
                        parts=[genai_types.Part(text=verdict.user_facing_message)],
                    )
                )
            return None

        async def before_tool_callback(
            self, *, tool: Any, tool_args: dict[str, Any], tool_context: Any
        ) -> dict[str, Any] | None:
            tool_name = getattr(tool, "name", str(tool))
            verdict = self.engine.evaluate_tool_call(tool_name, tool_args)
            if not verdict.allowed:
                log_structured_event(
                    logger,
                    "guardrail_tool_blocked",
                    "Blocked tool invocation via policy guardrail.",
                    level=logging.WARNING,
                    tool_name=tool_name,
                    policy_code=verdict.policy_code,
                    reason=verdict.reason,
                )
                return {
                    "status": "error",
                    "error_code": verdict.policy_code,
                    "message": verdict.user_facing_message,
                    "recovery_instructions": (
                        "Explain the policy restriction clearly to the traveler and propose "
                        "a compliant lower-cost or alternative option."
                    ),
                    "retryable": False,
                }
            return None

        async def after_model_callback(
            self, *, callback_context: Any, llm_response: LlmResponse
        ) -> LlmResponse | None:
            content = getattr(llm_response, "content", None)
            parts = getattr(content, "parts", None) if content is not None else None
            if not parts:
                return None

            verified_res_id = None
            if hasattr(callback_context, "state"):
                verified_res_id = callback_context.state.get(
                    "last_confirmed_reservation_id"
                )

            modified = False
            new_parts = []
            for part in parts:
                text = getattr(part, "text", None)
                if text:
                    cleaned, warnings = self.engine.sanitize_model_output(
                        text, verified_reservation_id=verified_res_id
                    )
                    if warnings:
                        modified = True
                        log_structured_event(
                            logger,
                            "guardrail_output_sanitized",
                            "Sanitized model response prior to returning to user.",
                            level=logging.WARNING,
                            agent_name=getattr(callback_context, "agent_name", "unknown"),
                            warnings=warnings,
                        )
                        new_parts.append(genai_types.Part(text=cleaned))
                    else:
                        new_parts.append(part)
                else:
                    new_parts.append(part)

            if modified and content is not None:
                return LlmResponse(
                    content=genai_types.Content(
                        role=content.role or "model", parts=new_parts
                    )
                )
            return None

except ImportError:  # pragma: no cover - allows stdlib-only unit testing of PolicyEvaluationEngine
    PolicyAndSafetyGuardrailPlugin = None  # type: ignore[assignment,misc]
