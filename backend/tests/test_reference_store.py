"""Tests for ReferenceStore and reference routes (v2 Phase 3, Task 19)."""
import pytest
from fastapi.testclient import TestClient

from app.curation.reference_store import LookupResult, ReferenceStore


def _csv_with_aliases(tmp_path):
    p = tmp_path / "hosts.csv"
    p.write_text("canonical,aliases\nHuman,human|Homo sapiens|H. sapiens\nAvian,avian\n")
    return str(p)


def test_lookup_exact(tmp_path):
    store = ReferenceStore(base_dir=str(tmp_path))
    vocab = store.upload("hosts", _csv_with_aliases(tmp_path))
    result = store.lookup(vocab.id, "Human")
    assert result == LookupResult(found=True, canonical="Human", match_type="exact")


def test_lookup_alias(tmp_path):
    store = ReferenceStore(base_dir=str(tmp_path))
    vocab = store.upload("hosts", _csv_with_aliases(tmp_path))
    result = store.lookup(vocab.id, "Homo sapiens")
    assert result.found is True
    assert result.canonical == "Human"
    assert result.match_type == "alias"


def test_lookup_normalized(tmp_path):
    store = ReferenceStore(base_dir=str(tmp_path))
    vocab = store.upload("hosts", _csv_with_aliases(tmp_path))
    result = store.lookup(vocab.id, "  human  ")  # whitespace + case
    assert result.found is True
    assert result.canonical == "Human"
    assert result.match_type == "normalized"


def test_lookup_miss_returns_structured_result_not_exception(tmp_path):
    store = ReferenceStore(base_dir=str(tmp_path))
    result = store.lookup("nonexistent", "HA")
    assert result == LookupResult(found=False, canonical=None, match_type="none")


def test_bind_column(tmp_path):
    store = ReferenceStore(base_dir=str(tmp_path))
    vocab = store.upload("hosts", _csv_with_aliases(tmp_path))
    store.bind(vocab.id, "host_column")
    loaded = store.load(vocab.id)
    assert "host_column" in loaded.column_bindings


def test_bind_is_idempotent_and_persists(tmp_path):
    store = ReferenceStore(base_dir=str(tmp_path))
    vocab = store.upload("hosts", _csv_with_aliases(tmp_path))
    store.bind(vocab.id, "host_column")
    store.bind(vocab.id, "host_column")
    loaded = store.load(vocab.id)
    assert loaded.column_bindings == ["host_column"]


def test_bind_missing_vocab_raises_keyerror(tmp_path):
    store = ReferenceStore(base_dir=str(tmp_path))
    with pytest.raises(KeyError):
        store.bind("nope", "col")


def test_upload_single_column_has_no_aliases(tmp_path):
    p = tmp_path / "colors.csv"
    p.write_text("canonical\nRed\nBlue\n")
    store = ReferenceStore(base_dir=str(tmp_path))
    vocab = store.upload("colors", str(p))
    assert [e.canonical_value for e in vocab.entries] == ["Red", "Blue"]
    assert all(e.aliases == [] for e in vocab.entries)
    assert store.lookup(vocab.id, "Red").match_type == "exact"


def test_list_returns_saved_vocabularies(tmp_path):
    store = ReferenceStore(base_dir=str(tmp_path))
    v1 = store.upload("hosts", _csv_with_aliases(tmp_path))
    p = tmp_path / "colors.csv"
    p.write_text("canonical\nRed\n")
    v2 = store.upload("colors", str(p))
    assert [v.name for v in store.list()] == ["colors", "hosts"]
    assert {v.id for v in store.list()} == {v1.id, v2.id}


def test_vocab_persisted_across_store_instances(tmp_path):
    store = ReferenceStore(base_dir=str(tmp_path))
    vocab = store.upload("hosts", _csv_with_aliases(tmp_path))
    reopened = ReferenceStore(base_dir=str(tmp_path))
    assert reopened.load(vocab.id).name == "hosts"
    assert reopened.lookup(vocab.id, "H. sapiens").match_type == "alias"


# --- API routes ------------------------------------------------------------


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("LOG_DIR", str(tmp_path / "logs"))
    from app.core.config import get_settings

    get_settings.cache_clear()
    from app.main import create_app

    app = create_app()
    with TestClient(app) as c:
        yield c
    get_settings.cache_clear()


def test_api_upload_bind_list_lookup(client, tmp_path):
    csv_path = tmp_path / "hosts.csv"
    csv_path.write_text("canonical,aliases\nHuman,human|Homo sapiens\n")
    with open(csv_path, "rb") as f:
        resp = client.post(
            "/api/references",
            data={"name": "hosts"},
            files={"file": ("hosts.csv", f, "text/csv")},
        )
    assert resp.status_code == 200
    vocab = resp.json()
    assert vocab["name"] == "hosts"
    assert [e["canonical_value"] for e in vocab["entries"]] == ["Human"]

    vid = vocab["id"]
    resp = client.post(f"/api/references/{vid}/bind", params={"column": "host"})
    assert resp.status_code == 200
    assert resp.json()["column_bindings"] == ["host"]

    resp = client.get("/api/references")
    assert [v["id"] for v in resp.json()] == [vid]

    resp = client.get(f"/api/references/{vid}/lookup", params={"value": "Homo sapiens"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["found"] is True
    assert body["canonical"] == "Human"
    assert body["match_type"] == "alias"


def test_api_lookup_unknown_vocab_returns_structured_miss(client):
    resp = client.get("/api/references/nope/lookup", params={"value": "HA"})
    assert resp.status_code == 200
    assert resp.json() == {"found": False, "canonical": None, "match_type": "none"}


def test_api_bind_unknown_vocab_404(client):
    resp = client.post("/api/references/nope/bind", params={"column": "c"})
    assert resp.status_code == 404
