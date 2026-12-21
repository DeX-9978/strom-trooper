# backend/tests/test_curation_store.py
from app.curation.store import FindingStore
from app.curation.findings import Finding, Correction, Observation

def _finding(fid="F-001"):
    c1 = Correction(id="C-001", finding_id=fid, action="standardize",
                    mapping={"human":"Human"}, reasoning="uniform",
                    correction_confidence=0.99, affected_record_ids=[], status="pending_review")
    c2 = Correction(id="C-002", finding_id=fid, action="standardize",
                    mapping={"human":"Homo sapiens"}, reasoning="scientific",
                    correction_confidence=0.7, affected_record_ids=[], status="pending_review")
    return Finding(id=fid, column="host", issue_type="inconsistent_values",
                   observations=[Observation(value="human", count=32)],
                   evidence="e", issue_confidence=0.9, status="open",
                   proposed_corrections=[c1, c2])

def test_accept_rejects_other_corrections(tmp_path):
    s = FindingStore(run_id="r1", base_dir=str(tmp_path))
    s.add(_finding())
    f = s.accept_correction("F-001", "C-001")
    assert f.proposed_corrections[0].status == "accepted"
    assert f.proposed_corrections[1].status == "rejected"
    assert f.status == "accepted"

def test_reject_reverts_finding_to_open(tmp_path):
    s = FindingStore(run_id="r1", base_dir=str(tmp_path))
    s.add(_finding())
    s.accept_correction("F-001", "C-001")
    f = s.reject_correction("F-001", "C-001")
    assert f.status == "open"

def test_mark_applied(tmp_path):
    s = FindingStore(run_id="r1", base_dir=str(tmp_path))
    s.add(_finding())
    s.accept_correction("F-001", "C-001")
    f = s.mark_applied("F-001", "C-001")
    assert f.status == "applied"
    assert f.proposed_corrections[0].status == "applied"

def test_persist_roundtrip(tmp_path):
    s = FindingStore(run_id="r1", base_dir=str(tmp_path))
    s.add(_finding())
    s.persist()
    s2 = FindingStore(run_id="r1", base_dir=str(tmp_path))
    assert len(s2.list()) == 1
    assert len(s2.get("F-001").proposed_corrections) == 2
