"""Hardening tests for the 5 LightRAG gateway_mcp_server fixes."""

from __future__ import annotations

import json
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import MagicMock

import networkx as nx
import pytest
from fastmcp.exceptions import ToolError
from starlette.testclient import TestClient

from auth_middleware import KnowledgeScope, KnowledgeTokenVerifier
from gateway_mcp_server import create_mcp_server, current_scope_ctx
from workspace_manager import TenantWorkspaceManager


def _extract(res) -> dict:
    if hasattr(res, "content") and res.content:
        return json.loads(res.content[0].text)
    if hasattr(res, "structured_content") and res.structured_content:
        return res.structured_content
    return json.loads(str(res))


@pytest.mark.asyncio
async def test_query_tool_exposes_mode_enum_and_description(tmp_path: Path):
    mgr = TenantWorkspaceManager(tmp_path)
    server = create_mcp_server(workspace_mgr=mgr)
    tools = await server.list_tools()
    by_name = {t.name: t for t in tools}
    query_tool = by_name["mcp_query_project_knowledge"]
    mode_schema = query_tool.parameters["properties"]["mode"]
    assert mode_schema["default"] == "mix"
    assert set(mode_schema["enum"]) == {"mix", "local", "global", "naive", "hybrid"}
    assert "naive" in mode_schema.get("description", "")

    tok = current_scope_ctx.set(KnowledgeScope(tenant_id="__default", project_id="p-mode"))
    try:
        with pytest.raises(Exception):
            await server.call_tool(
                "mcp_query_project_knowledge",
                {"query": "test", "mode": "invalid_mode"},
            )
    finally:
        current_scope_ctx.reset(tok)


@pytest.mark.asyncio
async def test_document_ids_filter_expands_pool_before_truncation(tmp_path: Path):
    mgr = TenantWorkspaceManager(tmp_path)
    server = create_mcp_server(workspace_mgr=mgr)
    captured_params = []

    doc_other = "kd_" + "1" * 32
    doc_target = "kd_" + "2" * 32

    chunks = [
        {
            "chunk_id": f"{doc_other}-c{i}",
            "full_doc_id": doc_other,
            "file_path": "other.md",
            "content": f"other content {i}",
        }
        for i in range(9)
    ] + [
        {
            "chunk_id": f"{doc_target}-c10",
            "full_doc_id": doc_target,
            "file_path": "target_policy.md",
            "content": "target policy clause 1",
        },
        {
            "chunk_id": f"{doc_target}-c11",
            "full_doc_id": doc_target,
            "file_path": "target_policy.md",
            "content": "target policy clause 2",
        },
    ]

    fake_rag = MagicMock()

    async def _aquery_data(query, param):
        captured_params.append(param)
        return {"data": {"chunks": chunks[: param.chunk_top_k]}}

    fake_rag.aquery_data = _aquery_data

    @asynccontextmanager
    async def _fake_lease(_tenant_id, _project_id):
        yield fake_rag

    mgr.acquire_read_lease = _fake_lease  # type: ignore[method-assign]
    tok = current_scope_ctx.set(KnowledgeScope(tenant_id="__default", project_id="p-docfilter"))
    try:
        res = await server.call_tool(
            "mcp_query_project_knowledge",
            {"query": "target policy", "top_k": 2, "mode": "naive", "document_ids": [doc_target]},
        )
        payload = _extract(res)
        assert payload["status"] == "ok"
        assert len(payload["sources"]) == 2
        assert all(s["document_id"] == doc_target for s in payload["sources"])
        assert captured_params[0].chunk_top_k >= 40
        assert captured_params[0].mode == "naive"

        await server.call_tool(
            "mcp_query_project_knowledge",
            {"query": "general", "top_k": 2, "mode": "mix"},
        )
        assert captured_params[1].chunk_top_k == 2
    finally:
        current_scope_ctx.reset(tok)


@pytest.mark.asyncio
async def test_aquery_data_exception_does_not_masquerade_as_no_hit(tmp_path: Path):
    mgr = TenantWorkspaceManager(tmp_path)
    server = create_mcp_server(workspace_mgr=mgr)

    fake_rag = MagicMock()

    async def _boom(_query, param):
        raise RuntimeError("vector storage timeout")

    fake_rag.aquery_data = _boom

    @asynccontextmanager
    async def _fake_lease(_tenant_id, _project_id):
        yield fake_rag

    mgr.acquire_read_lease = _fake_lease  # type: ignore[method-assign]
    tok = current_scope_ctx.set(KnowledgeScope(tenant_id="__default", project_id="p-err"))
    try:
        with pytest.raises(ToolError, match="knowledge_retrieval_failed"):
            await server.call_tool(
                "mcp_query_project_knowledge",
                {"query": "报销标准"},
            )
    finally:
        current_scope_ctx.reset(tok)

    client = TestClient(server.http_app(path="/mcp"))
    rest_resp = client.post(
        "/internal/knowledge/query?project_id=p-err",
        json={"query": "报销标准", "mode": "mix"},
    )
    assert rest_resp.status_code == 502
    assert rest_resp.json()["error_code"] == "knowledge_retrieval_failed"


