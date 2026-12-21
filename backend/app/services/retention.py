"""Server-side TTL sweep of runs/ and datasets/ (TASK-035 retention, REQ-025)."""
from __future__ import annotations

import asyncio
import shutil
import time
from pathlib import Path

from app.core.config import get_settings
from app.core.logging import get_logger

logger = get_logger("retention")

SWEEP_INTERVAL_SECONDS = 15 * 60


def sweep_once() -> dict[str, int]:
    """Delete run dirs and stored datasets older than DATA_TTL_HOURS."""
    settings = get_settings()
    cutoff = time.time() - settings.data_ttl_hours * 3600
    removed = {"runs": 0, "datasets": 0}
    data_dir = Path(settings.data_dir)
    for kind in ("runs", "datasets"):
        root = data_dir / kind
        if not root.exists():
            continue
        for child in root.iterdir():
            try:
                if child.stat().st_mtime < cutoff:
                    if child.is_dir():
                        shutil.rmtree(child, ignore_errors=True)
                    else:
                        child.unlink(missing_ok=True)
                    removed[kind] += 1
            except OSError:
                continue
    if removed["runs"] or removed["datasets"]:
        logger.info("retention.swept runs=%s datasets=%s", removed["runs"], removed["datasets"])
    return removed


async def retention_loop() -> None:
    while True:
        await asyncio.to_thread(sweep_once)
        await asyncio.sleep(SWEEP_INTERVAL_SECONDS)
