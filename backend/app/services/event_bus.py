"""Asyncio pub/sub event bus for log events (TASK-037, GUD-003)."""
from __future__ import annotations

import asyncio
from collections import defaultdict
from datetime import datetime, timezone
from typing import Any, AsyncIterator, Optional

from pydantic import BaseModel, Field


class LogEvent(BaseModel):
    ts: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    run_id: str
    agent: str
    action: str
    level: str = "info"  # info | warn | error
    detail: dict[str, Any] = Field(default_factory=dict)


class EventBus:
    """Per-run subscriber queues; publish never blocks the caller."""

    def __init__(self) -> None:
        self._subscribers: dict[str, set[asyncio.Queue]] = defaultdict(set)
        self._lock = asyncio.Lock()

    async def publish(self, event: LogEvent) -> None:
        async with self._lock:
            queues = list(self._subscribers.get(event.run_id, ()))
        for q in queues:
            q.put_nowait(event)

    def publish_sync(self, event: LogEvent) -> None:
        """Publish from sync code running inside the event loop thread."""
        for q in list(self._subscribers.get(event.run_id, ())):
            q.put_nowait(event)

    def register(self, run_id: str) -> asyncio.Queue:
        """Synchronously register a queue so no events are missed between
        registration and the consumer task's first await."""
        queue: asyncio.Queue = asyncio.Queue()
        self._subscribers[run_id].add(queue)
        return queue

    def unregister(self, run_id: str, queue: asyncio.Queue) -> None:
        self._subscribers[run_id].discard(queue)
        if not self._subscribers[run_id]:
            self._subscribers.pop(run_id, None)

    async def subscribe(self, run_id: str) -> AsyncIterator[LogEvent]:
        queue = self.register(run_id)
        try:
            while True:
                event = await queue.get()
                yield event
        finally:
            self.unregister(run_id, queue)

    def close_run(self, run_id: str) -> None:
        self._subscribers.pop(run_id, None)


bus = EventBus()
