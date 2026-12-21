"""Tests for the CurationKnowledgeModel (plan Task 17)."""

import pytest

from app.curation.findings import Correction, Finding, Observation
from app.curation.knowledge_model import (
    ColumnDefinition,
    CurationKnowledgeModel,
    CrossColumnRuleRef,
)
from app.curation.provenance import ProvenanceEntry


def _finding(fid, confidence=0.9, priority=None):
    return Finding(
        id=fid,
        column="host",
        issue_type="inconsistent_values",
        observations=[Observation(value="x", count=1)],
        evidence="e",
        issue_confidence=confidence,
        status="open",
        proposed_corrections=[],
        review_priority=priority,
    )


def _correction(cid, finding_id="f1"):
    return Correction(
        id=cid,
        finding_id=finding_id,
        action="map_value",
        mapping={"x": "y"},
        reasoning="r",
        correction_confidence=0.8,
        affected_record_ids=["rec1"],
    )


def _empty_ckm():
    return CurationKnowledgeModel(
        run_id="r1",
        dataset_entity="test.csv",
        columns=[],
        findings=[],
        corrections=[],
        curation_history=[],
    )


# ----------------------------------------------------------------------
# Plan tests (lines 66-116)
# ----------------------------------------------------------------------


def test_add_finding_idempotent():
    ckm = _empty_ckm()
    f = _finding("f1")
    ckm.add_finding(f)
    ckm.add_finding(f)
    assert len(ckm.findings) == 1


def test_add_finding_increments_revision():
    ckm = _empty_ckm()
    ckm.add_finding(_finding("f1"))
    assert ckm.ckm_revision == 1
    ckm.add_finding(_finding("f1"))  # idempotent: no bump
    assert ckm.ckm_revision == 1
    ckm.add_finding(_finding("f2"))
    assert ckm.ckm_revision == 2


def test_update_finding():
    ckm = _empty_ckm()
    ckm.add_finding(_finding("f1", confidence=0.9))
    updated = ckm.update_finding("f1", issue_confidence=0.5)
    assert updated.issue_confidence == 0.5
    assert ckm.get_finding("f1").issue_confidence == 0.5
    assert ckm.ckm_revision == 2


def test_prioritised_findings_uses_review_priority():
    ckm = _empty_ckm()
    ckm.add_finding(_finding("f_low", confidence=0.9, priority=0.1))
    ckm.add_finding(_finding("f_high", confidence=0.9, priority=0.9))
    ckm.add_finding(_finding("f_mid", confidence=0.9, priority=0.5))
    ids = [f.id for f in ckm.prioritised_findings()]
    assert ids == ["f_high", "f_mid", "f_low"]


def test_prioritised_findings_derived_from_confidence():
    ckm = _empty_ckm()
    ckm.add_finding(_finding("f_certain", confidence=0.95))
    ckm.add_finding(_finding("f_uncertain", confidence=0.3))
    ids = [f.id for f in ckm.prioritised_findings()]
    # lower confidence -> higher derived priority -> first
    assert ids == ["f_uncertain", "f_certain"]


def test_ckm_round_trips_json():
    ckm = _empty_ckm()
    ckm.add_finding(_finding("f1", priority=0.7))
    ckm.add_correction(_correction("c1"))
    ckm.record_execution_result(
        ProvenanceEntry(
            entry_id="e1",
            record_id="rec1",
            column="host",
            original_value="x",
            applied_value="y",
            reason="r",
            finding_id="f1",
            correction_id="c1",
            run_id="r1",
            method="llm_suggested",
            confidence=0.9,
            status="applied",
        )
    )
    restored = CurationKnowledgeModel.model_validate_json(ckm.model_dump_json())
    assert restored == ckm


# ----------------------------------------------------------------------
# Extra coverage
# ----------------------------------------------------------------------


def test_resolve_finding_sets_status_and_bumps_revision():
    ckm = _empty_ckm()
    ckm.add_finding(_finding("f1"))
    rev = ckm.ckm_revision
    resolved = ckm.resolve_finding("f1", "deferred")
    assert resolved.status == "deferred"
    assert ckm.get_finding("f1").status == "deferred"
    assert ckm.ckm_revision == rev + 1


def test_add_correction_idempotent_and_bumps():
    ckm = _empty_ckm()
    c1 = _correction("c1")
    ckm.add_correction(c1)
    assert ckm.ckm_revision == 1
    ckm.add_correction(c1)
    assert len(ckm.corrections) == 1
    assert ckm.ckm_revision == 1
    ckm.add_correction(_correction("c2"))
    assert ckm.ckm_revision == 2


