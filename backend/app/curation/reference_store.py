"""ReferenceStore — controlled vocabularies with alias matching (v2 Phase 3, Task 19).

A reference vocabulary is a user-uploaded CSV whose first column holds the
canonical values and whose optional second column holds pipe-separated
aliases. Vocabularies can be bound to dataset columns; the exploration agent
then checks column values against them (Task 21).

Lookups are structured and never raise: a miss — including a missing
vocabulary — returns ``LookupResult(found=False, canonical=None,
match_type="none")``.
"""
from __future__ import annotations

import csv
import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal, Optional
from uuid import uuid4

from pydantic import BaseModel, Field


class ReferenceEntry(BaseModel):
    canonical_value: str
    aliases: list[str] = Field(default_factory=list)


class ReferenceVocabulary(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid4()))
    name: str
    column_bindings: list[str] = Field(default_factory=list)
    entries: list[ReferenceEntry] = Field(default_factory=list)
    source_file: str = ""
    created_at: str = Field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )


class LookupResult(BaseModel):
    found: bool
    canonical: Optional[str] = None
    match_type: Literal["exact", "alias", "normalized", "none"] = "none"


def _norm(value: str) -> str:
    return " ".join(value.split()).lower()


class ReferenceStore:
    """Loads and saves reference vocabularies as JSON under ``references/``."""

    def __init__(self, base_dir: str):
        self.base_dir = Path(base_dir)
        self.dir = self.base_dir / "references"

    # --- persistence ---------------------------------------------------------

    def _path(self, vocab_id: str) -> Path:
        return self.dir / f"{vocab_id}.json"

    def load(self, vocab_id: str) -> ReferenceVocabulary | None:
        path = self._path(vocab_id)
        if not path.exists():
            return None
        try:
            return ReferenceVocabulary.model_validate_json(
                path.read_text(encoding="utf-8")
            )
        except (json.JSONDecodeError, OSError, ValueError):
            return None

    def list(self) -> list[ReferenceVocabulary]:
        if not self.dir.exists():
            return []
        vocabs = []
        for path in sorted(self.dir.glob("*.json")):
            try:
                vocabs.append(
                    ReferenceVocabulary.model_validate_json(
                        path.read_text(encoding="utf-8")
                    )
                )
            except (json.JSONDecodeError, OSError, ValueError):
                continue
        return sorted(vocabs, key=lambda v: v.name)

    def _save(self, vocab: ReferenceVocabulary) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(dir=str(self.dir), suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(vocab.model_dump_json(indent=2))
            os.replace(tmp_name, self._path(vocab.id))
        finally:
            if os.path.exists(tmp_name):
                try:
                    os.unlink(tmp_name)
                except OSError:
                    pass

    # --- operations ----------------------------------------------------------

    def upload(self, name: str, file_path: str) -> ReferenceVocabulary:
        """Parse a CSV into a vocabulary: col 1 = canonical, col 2 = aliases."""
        entries: list[ReferenceEntry] = []
        with open(file_path, newline="", encoding="utf-8-sig") as f:
            reader = csv.reader(f)
            for i, row in enumerate(reader):
                if not row or not any(cell.strip() for cell in row):
                    continue
                canonical = row[0].strip()
                if not canonical:
                    continue
                if i == 0 and canonical.lower() in {"canonical", "canonical_value", "value", "name"}:
                    continue  # header row
                aliases = []
                if len(row) > 1 and row[1].strip():
                    aliases = [
                        a.strip() for a in row[1].split("|") if a.strip()
                    ]
                entries.append(ReferenceEntry(canonical_value=canonical, aliases=aliases))
        vocab = ReferenceVocabulary(name=name, entries=entries, source_file=Path(file_path).name)
        self._save(vocab)
        return vocab

    def bind(self, vocab_id: str, column: str) -> None:
        """Bind the vocabulary to a dataset column (user-confirmed)."""
        vocab = self.load(vocab_id)
        if vocab is None:
            raise KeyError(f"vocabulary {vocab_id!r} not found")
        if column not in vocab.column_bindings:
            vocab.column_bindings.append(column)
            self._save(vocab)

    def lookup(self, vocab_id: str, value: str) -> LookupResult:
        """Try exact → case/whitespace-normalised → alias; never raises."""
        vocab = self.load(vocab_id)
        if vocab is None:
            return LookupResult(found=False, canonical=None, match_type="none")
        if value in {e.canonical_value for e in vocab.entries}:
            return LookupResult(found=True, canonical=value, match_type="exact")
        normalized = _norm(value)
        for entry in vocab.entries:
            if _norm(entry.canonical_value) == normalized:
                return LookupResult(
                    found=True, canonical=entry.canonical_value, match_type="normalized"
                )
        for entry in vocab.entries:
            if value in entry.aliases:
                return LookupResult(
                    found=True, canonical=entry.canonical_value, match_type="alias"
                )
        return LookupResult(found=False, canonical=None, match_type="none")