@pytest.mark.asyncio
async def test_knowledge_graph_enforces_depth_and_max_nodes_upper_bounds(tmp_path: Path):
    mgr = TenantWorkspaceManager(tmp_path)
    tenant_id = "__default"
    project_id = "p-graph-cap"
    rev1_dir = mgr.storage_root / tenant_id / project_id / "revisions" / "rev_1"
    rev1_dir.mkdir(parents=True, exist_ok=True)

    g = nx.Graph()
    for i in range(70):
        g.add_node(f"Node_{i}", entity_type="RULE", description=f"Rule {i}")
        if i > 0:
            g.add_edge("Node_0", f"Node_{i}", weight=1.0, description="LINKS_TO")
    nx.write_graphml(g, rev1_dir / "graph_chunk_entity_relation.graphml")
    active = mgr.storage_root / tenant_id / project_id / "active"
    active.symlink_to(Path("revisions") / "rev_1", target_is_directory=True)

    server = create_mcp_server(workspace_mgr=mgr)
    tok = current_scope_ctx.set(KnowledgeScope(tenant_id=tenant_id, project_id=project_id))
    try:
        res = await server.call_tool(
            "mcp_query_knowledge_graph",
            {"entity_name": "Node_0", "depth": 99, "max_nodes": 500},
        )
        payload = _extract(res)
        assert payload["status"] == "ok"
        assert payload["total_nodes"] == 50
        assert len(payload["nodes"]) == 50
    finally:
        current_scope_ctx.reset(tok)

    client = TestClient(server.http_app(path="/mcp"))
    rest_resp = client.get(
        f"/internal/knowledge/graph?project_id={project_id}&entity_name=Node_0&depth=99&max_nodes=500"
    )
    assert rest_resp.status_code == 200
    assert len(rest_resp.json()["nodes"]) == 50


@pytest.mark.asyncio
async def test_missing_scope_fails_closed_unless_explicitly_enabled(tmp_path: Path, monkeypatch):
    monkeypatch.delenv("KNOWLEDGE_MCP_ALLOW_DEFAULT_SCOPE", raising=False)
    mgr = TenantWorkspaceManager(tmp_path)
    verifier = KnowledgeTokenVerifier()
    server = create_mcp_server(workspace_mgr=mgr, token_verifier=verifier)

    for tool_name, args in (
        ("mcp_query_project_knowledge", {"query": ""}),
        ("mcp_list_project_knowledge_documents", {"limit": 5}),
        ("mcp_query_knowledge_graph", {"entity_name": "DOA"}),
        ("mcp_get_project_knowledge_stats", {}),
    ):
        with pytest.raises(ToolError, match="knowledge_scope_missing"):
            await server.call_tool(tool_name, args)

    client = TestClient(server.http_app(path="/mcp"))
    assert client.get("/internal/knowledge/documents").status_code == 401
    assert client.get("/internal/knowledge/stats").status_code == 401
    assert client.get("/internal/knowledge/graph?entity_name=DOA").status_code == 401
    assert client.post("/internal/knowledge/query", json={"query": "DOA"}).status_code == 401

    monkeypatch.setenv("KNOWLEDGE_MCP_ALLOW_DEFAULT_SCOPE", "true")
    res_ok = await server.call_tool("mcp_list_project_knowledge_documents", {"limit": 5})
    assert _extract(res_ok)["status"] == "ok"


def test_rest_routes_and_workspace_meta_sync_project_name(tmp_path: Path, monkeypatch):
    import time
    import jwt

    secret = "test-dynamic-secret-at-least-32-bytes"
    monkeypatch.setenv("KNOWLEDGE_AUTHORIZATION_SECRET", secret)
    mgr = TenantWorkspaceManager(tmp_path)
    verifier = KnowledgeTokenVerifier()
    server = create_mcp_server(workspace_mgr=mgr, token_verifier=verifier)
    client = TestClient(server.http_app(path="/mcp"))

    project_id = "9e3e695a-3d28-432d-960c-6d9d2e8fb91e"
    token = jwt.encode(
        {
            "tenant_id": "__default",
            "project_id": project_id,
            "knowledge_base_id": "kb_" + project_id.replace("-", ""),
            "project_name": "企业智能办公助手验收项目",
            "iss": "platform-api",
            "aud": "rag-service",
            "exp": int(time.time()) + 3600,
        },
        secret,
        algorithm="HS256",
    )
    headers = {"Authorization": f"Bearer {token}"}

    # Calling REST /documents with Bearer JWT containing project_name auto-heals meta.json
    docs_resp = client.get("/internal/knowledge/documents", headers=headers)
    assert docs_resp.status_code == 200
    assert mgr.get_project_meta("__default", project_id)["name"] == "企业智能办公助手验收项目"

    # Explicit POST /internal/knowledge/workspace-meta persists name & description
    meta_resp = client.post(
        "/internal/knowledge/workspace-meta",
        headers=headers,
        json={"name": "企业智能办公助手验收项目", "description": "办公助手全栈验收项目"},
    )
    assert meta_resp.status_code == 200
    meta_saved = mgr.get_project_meta("__default", project_id)
    assert meta_saved["name"] == "企业智能办公助手验收项目"
    assert meta_saved["description"] == "办公助手全栈验收项目"
