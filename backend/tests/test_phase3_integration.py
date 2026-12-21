"""Phase 3 integration test (v2 Phase 3, Task 25).

End-to-end flow across the phase-3 pieces: a reference vocabulary with an
alias feeds ExplorationAgent.check_against_references, the produced findings
land in the CKM (canonical state), deferring one bumps the CKM revision, and
verification surfaces the deferred finding as a ``not_resolved`` warning.
Finally the CKM round-trips losslessly through CKMStore.

Adapted from the plan sketch: the real ``verify`` signature takes
``(run_id, findings, workflow, df_original, df_final, ...)`` (no ConstraintSet
exists), checks are dicts whose ``id`` carries the ``not_resolved_`` prefix,
and the LLM seam is ``app.agents.verification.complete_text``.
"""
import pandas as pd

from app.agents.exploration import ExplorationAgent
from app.agents.schemas import Findings, Workflow
from app.agents.verification import VerificationAgent
from app.curation.ckm_store import CKMStore
from app.curation.knowledge_model import CurationKnowledgeModel
from app.curation.reference_store import ReferenceStore
from app.curation.store import FindingStore


def test_full_phase3_flow(tmp_path, monkeypatch):
    # 1. Upload reference vocab with an alias and bind it to the host column.
    csv = tmp_path / "hosts.csv"
    csv.write_text("canonical,aliases\nHuman,human|Homo sapiens\nAvian,avian\n")
    rstore = ReferenceStore(base_dir=str(tmp_path))
    vocab = rstore.upload("hosts", str(csv))
    rstore.bind(vocab.id, "host")

    # 2. CKM starts empty on disk (revision 0).
    ckm = CurationKnowledgeModel(run_id="r1", dataset_entity="d.csv")
    ckm_store = CKMStore(run_id="r1", base_dir=str(tmp_path))
    ckm_store.save(ckm)

    # 3. Exploration against references: one alias, one invalid value.
    df = pd.DataFrame({"host": ["Human", "Homo sapiens", "UNKNOWN"]})
    agent = ExplorationAgent()
    findings = agent.check_against_references(df, rstore, ckm)
    assert len(findings) == 2
    invalid_f = next(f for f in findings if f.issue_type == "invalid_vocabulary_value")
    assert any(f.issue_type == "non_canonical_value" for f in findings)

    # 4. Findings are in the CKM; saving advances the revision past 0.
    ckm_store.save(ckm)
    rev_after_add = ckm_store.load().ckm_revision
    assert rev_after_add > 0

    # 5. Defer the invalid finding; the CKM revision increments again.
    ckm.resolve_finding(invalid_f.id, "deferred")
    ckm_store.save(ckm)
    assert ckm_store.load().ckm_revision > rev_after_add

    # 6. Verify: the deferred (and open) findings surface as not_resolved warns.
    fstore = FindingStore(run_id="r1", base_dir=str(tmp_path))
    for f in ckm.findings:
        fstore.add(f)

    monkeypatch.setattr(
        "app.agents.verification.complete_text", lambda *a, **kw: '{"checks":[]}'
    )
    report = VerificationAgent().verify(
        "r1",
        Findings(run_id="r1"),
        Workflow(run_id="r1"),
        df,
        df,
        finding_store=fstore,
        df_current=df,
    )
    check_ids = [c["id"] for c in report.checks]
    assert f"not_resolved_{invalid_f.id}" in check_ids
    not_resolved = [c for c in report.checks if c["id"].startswith("not_resolved_")]
    assert not_resolved and all(c["status"] == "warn" for c in not_resolved)

    # 7. CKM round-trips losslessly through the store.
    persisted = ckm_store.load()
    reloaded = CurationKnowledgeModel.model_validate_json(persisted.model_dump_json())
    assert reloaded == persisted
