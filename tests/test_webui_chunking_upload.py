import asyncio
import json
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from chunking_routing import (
    attach_tenant_source_resolver,
    resolve_upload_chunking_directives,
)


def test_resolve_upload_chunking_preserves_multimodal_flags(monkeypatch):
    monkeypatch.setenv("MINERU_API_MODE", "official")
    monkeypatch.setenv("MINERU_API_TOKEN", "dummy-token")
    monkeypatch.setenv("LIGHTRAG_PARSER", "pdf:mineru-iP;md:native-R;txt:legacy-F")

    # auto follows LIGHTRAG_PARSER
    res_auto = resolve_upload_chunking_directives("report.pdf", chunk_strategy="auto")
    assert res_auto.engine == "mineru"
    assert res_auto.process_options == "iP"
    assert res_auto.strategy_key == "paragraph_semantic"

    # explicit strategy R must keep 'i' flag from mineru-iP
    res_r = resolve_upload_chunking_directives(
        "report.pdf",
        chunk_strategy="R",
        chunk_params={"chunk_token_size": 900, "chunk_overlap_token_size": 90},
    )
    assert res_r.engine == "mineru"
    assert res_r.process_options == "iR"
    assert res_r.strategy_key == "recursive_character"
    assert res_r.chunk_options["recursive_character"]["chunk_token_size"] == 900
    assert res_r.chunk_options["recursive_character"]["chunk_overlap_token_size"] == 90

    # P supports drop_references
    res_p = resolve_upload_chunking_directives(
        "notes.txt",
        chunk_strategy="P",
        chunk_params={"chunk_token_size": 1800, "drop_references": True},
    )
    assert res_p.process_options == "P"
    assert res_p.chunk_options["paragraph_semantic"]["chunk_token_size"] == 1800
    assert res_p.chunk_options["paragraph_semantic"]["drop_references"] is True


def test_resolve_upload_chunking_rejects_invalid_params(monkeypatch):
    monkeypatch.setenv("LIGHTRAG_PARSER", "txt:legacy-F")

    # V does not accept chunk_overlap_token_size
    with pytest.raises(ValueError):
        resolve_upload_chunking_directives(
            "notes.txt",
            chunk_strategy="V",
            chunk_params={"chunk_overlap_token_size": 50},
        )

    # overlap >= chunk_token_size must fail
    with pytest.raises(ValueError, match="chunk_overlap_token_size"):
        resolve_upload_chunking_directives(
            "notes.txt",
            chunk_strategy="F",
            chunk_params={"chunk_token_size": 100, "chunk_overlap_token_size": 100},
        )


def test_attach_tenant_source_resolver(tmp_path: Path):
    managed = tmp_path / "managed_assets"
    managed.mkdir()
    sample = managed / "hello.txt"
    sample.write_text("hi", encoding="utf-8")

    class DummyRag:
        def _resolve_source_file_for_parser(self, file_path: str, *, source_file=None, parser_engine=None):
            return f"fallback:{file_path}"

    rag = DummyRag()
    attach_tenant_source_resolver(rag, [managed])
    assert rag._resolve_source_file_for_parser("hello.txt") == str(sample)
    assert rag._resolve_source_file_for_parser("missing.txt") == "fallback:missing.txt"


