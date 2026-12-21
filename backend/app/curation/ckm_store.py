"""CKMStore — per-run persistence for the CurationKnowledgeModel (v2 Phase 3, Task 18).

The CKM is the canonical curation state for a run; this store is its only
writer. Saves are atomic (``.tmp`` + ``os.replace``) and guarded against
stale revisions: a save whose ``ckm_revision`` is lower than the persisted
revision is rejected with :class:`StaleRevisionError`.
"""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Callable

from app.curation.knowledge_model import CurationKnowledgeModel


class StaleRevisionError(Exception):
    """Raised when saving a CKM older than the persisted revision."""


class CKMStore:
    """Loads and saves the run's CurationKnowledgeModel from a JSON file."""

    def __init__(self, run_id: str, base_dir: str):
        self.run_id = run_id
        self.base_dir = Path(base_dir)
        self.path = self.base_dir / "runs" / run_id / "ckm.json"

    # --- persistence ---------------------------------------------------------

    def load(self) -> CurationKnowledgeModel | None:
        if not self.path.exists():
            return None
        try:
            payload = self.path.read_text(encoding="utf-8")
            return CurationKnowledgeModel.model_validate_json(payload)
        except (json.JSONDecodeError, OSError, ValueError):
            return None

    def save(self, ckm: CurationKnowledgeModel) -> None:
        """Atomically persist the CKM, rejecting stale revisions.

        A save is only accepted when its ``ckm_revision`` is strictly newer
        than the persisted one — every save must advance the revision.
        """
        current = self.load()
        if current is not None and current.ckm_revision >= ckm.ckm_revision:
            raise StaleRevisionError(
                f"on-disk ckm_revision {current.ckm_revision} is not older than "
                f"{ckm.ckm_revision} for run {self.run_id!r}"
            )
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(dir=str(self.path.parent), suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(ckm.model_dump_json(indent=2))
            os.replace(tmp_name, self.path)
        finally:
            if os.path.exists(tmp_name):
                try:
                    os.unlink(tmp_name)
                except OSError:
                    pass

    def update(
        self, fn: Callable[[CurationKnowledgeModel], None]
    ) -> CurationKnowledgeModel:
        """Load, apply ``fn``, save; retries once on StaleRevisionError."""
        for attempt in range(2):
            ckm = self.load() or CurationKnowledgeModel(
                run_id=self.run_id, dataset_entity=""
            )
            fn(ckm)
            try:
                self.save(ckm)
                return ckm
            except StaleRevisionError:
                if attempt == 1:
                    raise
        raise StaleRevisionError("unreachable")  # pragma: no cover
