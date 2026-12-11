"""Structured JSON logging with Cloud Logging schema, trace correlation, and PII redaction.

All application modules emit JSON log entries through ``get_logger`` and
``log_structured_event`` rather than bare ``print()`` statements.
"""

from __future__ import annotations

import datetime as dt
import json
import logging
import sys
from typing import Any

from app.observability.tracing import get_current_trace_context
from app.security.pii_redactor import PIIRedactor, get_pii_redactor


class StructuredJsonFormatter(logging.Formatter):
    """Formats ``logging.LogRecord`` objects as single-line scrubbed JSON."""

    def __init__(
        self,
        *,
        service_name: str = "trippilot-concierge",
        gcp_project_id: str | None = None,
        redactor: PIIRedactor | None = None,
    ) -> None:
        super().__init__()
        self.service_name = service_name
        self.gcp_project_id = gcp_project_id
        self._redactor = redactor

    @property
    def redactor(self) -> PIIRedactor:
        return self._redactor or get_pii_redactor()

    def format(self, record: logging.LogRecord) -> str:
        trace_id, span_id = get_current_trace_context()
        raw_message = record.getMessage()
        scrubbed_message = self.redactor.redact_text(raw_message)

        payload: dict[str, Any] = {
            "timestamp": dt.datetime.fromtimestamp(
                record.created, tz=dt.timezone.utc
            ).isoformat(),
            "severity": record.levelname,
            "service": self.service_name,
            "logger": record.name,
            "event": getattr(record, "event_name", "log_message"),
            "message": scrubbed_message,
        }

        if trace_id:
            payload["trace_id"] = trace_id
            if self.gcp_project_id:
                payload["logging.googleapis.com/trace"] = (
                    f"projects/{self.gcp_project_id}/traces/{trace_id}"
                )
        if span_id:
            payload["span_id"] = span_id
            payload["logging.googleapis.com/spanId"] = span_id

        structured_fields = getattr(record, "structured_fields", None)
        if isinstance(structured_fields, dict) and structured_fields:
            payload["metadata"] = self.redactor.redact_data(structured_fields)

        if record.exc_info:
            exc_text = self.formatException(record.exc_info)
            payload["exception"] = self.redactor.redact_text(exc_text)

        return json.dumps(payload, default=str, ensure_ascii=False)


def configure_structured_logging(
    *,
    level: str | None = None,
    service_name: str | None = None,
    gcp_project_id: str | None = None,
    stream: Any | None = None,
    redactor: PIIRedactor | None = None,
) -> logging.Logger:
    """Attach a ``StructuredJsonFormatter`` handler to the ``trippilot`` logger tree."""
    from app.config import load_settings

    settings = load_settings()
    resolved_level = (level or settings.observability.log_level).upper()
    resolved_service = service_name or settings.observability.service_name
    resolved_project = gcp_project_id or settings.gcp_project_id

    logger = logging.getLogger("trippilot")
    logger.setLevel(getattr(logging, resolved_level, logging.INFO))
    logger.propagate = False

    handler = logging.StreamHandler(stream or sys.stdout)
    handler.setFormatter(
        StructuredJsonFormatter(
            service_name=resolved_service,
            gcp_project_id=resolved_project,
            redactor=redactor,
        )
    )
    logger.handlers.clear()
    logger.addHandler(handler)
    return logger


def get_logger(name: str) -> logging.Logger:
    """Return a namespaced child logger under ``trippilot``."""
    full_name = name if name.startswith("trippilot") else f"trippilot.{name}"
    root_logger = logging.getLogger("trippilot")
    if not root_logger.handlers:
        configure_structured_logging()
    return logging.getLogger(full_name)


def log_structured_event(
    logger: logging.Logger,
    event_name: str,
    message: str,
    *,
    level: int = logging.INFO,
    **fields: Any,
) -> None:
    """Emit a structured JSON log record with PII-redacted metadata."""
    logger.log(
        level,
        message,
        extra={"event_name": event_name, "structured_fields": fields},
    )
