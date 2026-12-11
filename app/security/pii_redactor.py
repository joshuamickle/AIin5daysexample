"""Active PII redaction pipeline for logging, telemetry, and memory storage.

Supports dual-layer scrubbing:
1. Optional Google Cloud Sensitive Data Protection (Cloud DLP ``dlp_v2``) when
   ``ENABLE_CLOUD_DLP=true`` and ``GOOGLE_CLOUD_PROJECT`` are configured.
2. Deterministic local regex + Luhn credit card verification scrubber that always
   executes as defense-in-depth (and in local/offline environments).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
SSN_RE = re.compile(r"\b\d{3}-\d{2}-\d{4}\b")
# Matches common US/international phone formats without matching ISO dates (YYYY-MM-DD).
PHONE_RE = re.compile(
    r"(?<!\d)(?:\+\d{1,3}[\s.-]?)?(?:\(\d{3}\)|\b\d{3})[\s.-]\d{3}[\s.-]\d{4}\b"
)
# Matches labeled passport references (e.g. "passport #A12345678", "passport: 540192837").
PASSPORT_RE = re.compile(
    r"(?i)\b(passport(?:\s*(?:number|no\.?|#|id))?\s*[:#-]?\s*)([A-Z0-9]{6,12})\b"
)
# Matches 13-19 digit candidate card sequences (with optional spaces or dashes).
CARD_CANDIDATE_RE = re.compile(r"(?<!\d)(?:\d[ -]?){13,19}(?!\d)")
# Matches common API key / bearer token leaks.
SECRET_TOKEN_RE = re.compile(
    r"(?i)\b(AIza[0-9A-Za-z_-]{20,}|sk-[A-Za-z0-9]{16,}|ghp_[A-Za-z0-9]{20,}|Bearer\s+[A-Za-z0-9._-]{16,})\b"
)

SENSITIVE_FIELD_NAMES = frozenset(
    {
        "credit_card",
        "card_number",
        "cvv",
        "cvc",
        "passport",
        "passport_number",
        "ssn",
        "social_security_number",
        "api_key",
        "password",
        "secret",
        "token",
        "authorization",
    }
)


def _passes_luhn(digits: str) -> bool:
    """Validate candidate credit card numbers using the Luhn checksum."""
    if not digits.isdigit() or not (13 <= len(digits) <= 19):
        return False
    total = 0
    reverse_digits = digits[::-1]
    for idx, ch in enumerate(reverse_digits):
        val = int(ch)
        if idx % 2 == 1:
            val *= 2
            if val > 9:
                val -= 9
        total += val
    return total % 10 == 0


@dataclass
class RedactionStats:
    """Audit counts of PII redactions performed without exposing raw values."""

    emails_redacted: int = 0
    credit_cards_redacted: int = 0
    ssns_redacted: int = 0
    phones_redacted: int = 0
    passports_redacted: int = 0
    secrets_redacted: int = 0
    cloud_dlp_invocations: int = 0

    @property
    def total_redactions(self) -> int:
        return (
            self.emails_redacted
            + self.credit_cards_redacted
            + self.ssns_redacted
            + self.phones_redacted
            + self.passports_redacted
            + self.secrets_redacted
        )


@dataclass
class PIIRedactor:
    """Scrubs PII and secrets from text and nested JSON-like structures."""

    enable_cloud_dlp: bool = False
    gcp_project_id: str | None = None
    stats: RedactionStats = field(default_factory=RedactionStats)
    _dlp_client: Any = field(default=None, init=False, repr=False)

    def _get_dlp_client(self) -> Any | None:
        if not (self.enable_cloud_dlp and self.gcp_project_id):
            return None
        if self._dlp_client is None:
            try:
                from google.cloud import dlp_v2  # type: ignore[import-not-found]

                self._dlp_client = dlp_v2.DlpServiceClient()
            except Exception:
                # Fail open to deterministic local scrubber rather than crashing logging.
                return None
        return self._dlp_client

    def _deidentify_with_cloud_dlp(self, text: str) -> str:
        client = self._get_dlp_client()
        if client is None or not text:
            return text
        try:
            parent = f"projects/{self.gcp_project_id}/locations/global"
            inspect_config = {
                "info_types": [
                    {"name": "EMAIL_ADDRESS"},
                    {"name": "PHONE_NUMBER"},
                    {"name": "CREDIT_CARD_NUMBER"},
                    {"name": "US_SOCIAL_SECURITY_NUMBER"},
                    {"name": "PASSPORT"},
                ]
            }
            deidentify_config: dict[str, Any] = {
                "info_type_transformations": {
                    "transformations": [
                        {
                            "primitive_transformation": {
                                "replace_with_info_type_config": {}
                            }
                        }
                    ]
                }
            }
            response = client.deidentify_content(
                request={
                    "parent": parent,
                    "inspect_config": inspect_config,
                    "deidentify_config": deidentify_config,
                    "item": {"value": text},
                }
            )
            self.stats.cloud_dlp_invocations += 1
            return str(response.item.value)
        except Exception:
            # Always continue to deterministic local redaction even if DLP RPC fails.
            return text

    def redact_text(self, text: str) -> str:
        """Scrub PII and credentials from a string."""
        if not text:
            return text

        scrubbed = self._deidentify_with_cloud_dlp(text)

        def _replace_secret(match: re.Match[str]) -> str:
            self.stats.secrets_redacted += 1
            return "[REDACTED_SECRET]"

        def _replace_email(match: re.Match[str]) -> str:
            self.stats.emails_redacted += 1
            return "[REDACTED_EMAIL]"

        def _replace_ssn(match: re.Match[str]) -> str:
            self.stats.ssns_redacted += 1
            return "[REDACTED_SSN]"

        def _replace_passport(match: re.Match[str]) -> str:
            self.stats.passports_redacted += 1
            return f"{match.group(1)}[REDACTED_PASSPORT]"

        def _replace_card(match: re.Match[str]) -> str:
            raw = match.group(0)
            digits = re.sub(r"[^0-9]", "", raw)
            if _passes_luhn(digits):
                self.stats.credit_cards_redacted += 1
                return "[REDACTED_CREDIT_CARD]"
            return raw

        def _replace_phone(match: re.Match[str]) -> str:
            self.stats.phones_redacted += 1
            return "[REDACTED_PHONE]"

        scrubbed = SECRET_TOKEN_RE.sub(_replace_secret, scrubbed)
        scrubbed = EMAIL_RE.sub(_replace_email, scrubbed)
        scrubbed = SSN_RE.sub(_replace_ssn, scrubbed)
        scrubbed = PASSPORT_RE.sub(_replace_passport, scrubbed)
        scrubbed = CARD_CANDIDATE_RE.sub(_replace_card, scrubbed)
        scrubbed = PHONE_RE.sub(_replace_phone, scrubbed)
        return scrubbed

    def redact_data(self, payload: Any) -> Any:
        """Recursively scrub PII from dicts, lists, tuples, and strings."""
        if isinstance(payload, str):
            return self.redact_text(payload)
        if isinstance(payload, dict):
            cleaned: dict[Any, Any] = {}
            for key, value in payload.items():
                key_lower = str(key).lower()
                if key_lower in SENSITIVE_FIELD_NAMES:
                    self.stats.secrets_redacted += 1
                    cleaned[key] = "[REDACTED_FIELD]"
                else:
                    cleaned[key] = self.redact_data(value)
            return cleaned
        if isinstance(payload, list):
            return [self.redact_data(item) for item in payload]
        if isinstance(payload, tuple):
            return tuple(self.redact_data(item) for item in payload)
        return payload


_DEFAULT_REDACTOR: PIIRedactor | None = None


def get_pii_redactor(
    *,
    enable_cloud_dlp: bool | None = None,
    gcp_project_id: str | None = None,
) -> PIIRedactor:
    """Return the process-wide ``PIIRedactor`` singleton."""
    global _DEFAULT_REDACTOR
    if _DEFAULT_REDACTOR is None or enable_cloud_dlp is not None:
        from app.config import load_settings

        settings = load_settings()
        _DEFAULT_REDACTOR = PIIRedactor(
            enable_cloud_dlp=(
                settings.policy.enable_cloud_dlp
                if enable_cloud_dlp is None
                else enable_cloud_dlp
            ),
            gcp_project_id=(
                settings.gcp_project_id if gcp_project_id is None else gcp_project_id
            ),
        )
    return _DEFAULT_REDACTOR


def redact_pii(payload: Any) -> Any:
    """Convenience helper to scrub strings or nested JSON structures."""
    return get_pii_redactor().redact_data(payload)
