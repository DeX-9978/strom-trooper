"""ProvenanceStore: append-only JSONL audit trail of every applied cell change.

Each applied correction writes one ProvenanceEntry per changed cell. Reverting
appends an inverse entry (values swapped, status="reverted") rather than
mutating history, so the audit trail stays complete.
"""
from __future__ import annotations

import json
import os
import tempfile
import uuid
from pathlib import Path
from typing import Literal, Optional

from pydantic import BaseModel, Field

EntryMethod = Literal["deterministic", "llm_suggested", "human_modified"]
EntryStatus = Literal["applied", "reverted"]


class ProvenanceEntry(BaseModel):
    entry_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    record_id: str
    column: str
    original_value: Optional[str] = None
    applied_value: Optional[str] = None
    reason: str = ""
    finding_id: Optional[str] = None
    correction_id: Optional[str] = None
    run_id: str
    method: EntryMethod = "deterministic"
    confidence: float = 1.0
    status: EntryStatus = "applied"
    reverts_entry_id: Optional[str] = None
    timestamp: str = Field(default_factory=lambda: __import__("datetime").datetime.now().isoformat())


class ProvenanceStore:
    """Append-only JSONL store at ``{base_dir}/runs/{run_id}/provenance.jsonl``."""

    def __init__(self, run_id: str, base_dir: str):
        self.run_id = run_id
        self.base_dir = Path(base_dir)
        self.path = self.base_dir / "runs" / run_id / "provenance.jsonl"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._entries: list[ProvenanceEntry] = []
        if self.path.exists():
            for line in self.path.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if line:
                    self._entries.append(ProvenanceEntry.model_validate_json(line))

    def add(self, entry: ProvenanceEntry) -> ProvenanceEntry:
        self._entries.append(entry)
        self._append_line(entry)
        return entry

    def list(self) -> list[ProvenanceEntry]:
        return list(self._entries)

    def get(self, entry_id: str) -> Optional[ProvenanceEntry]:
        for entry in reversed(self._entries):
            if entry.entry_id == entry_id:
                return entry
        return None

    def revert(self, entry_id: str) -> ProvenanceEntry:
        entry = self.get(entry_id)
        if entry is None:
            raise KeyError(entry_id)
        if self.is_reverted(entry_id):
            raise ValueError("already reverted")
        inverse = entry.model_copy(
            update={
                "entry_id": str(uuid.uuid4()),
                "original_value": entry.applied_value,
                "applied_value": entry.original_value,
                "status": "reverted",
                "reverts_entry_id": entry_id,
            }
        )
        self.add(inverse)
        return inverse

    def _latest_by_id(self) -> dict[str, ProvenanceEntry]:
        latest: dict[str, ProvenanceEntry] = {}
        for entry in self._entries:
            latest[entry.entry_id] = entry
        return latest

    def is_reverted(self, entry_id: str) -> bool:
        return any(e.reverts_entry_id == entry_id for e in self._entries)

    def persist(self) -> None:
        """Rewrite the file from memory (used after bulk loads)."""
        fd, tmp = tempfile.mkstemp(dir=str(self.path.parent), suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                for entry in self._entries:
                    f.write(entry.model_dump_json() + "\n")
            os.replace(tmp, self.path)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)

    def _append_line(self, entry: ProvenanceEntry) -> None:
        with self.path.open("a", encoding="utf-8") as f:
            f.write(entry.model_dump_json() + "\n")
