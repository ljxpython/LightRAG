import asyncio
import hashlib
import hmac
import json
import time
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from starlette.testclient import TestClient

from auth_middleware import KnowledgeTokenVerifier
from gateway_mcp_server import _normalize_contract_doc_id, create_mcp_server
from ingest_service import KnowledgeIngestService
from workspace_manager import TenantWorkspaceManager


def _make_grant(secret: str, values: dict) -> str:
    canonical = json.dumps(
        values, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False
    )
    sig = hmac.new(
        secret.encode("utf-8"),
        f"knowledge-operation-grant\n{canonical}".encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    return json.dumps({"version": 1, "key_id": "knowledge-v1", "values": values, "signature": sig})


def test_cross_machine_upload_staging_and_grant_verification(tmp_path: Path, monkeypatch):
    secret = "test-knowledge-secret-32-chars-ok"
    monkeypatch.setenv("KNOWLEDGE_AUTHORIZATION_SECRET", secret)
    monkeypatch.setenv("DEFAULT_TENANT_ID", "__default")
    monkeypatch.setenv("DEFAULT_PROJECT_ID", "11111111-1111-4111-8111-111111111111")

    mgr = TenantWorkspaceManager(tmp_path)
    verifier = KnowledgeTokenVerifier()
    server = create_mcp_server(workspace_mgr=mgr, token_verifier=verifier)
    app = server.http_app()
    client = TestClient(app)

    payload_bytes = b"# Architecture Spec\n\nSection 1: Overview.\n"
    sha = hashlib.sha256(payload_bytes).hexdigest()
    file_ref = {
        "version": 1,
        "path": f"/workspace/uploads/{sha}.md",
        "file_name": "arch.md",
        "mime_type": "text/markdown",
        "size_bytes": len(payload_bytes),
        "sha256": sha,
    }
    req_id = "kr_" + "a" * 32
    now = int(time.time())
    grant_values = {
        "issuer": "platform-api",
        "audience": "rag-knowledge",
        "operation": "upload",
        "tenant_id": "__default",
        "project_id": "11111111-1111-4111-8111-111111111111",
        "request_id": req_id,
        "sha256": sha,
        "size_bytes": len(payload_bytes),
        "file_name": "arch.md",
        "mime_type": "text/markdown",
        "iat": now,
        "exp": now + 25,
    }
    grant = _make_grant(secret, grant_values)

    # 1. Invalid grant must be rejected with 403
    bad_grant_resp = client.put(
        f"/internal/knowledge/uploads/{req_id}?tenant_id=__default&project_id=11111111-1111-4111-8111-111111111111",
        content=payload_bytes,
        headers={
            "X-Knowledge-File-Ref": json.dumps(file_ref),
            "X-Knowledge-Operation-Grant": _make_grant("wrong-secret", grant_values),
        },
    )
    assert bad_grant_resp.status_code == 403

    # 2. Tampered body must be rejected with 400
    bad_body_resp = client.put(
        f"/internal/knowledge/uploads/{req_id}?tenant_id=__default&project_id=11111111-1111-4111-8111-111111111111",
        content=b"tampered" + payload_bytes[8:],
        headers={
            "X-Knowledge-File-Ref": json.dumps(file_ref),
            "X-Knowledge-Operation-Grant": grant,
        },
    )
    assert bad_body_resp.status_code == 400

    # 3. Valid PUT stages file and returns upload_id
    ok_resp = client.put(
        f"/internal/knowledge/uploads/{req_id}?tenant_id=__default&project_id=11111111-1111-4111-8111-111111111111",
        content=payload_bytes,
        headers={
            "X-Knowledge-File-Ref": json.dumps(file_ref),
            "X-Knowledge-Operation-Grant": grant,
        },
    )
    assert ok_resp.status_code == 200, ok_resp.text
    upload_id = ok_resp.json()["upload_id"]
    assert upload_id.startswith("ku_") and len(upload_id) == 35

    # 4. Retry PUT with same request_id is idempotent
    retry_resp = client.put(
        f"/internal/knowledge/uploads/{req_id}?tenant_id=__default&project_id=11111111-1111-4111-8111-111111111111",
        content=payload_bytes,
        headers={
            "X-Knowledge-File-Ref": json.dumps(file_ref),
            "X-Knowledge-Operation-Grant": grant,
        },
    )
    assert retry_resp.status_code == 200
    assert retry_resp.json()["upload_id"] == upload_id


def test_ingest_service_cross_machine_pending_parse_and_doc_id_mapping(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("MINERU_API_MODE", "official")
    monkeypatch.setenv("MINERU_API_TOKEN", "dummy-token")
    monkeypatch.setenv("LIGHTRAG_PARSER", "pdf:mineru-iP;md:native-R;txt:legacy-F")

    async def _run():
        mgr = TenantWorkspaceManager(tmp_path)
        svc = KnowledgeIngestService(mgr)
        tenant_id = "__default"
        project_id = "proj-cross-machine"

        md_bytes = b"# Section 1\n\nCross-machine LightRAG test body.\n"
        sha = hashlib.sha256(md_bytes).hexdigest()
        file_ref = {
            "version": 1,
            "path": f"/workspace/uploads/{sha}.md",
            "file_name": "guide.md",
            "mime_type": "text/markdown",
            "size_bytes": len(md_bytes),
            "sha256": sha,
        }
        req_id = "kr_" + "b" * 32
        upload_id = svc.stage_upload(tenant_id, project_id, req_id, file_ref, md_bytes)

        fake_rag = MagicMock()
        fake_rag.addon_params = {}
        fake_rag.initialize_storages = AsyncMock(return_value=None)
        fake_rag.finalize_storages = AsyncMock(return_value=None)
        fake_rag.apipeline_enqueue_documents = AsyncMock(return_value="mcp_track_1")
        fake_rag.apipeline_process_enqueue_documents = AsyncMock(return_value=None)
        fake_rag._resolve_source_file_for_parser = lambda fp, **kw: fp
        internal_doc_id = "doc-" + "c" * 32
        fake_rag.doc_status = MagicMock()
        fake_rag.doc_status.get_docs_by_track_id = AsyncMock(
            return_value={internal_doc_id: {"status": "processed"}}
        )
        fake_rag.doc_status.get_docs_by_ids = AsyncMock(
            return_value={internal_doc_id: {"status": "processed"}}
        )

        with patch("ingest_service.LightRAG", return_value=fake_rag), \
             patch("llm_client.unified_llm_func", new=AsyncMock()), \
             patch("llm_client.create_lightrag_embedding_func", return_value=MagicMock()), \
             patch("llm_client.create_lightrag_rerank_func", return_value=None):
            receipt = svc.submit_document(
                tenant_id, project_id, file_ref, staged_upload_id=upload_id
            )
            await asyncio.gather(*list(svc._worker_tasks))

        assert receipt["document_id"] == f"kd_{sha[:32]}"
        # Staged receipt recovery works
        recovered = svc.get_staged_receipt(tenant_id, project_id, req_id)
        assert recovered is not None
        assert recovered["receipt"]["job_id"] == receipt["job_id"]

        # Verify apipeline_enqueue_documents was called with pending_parse + R strategy
        enqueue_kwargs = fake_rag.apipeline_enqueue_documents.call_args.kwargs
        assert enqueue_kwargs["docs_format"] == "pending_parse"
        assert enqueue_kwargs["parse_engine"] == "native"
        assert enqueue_kwargs["process_options"] == "R"

        # Original asset persisted in managed_assets
        saved_asset = tmp_path / tenant_id / project_id / "managed_assets" / "guide.md"
        assert saved_asset.is_file()
        assert saved_asset.read_bytes() == md_bytes

        # Job is ready and kd_xxx <-> internal_doc_id mapping is recorded
        job = svc.get_job_status(receipt["job_id"])
        assert job["status"] == "ready"
        assert job["searchable"] is True
        mapping = svc.tracker.get_doc_mapping(tenant_id, project_id, receipt["document_id"])
        assert mapping["internal_doc_id"] == internal_doc_id
        assert _normalize_contract_doc_id(internal_doc_id, svc, tenant_id, project_id) == receipt["document_id"]

    asyncio.run(_run())
