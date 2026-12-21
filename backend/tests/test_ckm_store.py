"""Tests for CKMStore and FindingStore CKM delegation (v2 Phase 3, Task 18)."""
from app.curation.ckm_store import CKMStore, StaleRevisionError
from app.curation.findings import Finding, Observation
from app.curation.knowledge_model import CurationKnowledgeModel


def _ckm(run_id="r1"):
    return CurationKnowledgeModel(
        run_id=run_id, dataset_entity="d.csv",
        columns=[], findings=[], corrections=[], curation_history=[],
    )


def _finding(fid="F-1"):
    return Finding(
        id=fid, column="x", issue_type="inconsistent_values",
        observations=[Observation(value="v", count=1)],
        evidence="e", issue_confidence=0.5, status="open", proposed_corrections=[],
    )


def test_ckm_store_roundtrip(tmp_path):
    store = CKMStore(run_id="r1", base_dir=str(tmp_path))
    assert store.load() is None
    ckm = _ckm()
    store.save(ckm)
    assert store.load() == ckm


def test_ckm_store_stale_revision_raises(tmp_path):
    store = CKMStore(run_id="r1", base_dir=str(tmp_path))
    store.save(_ckm())
    # Simulate two callers loading the same version and both trying to save
    ckm_a = store.load()
    ckm_b = store.load()
    ckm_a.add_finding(_finding("F-1"))
    store.save(ckm_a)  # first writer succeeds
    ckm_b.add_finding(_finding("F-1"))
    import pytest
    with pytest.raises(StaleRevisionError):
        store.save(ckm_b)  # second writer must fail


def test_ckm_store_equal_revision_rejected(tmp_path):
    store = CKMStore(run_id="r1", base_dir=str(tmp_path))
    store.save(_ckm())
    ckm = store.load()
    import pytest
    with pytest.raises(StaleRevisionError):
        store.save(ckm)  # equal revision is rejected — saves must advance
    ckm.ckm_revision = 1
    store.save(ckm)
    assert store.load().ckm_revision == 1


def test_ckm_store_update_applies_and_saves(tmp_path):
    store = CKMStore(run_id="r1", base_dir=str(tmp_path))
    store.save(_ckm())

    def mutate(ckm):
        ckm.add_finding(_finding("F-9"))

    result = store.update(mutate)
    assert result.ckm_revision == 1
    assert store.load().get_finding("F-9") is not None


def test_ckm_store_update_retries_on_stale(tmp_path):
    store = CKMStore(run_id="r1", base_dir=str(tmp_path))
    store.save(_ckm())
    state = {"rival_saved": False}

    def mutate(ckm):
        ckm.add_finding(_finding("F-1"))
        # Simulate a concurrent writer bumping the disk between load and save
        if not state["rival_saved"]:
            state["rival_saved"] = True
            rival = store.load()
            rival.add_finding(_finding("F-rival"))
            store.save(rival)

    result = store.update(mutate)
    # First save is rejected (rival advanced disk to rev 1); the retry
    # reloads, re-applies, and lands on top of the rival's revision.
    assert result.ckm_revision == 2
    assert store.load().get_finding("F-1") is not None
    assert store.load().get_finding("F-rival") is not None


def test_finding_store_delegates_to_ckm(tmp_path):
    from app.curation.store import FindingStore

    fs = FindingStore(run_id="r1", base_dir=str(tmp_path))
    fs._ckm_store = CKMStore(run_id="r1", base_dir=str(tmp_path))
    fs._ckm_store.save(_ckm())

    fs.add(_finding("F-1"))
    ckm = fs._ckm_store.load()
    assert ckm.get_finding("F-1") is not None
    assert ckm.ckm_revision == 1

    fs.defer("F-1")
    assert fs._ckm_store.load().get_finding("F-1").status == "deferred"

    fs.mark_intentional("F-1")
    assert fs._ckm_store.load().get_finding("F-1").status == "intentional"

    # list() reads from the CKM
    assert [f.id for f in fs.list()] == ["F-1"]


def test_finding_store_without_ckm_store_unchanged(tmp_path):
    from app.curation.store import FindingStore

    fs = FindingStore(run_id="r1", base_dir=str(tmp_path))
    fs.add(_finding("F-1"))
    assert [f.id for f in fs.list()] == ["F-1"]
    fs.defer("F-1")
    assert fs.get("F-1").status == "deferred"
    fs.persist()
    fs2 = FindingStore(run_id="r1", base_dir=str(tmp_path))
    assert fs2.get("F-1").status == "deferred"
