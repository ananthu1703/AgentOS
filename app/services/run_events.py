"""Live run events over PostgreSQL LISTEN/NOTIFY.

The runtime publishes what happens in a run (an agent starts thinking, text it
writes, a step completes, the run's status changes); the run page receives it
through Server-Sent Events (app/api/runs.py). Postgres carries the events, so
the publishing worker and the streaming endpoint can be different processes,
with no extra message broker.

Events are signals, not the source of truth: on a "step" the page reloads the
run, so a missed event can never leave it out of sync.
"""

import asyncio
import json
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any
from uuid import UUID

import asyncpg
from sqlalchemy import make_url, text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.config import get_settings

logger = logging.getLogger(__name__)

# pg_notify payloads are limited to 8000 bytes.
MAX_PAYLOAD = 7500


def channel(run_id: UUID) -> str:
    return f"run_{run_id.hex}"


async def publish(engine: AsyncEngine, run_id: UUID, event: str, **data: Any) -> None:
    """Send an event to whoever is watching the run. Never fails the run."""
    payload = json.dumps({"event": event, "data": data}, default=str)
    if len(payload) > MAX_PAYLOAD:
        payload = json.dumps({"event": event, "data": {"truncated": True}})
    try:
        # Autocommit: NOTIFY inside a transaction is only delivered at commit, which
        # would hold back text while the model is still writing.
        async with engine.connect() as connection:
            connection = await connection.execution_options(isolation_level="AUTOCOMMIT")
            await connection.execute(
                text("SELECT pg_notify(:channel, :payload)"),
                {"channel": channel(run_id), "payload": payload},
            )
    except Exception:
        logger.warning("Could not publish %s event for run %s", event, run_id, exc_info=True)


@asynccontextmanager
async def listen(run_id: UUID) -> AsyncIterator[AsyncIterator[dict[str, Any]]]:
    """Listen to one run's events. LISTEN is active on entry, so read the run's
    current state *after* entering: nothing published in between is missed."""
    dsn = make_url(get_settings().database_url).set(drivername="postgresql").render_as_string(hide_password=False)
    connection = await asyncpg.connect(dsn)
    queue: asyncio.Queue[str] = asyncio.Queue()
    await connection.add_listener(channel(run_id), lambda _conn, _pid, _channel, payload: queue.put_nowait(payload))

    async def events() -> AsyncIterator[dict[str, Any]]:
        while True:
            yield json.loads(await queue.get())

    try:
        yield events()
    finally:
        await connection.close()


class TextStream:
    """Batches an agent's text deltas into a few events per second, not one per token."""

    def __init__(self, engine: AsyncEngine, run_id: UUID, agent: str, interval: float = 0.12) -> None:
        self._engine, self._run_id, self._agent, self._interval = engine, run_id, agent, interval
        self._buffer = ""
        self._last = 0.0

    async def write(self, delta: str) -> None:
        self._buffer += delta
        now = asyncio.get_running_loop().time()
        if now - self._last >= self._interval:
            await self.flush()
            self._last = now

    async def flush(self) -> None:
        if self._buffer:
            text_, self._buffer = self._buffer, ""
            await publish(self._engine, self._run_id, "text", agent=self._agent, text=text_)
