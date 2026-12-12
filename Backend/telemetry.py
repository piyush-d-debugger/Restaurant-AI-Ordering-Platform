"""OpenTelemetry configuration and FastAPI tracing helpers for DARBAR Backend."""
import logging
import os
from typing import Any

from opentelemetry import trace
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import (
    BatchSpanProcessor,
    ConsoleSpanExporter,
    SimpleSpanProcessor,
    SpanExporter,
)

logger = logging.getLogger("restaurant-backend.telemetry")

_PROVIDER: TracerProvider | None = None
_INSTRUMENTED = False


def get_tracer(name: str = "restaurant-backend") -> trace.Tracer:
    """Return an OpenTelemetry tracer bound to the active global TracerProvider."""
    return trace.get_tracer(name)


def _is_truthy(value: str | None) -> bool:
    return (value or "").strip().lower() in {"1", "true", "yes", "on"}


def _build_exporters(project_id: str | None) -> list[SpanExporter]:
    """Select span exporters from environment (OTLP, GCP Cloud Trace, or Console)."""
    exporters: list[SpanExporter] = []

    otlp_endpoint = (
        os.getenv("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT")
        or os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT")
        or ""
    ).strip()
    if otlp_endpoint:
        try:
            from opentelemetry.exporter.otlp.proto.http.trace_exporter import (
                OTLPSpanExporter,
            )

            exporters.append(OTLPSpanExporter())
            logger.info("OpenTelemetry OTLP exporter enabled (%s)", otlp_endpoint)
        except Exception as exc:
            logger.warning("OTLP exporter unavailable: %s", type(exc).__name__)

    cloud_trace_flag = os.getenv("OTEL_CLOUD_TRACE_ENABLED")
    use_cloud_trace = (
        _is_truthy(cloud_trace_flag)
        if cloud_trace_flag is not None
        else bool(project_id and not otlp_endpoint)
    )
    if use_cloud_trace:
        try:
            from opentelemetry.exporter.cloud_trace import CloudTraceSpanExporter

            exporters.append(
                CloudTraceSpanExporter(
                    project_id=project_id or None,
                    resource_regex=r"^service\.name$|^service\.version$|^cloud\..*",
                )
            )
            logger.info("OpenTelemetry Cloud Trace exporter enabled (project=%s)", project_id or "default")
        except Exception as exc:
            logger.warning("Cloud Trace exporter unavailable: %s", type(exc).__name__)

    if _is_truthy(os.getenv("OTEL_CONSOLE_EXPORTER")):
        exporters.append(ConsoleSpanExporter())
        logger.info("OpenTelemetry console exporter enabled")

    return exporters


def configure_telemetry(
    app: Any,
    *,
    service_name: str | None = None,
    project_id: str | None = None,
    exporter: SpanExporter | None = None,
) -> TracerProvider | None:
    """Configure TracerProvider and instrument FastAPI routes once."""
    global _PROVIDER, _INSTRUMENTED

    if exporter is None and (_is_truthy(os.getenv("OTEL_SDK_DISABLED")) or os.getenv("PYTEST_CURRENT_TEST")):
        return None

    resolved_service = service_name or os.getenv("OTEL_SERVICE_NAME", "restaurant-bot-backend")
    resolved_project = project_id or os.getenv("GOOGLE_CLOUD_PROJECT") or os.getenv("GCLOUD_PROJECT", "")

    if _PROVIDER is None:
        existing = trace.get_tracer_provider()
        if isinstance(existing, TracerProvider):
            provider = existing
        else:
            resource = Resource.create(
                {
                    "service.name": resolved_service,
                    "service.version": getattr(app, "version", "1.0.0"),
                    "cloud.provider": "gcp",
                }
            )
            provider = TracerProvider(resource=resource)
            trace.set_tracer_provider(provider)

        if exporter is not None:
            provider.add_span_processor(SimpleSpanProcessor(exporter))
        else:
            for exp in _build_exporters(resolved_project or None):
                provider.add_span_processor(BatchSpanProcessor(exp))
        _PROVIDER = provider

    if not _INSTRUMENTED and app is not None and getattr(app, "middleware_stack", None) is None:
        excluded = os.getenv("OTEL_PYTHON_FASTAPI_EXCLUDED_URLS", "/health")
        FastAPIInstrumentor.instrument_app(
            app,
            tracer_provider=_PROVIDER,
            excluded_urls=excluded,
        )
        _INSTRUMENTED = True

    return _PROVIDER


def shutdown_telemetry() -> None:
    """Flush and shut down the configured TracerProvider if active."""
    global _PROVIDER
    if _PROVIDER is not None:
        try:
            _PROVIDER.force_flush(timeout_millis=5000)
            _PROVIDER.shutdown()
        except Exception as exc:
            logger.debug("OpenTelemetry shutdown skipped: %s", type(exc).__name__)
        _PROVIDER = None
