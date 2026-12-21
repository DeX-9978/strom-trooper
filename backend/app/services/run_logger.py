"""Log service: per-run JSON-line writer consuming the event bus (TASK-038, REQ-008, REQ-014)."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Optional

from app.core.config import get_settings
from app.core.logging import get_logger
from app.services.event_bus import LogEvent, bus

logger = get_logger("run_logger")


class RunLogger:
    """Consumes events for one run, appending JSON lines to run_{id}.log and
    mirroring WARN/ERROR to curation.log."""

    def __init__(self, run_id: str) -> None:
        self.run_id = run_id
        self._task: Optional[asyncio.Task] = None
        self._count = 0

    def log_path(self) -> Path:
        return Path(get_settings().log_dir) / f"run_{self.run_id}.log"

    async def start(self) -> None:
        self.log_path().parent.mkdir(parents=True, exist_ok=True)
        self._queue = bus.register(self.run_id)
        self._task = asyncio.create_task(self._consume())

    async def _consume(self) -> None:
        with self.log_path().open("a", encoding="utf-8") as f:
            while True:
                event = await self._queue.get()
                f.write(json.dumps(event.model_dump(), ensure_ascii=False, default=str) + "\n")
                f.flush()
                self._count += 1
                if event.level in ("warn", "error"):
                    logger.log(
                        logging_level(event.level),
                        "run=%s agent=%s action=%s detail=%s",
                        event.run_id, event.agent, event.action, event.detail,
                    )

    async def stop(self) -> None:
        bus.close_run(self.run_id)
        if self._task:
            await asyncio.sleep(0.05)  # let the queue drain
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        bus.unregister(self.run_id, self._queue)


def logging_level(level: str) -> int:
    return {"info": 20, "warn": 30, "error": 40}.get(level, 20)


def read_run_log(run_id: str, tail: int = 1000) -> list[dict]:
    """Parse the run log's JSON lines (tail N)."""
    path = Path(get_settings().log_dir) / f"run_{run_id}.log"
    if not path.exists():
        return []
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    entries = []
    for line in lines[-tail:]:
        line = line.strip()
        if not line:
            continue
        try:
            entries.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return entries
