"""OpenTelemetry tracing for agent runs.

Each execution of a run is a trace of nested spans, named after the
OpenTelemetry GenAI semantic conventions:

    agent_run                          (one execution; a resumed run is a new one)
    └── invoke_agent orchestrator
        ├── chat openai/gpt-oss-120b   (tokens, model, finish reason)
        └── execute_tool delegate_to_agent
            └── invoke_agent research
                ├── chat ...
                └── execute_tool search_documents

Spans go to the `trace_spans` table (for the run page's waterfall view) and,
when OTEL_EXPORTER_OTLP_ENDPOINT is set, to any OTLP backend such as Jaeger or
Langfuse. Export happens on a background thread and never slows a run down.
"""

import asyncio
import json
import logging
import os
from collections.abc import Callable, Coroutine, Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Any

import asyncpg
from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import ReadableSpan, TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, SpanExporter, SpanExportResult
from opentelemetry.trace import Span, Status, StatusCode
from sqlalchemy import make_url

from app.config import Settings

logger = logging.getLogger(__name__)

tracer = trace.get_tracer("agentos")
_provider: TracerProvider | None = None

RUN_ID = "agentos.run_id"
ORGANIZATION_ID = "agentos.organization_id"
KIND = "agentos.span.kind"  # run | agent | llm | tool, for the waterfall's colors


def setup_tracing(settings: Settings) -> TracerProvider:
    """Install the tracer provider once per process (app startup)."""
    global _provider
    if _provider is not None:
        return _provider
    provider = TracerProvider(resource=Resource.create({"service.name": "agentos"}))
    dsn = make_url(settings.database_url).set(drivername="postgresql").render_as_string(hide_password=False)
    provider.add_span_processor(BatchSpanProcessor(DatabaseSpanExporter(dsn), schedule_delay_millis=300))
    if os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT"):
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

        provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))  # endpoint read from the env
        logger.info("Exporting traces to %s", os.environ["OTEL_EXPORTER_OTLP_ENDPOINT"])
    trace.set_tracer_provider(provider)
    _provider = provider
    return provider


def flush() -> None:
    """Export pending spans now (tests, and shutdown)."""
    if _provider is not None:
        _provider.force_flush()


@contextmanager
def run_span(name: str, kind: str, run: Any, **attributes: Any) -> Iterator[Span]:
    """A span tagged with its run, so the run page can find it.

    Exceptions are recorded as errors, except AwaitingApproval (a pause, not a
    failure), which the caller marks on the span instead.
    """
    from app.agents.runtime import AwaitingApproval  # the runtime imports this module

    with tracer.start_as_current_span(
        name,
        attributes={RUN_ID: str(run.id), ORGANIZATION_ID: str(run.organization_id), KIND: kind, **attributes},
        record_exception=False,
        set_status_on_exception=False,
    ) as span:
        try:
            yield span
        except AwaitingApproval:
            span.set_attribute("agentos.paused_for_approval", True)
            raise
        except Exception as exc:
            span.record_exception(exc)
            span.set_status(Status(StatusCode.ERROR, f"{type(exc).__name__}: {exc}"[:300]))
            raise


class DatabaseSpanExporter(SpanExporter):
    """Writes agent-run spans to `trace_spans`. Runs on the batch processor's thread."""

    def __init__(self, dsn: str) -> None:
        self._dsn = dsn

    def export(self, spans: Sequence[ReadableSpan]) -> SpanExportResult:
        rows = [row for span in spans if (row := _row(span)) is not None]
        if not rows:
            return SpanExportResult.SUCCESS
        try:
            _run_in_own_loop(lambda: self._insert(rows))
        except Exception:
            logger.warning("Could not store %d trace spans", len(rows), exc_info=True)
            return SpanExportResult.FAILURE
        return SpanExportResult.SUCCESS

    async def _insert(self, rows: list[tuple[Any, ...]]) -> None:
        connection = await asyncpg.connect(self._dsn)
        try:
            await connection.executemany(
                """
                INSERT INTO trace_spans (span_id, trace_id, parent_span_id, run_id, organization_id,
                                         name, kind, status, start_time, end_time, attributes)
                SELECT $1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11::jsonb
                WHERE EXISTS (SELECT 1 FROM agent_runs WHERE id = $4)  -- the run may be deleted
                ON CONFLICT (span_id) DO NOTHING
                """,
                rows,
            )
        finally:
            await connection.close()

    def shutdown(self) -> None:
        pass


def _run_in_own_loop(make: Callable[[], Coroutine[Any, Any, None]]) -> None:
    """Run a coroutine to completion from sync code.

    The batch processor's thread has no event loop, so asyncio.run works there; a
    flush called from the app's loop (e.g. at shutdown) runs it on a helper thread.
    """
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        asyncio.run(make())
        return
    with ThreadPoolExecutor(max_workers=1) as pool:
        pool.submit(lambda: asyncio.run(make())).result()


def _row(span: ReadableSpan) -> tuple[Any, ...] | None:
    attributes = dict(span.attributes or {})
    if RUN_ID not in attributes or span.context is None or span.end_time is None or span.start_time is None:
        return None
    return (
        format(span.context.span_id, "016x"),
        format(span.context.trace_id, "032x"),
        format(span.parent.span_id, "016x") if span.parent else None,
        attributes.pop(RUN_ID),
        attributes.pop(ORGANIZATION_ID),
        span.name[:200],
        attributes.pop(KIND, "other"),
        "error" if span.status.status_code == StatusCode.ERROR else "ok",
        datetime.fromtimestamp(span.start_time / 1e9, UTC),
        datetime.fromtimestamp(span.end_time / 1e9, UTC),
        json.dumps({**attributes, **({"error": span.status.description} if span.status.description else {})}, default=str),
    )
