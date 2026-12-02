"""Run with: python -m uvicorn app:create_app --factory --host 127.0.0.1.

Use this explicit SDK setup OR opentelemetry-instrument, never both.
The factory runs in each Uvicorn worker, after process creation.
"""

import asyncio
import logging
import os
from contextlib import asynccontextmanager
from urllib.parse import urlsplit

from fastapi import FastAPI
from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http._log_exporter import OTLPLogExporter
from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.sdk._logs import LoggerProvider, LoggingHandler
from opentelemetry.sdk._logs.export import BatchLogRecordProcessor
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor


def create_app() -> FastAPI:
    """Create one app and its telemetry pipelines per serving worker."""
    endpoint = os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT", "")
    if urlsplit(endpoint).scheme not in {"http", "https"} or not urlsplit(endpoint).netloc:
        raise ValueError("Set OTEL_EXPORTER_OTLP_ENDPOINT to an HTTP(S) ingest base URL")

    resource = Resource.create({
        "service.name": os.environ.get("OTEL_SERVICE_NAME", "corridora-fastapi"),
    })
    # Exporters read standard OTLP endpoint/header/timeout environment settings.
    # Signal-specific settings override the shared ones; see README.md.
    tracer_provider = TracerProvider(resource=resource, shutdown_on_exit=False)
    tracer_provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
    meter_provider = MeterProvider(
        resource=resource,
        metric_readers=[PeriodicExportingMetricReader(OTLPMetricExporter())],
        shutdown_on_exit=False,
    )
    logger_provider = LoggerProvider(resource=resource, shutdown_on_exit=False)
    logger_provider.add_log_record_processor(BatchLogRecordProcessor(OTLPLogExporter()))

    # Bridge this application's structured stdlib records to real OTLP logs.
    # A separate logger avoids capturing the exporters' own diagnostic messages.
    app_logger = logging.Logger("corridora.recipe", level=logging.INFO)
    app_logger.propagate = False
    log_handler = LoggingHandler(level=logging.INFO, logger_provider=logger_provider)
    app_logger.addHandler(log_handler)
    completed = meter_provider.get_meter("corridora.recipe").create_counter(
        "demo.requests", unit="{request}", description="Completed recipe requests"
    )

    def shutdown_telemetry() -> None:
        # Uvicorn reaches lifespan shutdown after draining active requests.
        # shutdown() drains batch processors; metric shutdown collects a final batch.
        app_logger.removeHandler(log_handler)
        try:
            tracer_provider.shutdown()
        finally:
            try:
                meter_provider.shutdown()
            finally:
                logger_provider.shutdown()
                log_handler.close()

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        try:
            yield
        finally:
            # Exporters perform blocking I/O; do not block the event loop.
            await asyncio.to_thread(shutdown_telemetry)

    app = FastAPI(title="Corridora FastAPI recipe", lifespan=lifespan)

    @app.get("/health")
    async def health():
        return {"status": "ok"}

    @app.get("/work")
    async def work():
        # No customer data, raw URL, ingest key, or body is recorded here.
        attributes = {"http.route": "/work", "http.request.method": "GET"}
        completed.add(1, attributes)
        app_logger.info("Recipe request completed", extra={
            "event.name": "demo.request.completed",
            **attributes,
        })
        context = trace.get_current_span().get_span_context()
        return {"ok": True, "trace_id": format(context.trace_id, "032x")}

    # Explicit provider injection means no global provider replacement is needed.
    # This automatically creates a SERVER span for each non-health request.
    FastAPIInstrumentor.instrument_app(
        app,
        tracer_provider=tracer_provider,
        meter_provider=meter_provider,
        excluded_urls=r".*/health$",
        exclude_spans=["receive", "send"],
        # Empty lists fall back to environment capture rules in this release.
        # A never-matching regex explicitly disables header capture instead.
        http_capture_headers_server_request=[r"(?!)"],
        http_capture_headers_server_response=[r"(?!)"],
    )
    return app
