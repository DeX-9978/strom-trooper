"""FindingStore — per-run persistence for v2 curation findings (v2 Phase 2, Task 8).

Backed by ``{base_dir}/runs/{run_id}/findings.json``. Holds the correction
lifecycle: ``pending_review -> accepted -> applied -> (optionally) reverted``.
Accepting one correction rejects the other pending proposals for the same
finding — proposals are mutually exclusive alternatives.
"""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

from app.curation.ckm_store import CKMStore
from app.curation.findings import Correction, Finding


class FindingStore:
    """In-memory dict of findings keyed by id, persisted to a JSON file.

    When ``_ckm_store`` is set, the CKM is the canonical state: ``list()``
    reads from it and every mutation is mirrored into it via the CKM's
    explicit operations (v2 Phase 3, Task 18).
    """

    def __init__(self, run_id: str, base_dir: str, ckm_store: CKMStore | None = None):
        self.run_id = run_id
        self.base_dir = Path(base_dir)
        self.path = self.base_dir / "runs" / run_id / "findings.json"
        self._findings: dict[str, Finding] = {}
        self._ckm_store: CKMStore | None = ckm_store
        if self.path.exists():
            self._load()

    # --- persistence ---------------------------------------------------------

    def _load(self) -> None:
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return
        for item in payload.get("findings", []):
            try:
                finding = Finding.model_validate(item)
            except Exception:  # noqa: BLE001 - skip malformed entries
                continue
            self._findings[finding.id] = finding

    def persist(self) -> None:
        """Atomic write: temp file + os.replace."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {"findings": [f.model_dump() for f in self._findings.values()]}
        fd, tmp_name = tempfile.mkstemp(dir=str(self.path.parent), suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(payload, f, ensure_ascii=False, indent=2)
            os.replace(tmp_name, self.path)
        finally:
            if os.path.exists(tmp_name):
                try:
                    os.unlink(tmp_name)
                except OSError:
                    pass

    # --- CRUD ----------------------------------------------------------------

    def _sync_ckm(self, finding_id: str, **updates) -> None:
        """Mirror a finding mutation into the CKM when one is attached."""
        if self._ckm_store is None:
            return
        self._ckm_store.update(
            lambda ckm: ckm.update_finding(finding_id, **updates)
        )

    def add(self, finding: Finding) -> Finding:
        self._findings[finding.id] = finding
        if self._ckm_store is not None:
            self._ckm_store.update(
                lambda ckm: (
                    ckm.add_finding(finding)
                    if ckm.get_finding(finding.id) is None
                    else ckm.update_finding(
                        finding.id,
                        issue_confidence=finding.issue_confidence,
                        observations=finding.observations,
                        evidence=finding.evidence,
                        review_priority=finding.review_priority,
                        proposed_corrections=finding.proposed_corrections,
                    )
                )
            )
        return finding

    def get(self, finding_id: str) -> Finding | None:
        if self._ckm_store is not None:
            ckm = self._ckm_store.load()
            if ckm is not None:
                return ckm.get_finding(finding_id)
        return self._findings.get(finding_id)

    def list(self) -> list[Finding]:
        if self._ckm_store is not None:
            ckm = self._ckm_store.load()
            if ckm is not None:
                return list(ckm.findings)
        return list(self._findings.values())

    # --- correction lifecycle --------------------------------------------------

    def _correction(self, finding: Finding, correction_id: str) -> Correction:
        for c in finding.proposed_corrections:
            if c.id == correction_id:
                return c
        raise KeyError(f"Correction '{correction_id}' not found on finding '{finding.id}'")

    def accept_correction(self, finding_id: str, correction_id: str) -> Finding:
        """Accept one correction; reject every other still-pending proposal."""
        finding = self._findings[finding_id]
        chosen = self._correction(finding, correction_id)
        for c in finding.proposed_corrections:
            if c.id == correction_id:
                c.status = "accepted"
            elif c.status == "pending_review":
                c.status = "rejected"
        chosen.status = "accepted"
        finding.status = "accepted"
        self._sync_ckm(
            finding_id,
            status="accepted",
            proposed_corrections=finding.proposed_corrections,
        )
        return finding

    def reject_correction(self, finding_id: str, correction_id: str) -> Finding:
        """Reject one correction; the finding reopens if nothing stays accepted."""
        finding = self._findings[finding_id]
        c = self._correction(finding, correction_id)
        c.status = "rejected"
        if not any(x.status == "accepted" for x in finding.proposed_corrections):
            finding.status = "open"
        self._sync_ckm(
            finding_id,
            status=finding.status,
            proposed_corrections=finding.proposed_corrections,
        )
        return finding

    def modify_correction(
        self, finding_id: str, correction_id: str, new_correction: Correction
    ) -> Finding:
        """Replace a correction in place with a caller-supplied full Correction."""
        finding = self._findings[finding_id]
        self._correction(finding, correction_id)  # raises if missing
        new_correction.finding_id = finding.id
        finding.proposed_corrections = [
            new_correction if c.id == correction_id else c
            for c in finding.proposed_corrections
        ]
        self._sync_ckm(
            finding_id, proposed_corrections=finding.proposed_corrections
        )
        return finding

    def mark_applied(self, finding_id: str, correction_id: str) -> Finding:
        """Transition an accepted correction to applied after execution succeeds."""
        finding = self._findings[finding_id]
        c = self._correction(finding, correction_id)
        c.status = "applied"
        finding.status = "applied"
        self._sync_ckm(
            finding_id,
            status="applied",
            proposed_corrections=finding.proposed_corrections,
        )
        return finding

    def mark_intentional(self, finding_id: str) -> Finding:
        finding = self._findings[finding_id]
        finding.status = "intentional"
        if self._ckm_store is not None:
            self._ckm_store.update(
                lambda ckm: ckm.resolve_finding(finding_id, "intentional")
            )
        return finding

    def defer(self, finding_id: str) -> Finding:
        finding = self._findings[finding_id]
        finding.status = "deferred"
        if self._ckm_store is not None:
            self._ckm_store.update(
                lambda ckm: ckm.resolve_finding(finding_id, "deferred")
            )
        return finding
