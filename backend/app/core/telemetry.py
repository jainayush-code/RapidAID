"""Traces and metrics, sent to an OpenTelemetry collector when one is configured.

Without a collector everything still works: requests get trace IDs for the logs, and the
measurements are simply not sent anywhere.
"""

import logging
from uuid import uuid4

from opentelemetry import metrics, trace
from opentelemetry.context import Context
from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator

from app.core.config import Settings

tracer = trace.get_tracer("rapidaid")
meter = metrics.get_meter("rapidaid")
propagator = TraceContextTextMapPropagator()
_configured = False

FAST = [0.005, 0.01, 0.025, 0.05, 0.1, 0.2, 0.3, 0.5, 1, 2, 5, 10]
SLOW = [0.1, 0.25, 0.5, 1, 2, 5, 10, 30, 60, 120, 300, 600]

request_seconds = meter.create_histogram(
    "rapidaid.request",
    "s",
    "Time to answer an API request",
    explicit_bucket_boundaries_advisory=FAST,
)
booking_seconds = meter.create_histogram(
    "rapidaid.booking",
    "s",
    "Time to choose and book a unit",
    explicit_bucket_boundaries_advisory=FAST,
)
first_offer_seconds = meter.create_histogram(
    "rapidaid.first_offer",
    "s",
    "From saving the SOS to the first offer",
    explicit_bucket_boundaries_advisory=SLOW,
)
event_delay_seconds = meter.create_histogram(
    "rapidaid.event_delay",
    "s",
    "From a change to its event being handled",
    explicit_bucket_boundaries_advisory=SLOW,
)
offers = meter.create_counter("rapidaid.offers", description="Offers by how they ended")
dead_letters = meter.create_counter("rapidaid.dead_letters", description="Events set aside")
errors = meter.create_counter("rapidaid.errors", description="Errors written to the log")
waiting = meter.create_gauge("rapidaid.waiting", description="Incidents without a driver")
waiting_seconds = meter.create_gauge(
    "rapidaid.oldest_wait", "s", "Longest wait of an incident without a driver"
)
unsent_events = meter.create_gauge("rapidaid.outbox_unsent", description="Events not in Kafka yet")
unsent_seconds = meter.create_gauge("rapidaid.outbox_age", "s", "Age of the oldest unsent event")


def configure_telemetry(service: str, settings: Settings) -> None:
    global _configured
    if _configured:  # OpenTelemetry allows this once per process; tests build many apps
        return
    _configured = True
    about = {"service.name": service, "service.namespace": "rapidaid"}
    if service == "api":
        # It runs as several processes. Without its own name, each would overwrite the counts
        # of the others.
        about["service.instance.id"] = uuid4().hex
    resource = Resource.create(about)
    provider = TracerProvider(resource=resource)
    readers = []
    if settings.otel_url:
        url = str(settings.otel_url).rstrip("/")
        provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(f"{url}/v1/traces")))
        exporter = OTLPMetricExporter(f"{url}/v1/metrics")
        readers.append(PeriodicExportingMetricReader(exporter, export_interval_millis=10_000))
        # A missing collector must not fill the log, or count as an error of ours.
        logging.getLogger("opentelemetry").setLevel(logging.CRITICAL)
    trace.set_tracer_provider(provider)
    metrics.set_meter_provider(MeterProvider(readers, resource))


def current_trace_id() -> str | None:
    context = trace.get_current_span().get_span_context()
    return format(context.trace_id, "032x") if context.is_valid else None


def current_traceparent() -> str | None:
    """The current trace as text, to continue it later in another program."""
    carrier: dict[str, str] = {}
    propagator.inject(carrier)
    return carrier.get("traceparent")


def continue_trace(traceparent: str | None) -> Context:
    return propagator.extract({"traceparent": traceparent} if traceparent else {}, Context())
