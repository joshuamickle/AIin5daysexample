"""OpenTelemetry distributed tracing setup for TripPilot Concierge.

Supports:
- Google Cloud Trace export (``CloudTraceSpanExporter``) in GCP deployments
- OTLP HTTP/gRPC export when ``OTEL_EXPORTER_OTLP_ENDPOINT`` is configured
- Console or in-memory export for local development and automated tests
- Graceful no-op context manager fallback if OpenTelemetry SDK is absent
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

_TRACER_CONFIGURED = False


class _NoOpSpan:
    """Lightweight span stub used only when opentelemetry-api is not installed."""

    def set_attribute(self, key: str, value: Any) -> None:
        return None

    def add_event(self, name: str, attributes: dict[str, Any] | None = None) -> None:
        return None

    def record_exception(self, exception: BaseException) -> None:
        return None

    def set_status(self, status: Any) -> None:
        return None


class _NoOpTracer:
    @contextmanager
    def start_as_current_span(
        self, name: str, attributes: dict[str, Any] | None = None
    ) -> Iterator[_NoOpSpan]:
        yield _NoOpSpan()


def configure_tracing(
    *,
    service_name: str | None = None,
    otel_to_cloud: bool | None = None,
    gcp_project_id: str | None = None,
    console_export: bool | None = None,
    otlp_endpoint: str | None = None,
    extra_span_processor: Any | None = None,
) -> Any | None:
    """Initialize the global OpenTelemetry ``TracerProvider`` once."""
    global _TRACER_CONFIGURED
    try:
        from opentelemetry import trace  # type: ignore[import-not-found]
        from opentelemetry.sdk.resources import Resource  # type: ignore[import-not-found]
        from opentelemetry.sdk.trace import TracerProvider  # type: ignore[import-not-found]
        from opentelemetry.sdk.trace.export import (  # type: ignore[import-not-found]
            BatchSpanProcessor,
            ConsoleSpanExporter,
            SimpleSpanProcessor,
        )
    except ImportError:
        return None

    from app.config import load_settings

    settings = load_settings()
    resolved_service = service_name or settings.observability.service_name
    resolved_cloud = (
        settings.observability.otel_to_cloud
        if otel_to_cloud is None
        else otel_to_cloud
    )
    resolved_project = gcp_project_id or settings.gcp_project_id
    resolved_console = (
        settings.observability.otel_console_export
        if console_export is None
        else console_export
    )
    resolved_otlp = otlp_endpoint or settings.observability.otlp_endpoint

    if not _TRACER_CONFIGURED:
        resource = Resource.create(
            {
                "service.name": resolved_service,
                "service.namespace": "trippilot",
                "deployment.environment": settings.environment,
            }
        )
        provider = TracerProvider(resource=resource)

        if resolved_cloud and resolved_project:
            try:
                from opentelemetry.exporter.cloud_trace import (  # type: ignore[import-not-found]
                    CloudTraceSpanExporter,
                )

                provider.add_span_processor(
                    BatchSpanProcessor(
                        CloudTraceSpanExporter(project_id=resolved_project)
                    )
                )
            except ImportError:
                pass

        if resolved_otlp:
            try:
                from opentelemetry.exporter.otlp.proto.http.trace_exporter import (  # type: ignore[import-not-found]
                    OTLPSpanExporter,
                )

                provider.add_span_processor(
                    BatchSpanProcessor(OTLPSpanExporter(endpoint=resolved_otlp))
                )
            except ImportError:
                pass

        if resolved_console:
            provider.add_span_processor(SimpleSpanProcessor(ConsoleSpanExporter()))

        trace.set_tracer_provider(provider)
        _TRACER_CONFIGURED = True

    active_provider = trace.get_tracer_provider()
    if extra_span_processor is not None and hasattr(
        active_provider, "add_span_processor"
    ):
        active_provider.add_span_processor(extra_span_processor)
    return active_provider


def get_tracer(instrumentation_name: str = "trippilot.concierge") -> Any:
    """Return an OpenTelemetry tracer (or safe no-op tracer if OTel is absent)."""
    try:
        from opentelemetry import trace  # type: ignore[import-not-found]

        return trace.get_tracer(instrumentation_name)
    except ImportError:
        return _NoOpTracer()


@contextmanager
def start_span(
    span_name: str,
    *,
    attributes: dict[str, Any] | None = None,
    instrumentation_name: str = "trippilot.concierge",
) -> Iterator[Any]:
    """Context manager creating a linked child OpenTelemetry span."""
    tracer = get_tracer(instrumentation_name)
    with tracer.start_as_current_span(span_name) as span:
        if attributes:
            for key, value in attributes.items():
                if value is not None:
                    span.set_attribute(key, _coerce_otel_attribute(value))
        yield span


def _coerce_otel_attribute(value: Any) -> str | int | float | bool:
    if isinstance(value, str | int | float | bool):
        return value
    return str(value)


def get_current_trace_context() -> tuple[str | None, str | None]:
    """Extract active ``(trace_id_hex, span_id_hex)`` for log-trace correlation."""
    try:
        from opentelemetry import trace  # type: ignore[import-not-found]

        span = trace.get_current_span()
        ctx = span.get_span_context() if span is not None else None
        if ctx is not None and getattr(ctx, "is_valid", False):
            return f"{ctx.trace_id:032x}", f"{ctx.span_id:016x}"
    except ImportError:
        pass
    return None, None