def test_ops_documents_upload_endpoint(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("LIGHTRAG_PARSER", "txt:legacy-F;md:native-R")
    import run_lightrag_webui_server as srv

    fake_doc_status = MagicMock()
    fake_doc_status.get_doc_by_file_basename = AsyncMock(return_value=None)

    fake_rag = MagicMock()
    fake_rag.addon_params = {}
    fake_rag.doc_status = fake_doc_status
    fake_rag.apipeline_enqueue_documents = AsyncMock(return_value="track-1")
    fake_rag.apipeline_process_enqueue_documents = AsyncMock(return_value=None)
    fake_rag._resolve_source_file_for_parser = lambda fp, **kw: fp

    monkeypatch.setattr(srv, "storage_root", tmp_path)
    monkeypatch.setattr(srv.dynamic_rag_proxy, "ensure_instance", AsyncMock(return_value=fake_rag))

    client = TestClient(srv.app)

    resp = client.post(
        "/ops/documents/upload",
        files={"file": ("arch.txt", b"architecture content", "text/plain")},
        data={
            "chunk_strategy": "P",
            "chunk_params": json.dumps({"chunk_token_size": 1600, "drop_references": True}),
        },
    )
    assert resp.status_code == 200, resp.text
    payload = resp.json()
    assert payload["status"] == "success"
    assert payload["process_options"] == "P"
    assert payload["strategy"] == "paragraph_semantic"
    assert payload["chunk_options"]["paragraph_semantic"]["chunk_token_size"] == 1600
    assert payload["chunk_options"]["paragraph_semantic"]["drop_references"] is True

    saved = tmp_path / "__default" / "11111111-1111-4111-8111-111111111111" / "managed_assets" / "arch.txt"
    assert saved.is_file()
    assert fake_rag.apipeline_enqueue_documents.called
    enqueue_kwargs = fake_rag.apipeline_enqueue_documents.call_args.kwargs
    assert enqueue_kwargs["process_options"] == "P"
    assert enqueue_kwargs["docs_format"] == "pending_parse"

    # Invalid chunk_params returns 422
    bad_resp = client.post(
        "/ops/documents/upload",
        files={"file": ("bad.txt", b"hello", "text/plain")},
        data={
            "chunk_strategy": "V",
            "chunk_params": json.dumps({"chunk_overlap_token_size": 50}),
        },
    )
    assert bad_resp.status_code == 422

    # Duplicate doc returns 409
    fake_doc_status.get_doc_by_file_basename = AsyncMock(return_value=("doc-1", {"status": "processed"}))
    dup_resp = client.post(
        "/ops/documents/upload",
        files={"file": ("arch.txt", b"architecture content", "text/plain")},
        data={"chunk_strategy": "auto"},
    )
    assert dup_resp.status_code == 409


def test_ops_documents_rechunk_endpoint(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("LIGHTRAG_PARSER", "txt:legacy-F;md:native-R")
    import run_lightrag_webui_server as srv

    managed_dir = tmp_path / "__default" / "11111111-1111-4111-8111-111111111111" / "managed_assets"
    managed_dir.mkdir(parents=True)
    src_file = managed_dir / "old_doc.txt"
    src_file.write_text("legacy text content", encoding="utf-8")

    fake_doc_status = MagicMock()
    class _FakeDocRecord:
        status = "processed"
        file_path = "old_doc.txt"

    fake_doc_status.get_docs_by_ids = AsyncMock(
        return_value={"doc-old-1": _FakeDocRecord()}
    )
    fake_full_docs = MagicMock()
    fake_full_docs.get_by_id = AsyncMock(
        return_value={"file_path": "old_doc.txt", "source_file": "old_doc.txt"}
    )

    fake_rag = MagicMock()
    fake_rag.addon_params = {}
    fake_rag.doc_status = fake_doc_status
    fake_rag.full_docs = fake_full_docs
    fake_rag.adelete_by_doc_id = AsyncMock(return_value=None)
    fake_rag.apipeline_enqueue_documents = AsyncMock(return_value="rechunk-1")
    fake_rag.apipeline_process_enqueue_documents = AsyncMock(return_value=None)
    fake_rag._resolve_source_file_for_parser = lambda fp, **kw: fp

    monkeypatch.setattr(srv, "storage_root", tmp_path)
    monkeypatch.setattr(srv.dynamic_rag_proxy, "ensure_instance", AsyncMock(return_value=fake_rag))

    client = TestClient(srv.app)

    # 1. Valid rechunk deletes old doc and re-enqueues with new strategy R
    resp = client.post(
        "/ops/documents/rechunk",
        json={
            "doc_id": "doc-old-1",
            "chunk_strategy": "R",
            "chunk_params": {"chunk_token_size": 750, "chunk_overlap_token_size": 75},
        },
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "success"
    assert body["process_options"] == "R"
    assert body["strategy"] == "recursive_character"
    fake_rag.adelete_by_doc_id.assert_awaited_once_with("doc-old-1")
    assert fake_rag.apipeline_enqueue_documents.called
    assert fake_rag.apipeline_enqueue_documents.call_args.kwargs["process_options"] == "R"

    # 2. Missing source file must return 404 WITHOUT deleting the existing doc
    src_file.unlink()
    fake_rag.adelete_by_doc_id.reset_mock()
    miss_resp = client.post(
        "/ops/documents/rechunk",
        json={"doc_id": "doc-old-1", "chunk_strategy": "P"},
    )
    assert miss_resp.status_code == 404
    assert "source_file_not_found" in miss_resp.json()["detail"]
    fake_rag.adelete_by_doc_id.assert_not_called()
