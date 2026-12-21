# backend/tests/test_curation_findings.py
from app.curation.findings import Finding, Correction, Observation


def test_finding_no_corrections_valid():
    f = Finding(
        id="F-001", column="host", issue_type="inconsistent_values",
        observations=[Observation(value="human", count=32)],
        evidence="Case mismatch", issue_confidence=0.98,
        status="open", proposed_corrections=[],
    )
    assert f.proposed_corrections == []


def test_dual_confidence_independent():
    c = Correction(
        id="C-001", finding_id="F-001", action="standardize",
        mapping={"human": "Human"}, reasoning="uniform casing",
        correction_confidence=0.4, affected_record_ids=["r_a1b2", "r_c3d4"],
        status="pending_review",
    )
    f = Finding(
        id="F-001", column="host", issue_type="inconsistent_values",
        observations=[Observation(value="human", count=2)],
        evidence="e", issue_confidence=0.9,
        status="open", proposed_corrections=[c],
    )
    assert f.issue_confidence == 0.9
    assert f.proposed_corrections[0].correction_confidence == 0.4


def test_correction_round_trips_json():
    c = Correction(
        id="C-002", finding_id="F-001", action="standardize",
        mapping=None, reasoning="r", correction_confidence=0.99,
        affected_record_ids=[], status="pending_review",
    )
    assert Correction.model_validate_json(c.model_dump_json()) == c
