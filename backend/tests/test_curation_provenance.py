"""ProvenanceStore tests (v2 Phase 2, Task 11)."""
from __future__ import annotations

import pytest

from app.curation.provenance import ProvenanceEntry, ProvenanceStore


def _entry(entry_id: str = "e1", record_id: str = "r1", **kw) -> ProvenanceEntry:
    return ProvenanceEntry(
        entry_id=entry_id,
        record_id=record_id,
        column="host",
        original_value="human",
        applied_value="Human",
        reason="standardize casing",
        finding_id="F-001",
        correction_id="C-001",
        run_id="run1",
        **kw,
    )


def test_add_and_list(tmp_path):
    store = ProvenanceStore(run_id="run1", base_dir=str(tmp_path))
    store.add(_entry("e1"))
    store.add(_entry("e2", record_id="r2"))
    entries = store.list()
    assert [e.entry_id for e in entries] == ["e1", "e2"]
    assert entries[0].original_value == "human"
    assert entries[1].applied_value == "Human"


def test_persist_roundtrip(tmp_path):
    store = ProvenanceStore(run_id="run1", base_dir=str(tmp_path))
    store.add(_entry("e1"))
    store.add(_entry("e2", record_id="r2"))
    reloaded = ProvenanceStore(run_id="run1", base_dir=str(tmp_path))
    assert [e.entry_id for e in reloaded.list()] == ["e1", "e2"]


def test_revert_appends_inverse_entry(tmp_path):
    store = ProvenanceStore(run_id="run1", base_dir=str(tmp_path))
    store.add(_entry("e1"))
    store.revert("e1")
    entries = store.list()
    assert len(entries) == 2
    inverse = entries[-1]
    assert inverse.entry_id != "e1"
    assert inverse.original_value == "Human"
    assert inverse.applied_value == "human"
    assert inverse.status == "reverted"


def test_revert_twice_raises(tmp_path):
    store = ProvenanceStore(run_id="run1", base_dir=str(tmp_path))
    store.add(_entry("e1"))
    store.revert("e1")
    with pytest.raises(ValueError):
        store.revert("e1")