def test_update_correction():
    ckm = _empty_ckm()
    ckm.add_correction(_correction("c1"))
    updated = ckm.update_correction("c1", correction_confidence=0.95)
    assert updated.correction_confidence == 0.95
    assert ckm.get_finding("f1") is None  # unrelated query unaffected
    assert ckm.corrections[0].correction_confidence == 0.95


def test_record_execution_result_appends_and_bumps():
    ckm = _empty_ckm()
    entry = ProvenanceEntry(
        entry_id="e1",
        record_id="rec1",
        column="host",
        original_value="a",
        applied_value="b",
        reason="r",
        finding_id="f1",
        correction_id="c1",
        run_id="r1",
        method="llm_suggested",
        confidence=0.9,
        status="applied",
    )
    rev = ckm.ckm_revision
    ckm.record_execution_result(entry)
    assert ckm.curation_history == [entry]
    assert ckm.ckm_revision == rev + 1


def test_get_finding_and_get_column_missing_return_none():
    ckm = _empty_ckm()
    assert ckm.get_finding("nope") is None
    assert ckm.get_column("nope") is None


def test_get_column_returns_definition():
    ckm = _empty_ckm()
    ckm.columns.append(
        ColumnDefinition(
            name="host",
            description="Host column",
            expected_type="string",
            allowed_values=["a", "b"],
            regex_constraint=None,
            is_unique=True,
            cross_column_rules=[
                CrossColumnRuleRef(rule_id="r1", description="d")
            ],
        )
    )
    col = ckm.get_column("host")
    assert col is not None
    assert col.is_unique is True
    assert col.cross_column_rules[0].rule_id == "r1"
    assert ckm.get_column("other") is None


def test_update_finding_raises_keyerror_when_missing():
    ckm = _empty_ckm()
    with pytest.raises(KeyError):
        ckm.update_finding("missing", issue_confidence=0.1)


def test_update_correction_raises_keyerror_when_missing():
    ckm = _empty_ckm()
    with pytest.raises(KeyError):
        ckm.update_correction("missing", correction_confidence=0.1)


def test_prioritised_findings_tie_breaks_by_issue_type():
    ckm = _empty_ckm()
    f_a = _finding("f_a", confidence=0.9)
    f_b = _finding("f_b", confidence=0.9)
    f_b = f_b.model_copy(update={"issue_type": "missing_values"})
    ckm.add_finding(f_a)
    ckm.add_finding(f_b)
    ids = [f.id for f in ckm.prioritised_findings()]
    # same priority -> alphabetical issue_type: inconsistent_values < missing_values
    assert ids == ["f_a", "f_b"]


def test_nontrivial_ckm_round_trips_json():
    ckm = _empty_ckm()
    ckm.columns.append(
        ColumnDefinition(
            name="host",
            description="d",
            expected_type="string",
            allowed_values=["a"],
            regex_constraint="^a$",
            is_unique=False,
            cross_column_rules=[
                CrossColumnRuleRef(
                    rule_id="r1",
                    description="d",
                    rule_type="implies",
                    columns=["a", "b"],
                    parameters={"x": 1},
                    severity="error",
                )
            ],
        )
    )
    ckm.add_finding(_finding("f1", confidence=0.4, priority=0.8))
    ckm.add_correction(_correction("c1"))
    ckm.record_execution_result(
        ProvenanceEntry(
            entry_id="e1",
            record_id="rec1",
            column="host",
            original_value="a",
            applied_value="b",
            reason="r",
            finding_id="f1",
            correction_id="c1",
            run_id="r1",
            method="llm_suggested",
            confidence=0.9,
            status="applied",
        )
    )
    ckm.resolve_finding("f1", "deferred")
    restored = CurationKnowledgeModel.model_validate_json(ckm.model_dump_json())
    assert restored == ckm
    assert restored.ckm_revision == ckm.ckm_revision
    assert restored.findings[0].status == "deferred"
    assert restored.columns[0].cross_column_rules[0].severity == "error"


def test_column_definition_defaults():
    col = ColumnDefinition(name="c")
    assert col.description == ""
    assert col.expected_type is None
    assert col.allowed_values == []
    assert col.regex_constraint is None
    assert col.is_unique is False
    assert col.cross_column_rules == []


def test_cross_column_rule_ref_defaults():
    ref = CrossColumnRuleRef(rule_id="r1", description="d")
    assert ref.rule_type == ""
    assert ref.columns == []
    assert ref.parameters == {}
    assert ref.severity == "warn"
