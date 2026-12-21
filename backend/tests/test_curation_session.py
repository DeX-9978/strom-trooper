# backend/tests/test_curation_session.py
from app.curation.session import CurationSession
from app.curation.findings import Finding, Observation
import pytest


def _open_finding():
    return Finding(
        id="F-001", column="host", issue_type="inconsistent_values",
        observations=[Observation(value="x", count=1)],
        evidence="e", issue_confidence=0.9,
        status="open", proposed_corrections=[],
    )


def test_session_statuses_are_independent():
    s = CurationSession(
        session_id="s1", dataset_id="d1", dataset_entity="d.csv",
        execution_status="completed", verification_status="partially_verified",
        findings=[], run_id="r1",
    )
    assert s.execution_status == "completed"
    assert s.verification_status == "partially_verified"


def test_session_rejects_pass_with_open_findings():
    with pytest.raises(ValueError, match="open"):
        CurationSession(
            session_id="s1", dataset_id="d1", dataset_entity="d.csv",
            execution_status="completed", verification_status="pass",
            findings=[_open_finding()], run_id="r1",
        )


def test_session_allows_pass_with_no_open_findings():
    s = CurationSession(
        session_id="s1", dataset_id="d1", dataset_entity="d.csv",
        execution_status="completed", verification_status="pass",
        findings=[], run_id="r1",
    )
    assert s.verification_status == "pass"
