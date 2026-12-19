"""Production FastMCP Knowledge Gateway for LightRAG (8 Core Tools Platform Suite).

Exposes FastMCP 4.1.0 endpoints strictly matching platform contracts with 100% backward compatibility:
1. mcp_query_project_knowledge (supports sources_version=1|2, query modes: hybrid/local/global/naive/mix, doc filtering, conversation history)
2. mcp_list_project_knowledge_documents (paginated document catalog)
3. mcp_get_project_knowledge_document_status (document readiness probe)
4. mcp_submit_project_knowledge_document (platform managed document ingest)
5. mcp_get_project_knowledge_ingest_job (idempotent job query)
6. mcp_query_knowledge_graph (subgraph relational exploration for reasoning agents)
7. mcp_delete_project_knowledge_document (safe document pruning with CAS atomic activation)
8. mcp_get_project_knowledge_stats (full observability & storage health metrics)

Features:
- Bearer Token & Scope authentication (runtime-service / platform-api compatible)
- Multi-tenant directory isolation (TenantWorkspaceManager)
- Reader lease tracking and graceful drain
- Docling multimodal locator resolver (page/slide/unknown units)
- Candidate sandbox indexing with zero-lock POSIX CAS activation
- Subgraph BFS traversal via NetworkX
- Absolute path sanitization (prevents host path disclosure)
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
from pathlib import Path
import re
import sys
from typing import Annotated, Any, Dict, List, Literal, Optional
import uuid
from contextvars import ContextVar

import time
from datetime import datetime, timezone
from dotenv import load_dotenv
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.middleware import Middleware
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.middleware.cors import CORSMiddleware
from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from pydantic import Field
from lightrag import QueryParam

# Repo root initialization
repo_root = Path(__file__).resolve().parent
if str(repo_root) not in sys.path:
    sys.path.insert(0, str(repo_root))

load_dotenv(repo_root / ".env")

from auth_middleware import KnowledgeScope, KnowledgeTokenVerifier
from graph_explorer import GraphExplorer
from ingest_service import KnowledgeIngestService, MIME_EXT, validate_file_ref
from locator_resolver import LocatorResolver
from workspace_manager import TenantWorkspaceManager, apply_workspace_namespace_patch
apply_workspace_namespace_patch()
from image_vlm_parser import register_image_vlm_engine
from telemetry_tracer import trace_mcp_tool

register_image_vlm_engine()

logger = logging.getLogger("fastmcp_gateway")

current_scope_ctx: ContextVar[Optional[KnowledgeScope]] = ContextVar("current_scope_ctx", default=None)


class ScopeExtractorMiddleware(BaseHTTPMiddleware):
    def __init__(self, app, verifier: KnowledgeTokenVerifier, mgr: TenantWorkspaceManager):
        super().__init__(app)
        self.verifier = verifier
        self.mgr = mgr

    async def dispatch(self, request: Request, call_next):
        auth_header = request.headers.get("authorization", "")
        token = ""
        if auth_header.lower().startswith("bearer "):
            token = auth_header[7:].strip()

        scope = None
        if token:
            scope = self.verifier.verify_token(token)

        if scope is None:
            t_param = request.query_params.get("tenant_id")
            p_param = request.query_params.get("project_id")
            name_param = request.query_params.get("project_name") or request.query_params.get("name")
            if t_param and p_param:
                scope = KnowledgeScope(tenant_id=t_param, project_id=p_param, project_name=name_param)

        if scope and scope.project_name and scope.project_name.strip():
            try:
                self.mgr.save_project_meta(scope.tenant_id, scope.project_id, name=scope.project_name.strip())
            except Exception:
                pass

        token_ctx = current_scope_ctx.set(scope)
        try:
            return await call_next(request)
        finally:
            current_scope_ctx.reset(token_ctx)


def _extract_doc_info(item: Any) -> Dict[str, Any]:
    if isinstance(item, tuple) and len(item) >= 2:
        doc_id = str(item[0])
        val = item[1]
    elif isinstance(item, dict):
        doc_id = str(item.get("id") or item.get("doc_id") or "")
        val = item
    else:
        doc_id = str(getattr(item, "id", "") or getattr(item, "doc_id", ""))
        val = item

    file_path = getattr(val, "file_path", None) if not isinstance(val, dict) else val.get("file_path")
    metadata = getattr(val, "metadata", None) if not isinstance(val, dict) else val.get("metadata")
    if not isinstance(metadata, dict):
        metadata = {}
    content_summary = getattr(val, "content_summary", "") if not isinstance(val, dict) else val.get("content_summary", "")
    raw_status = getattr(val, "status", "ready") if not isinstance(val, dict) else val.get("status", "ready")
    chunks_count = getattr(val, "chunks_count", 0) if not isinstance(val, dict) else val.get("chunks_count", 0)
    content_length = getattr(val, "content_length", 0) if not isinstance(val, dict) else val.get("content_length", 0)
    updated_at = getattr(val, "updated_at", None) if not isinstance(val, dict) else val.get("updated_at")

    filename = ""
    if file_path and file_path != "unknown_source":
        filename = Path(file_path).name
    elif metadata.get("source_file"):
        filename = Path(metadata["source_file"]).name
    elif content_summary:
        m = re.search(r"Title:\s*([^\r\n]+)", content_summary)
        if m:
            filename = m.group(1).strip()
        else:
            m_draw = re.search(r'path="([^"]+)"', content_summary)
            if m_draw:
                filename = Path(m_draw.group(1)).name
    if not filename:
        filename = f"document_{doc_id[:8]}"

    status_str = str(raw_status or "ready").lower()
    status = "ready" if status_str in ("processed", "ready") else status_str

    return {
        "document_id": doc_id,
        "filename": filename,
        "status": status,
        "chunks_count": chunks_count,
        "content_length": content_length,
        "updated_at": str(updated_at) if updated_at else None,
    }


def build_default_workspace_manager() -> TenantWorkspaceManager:
    storage_root = os.environ.get(
        "KNOWLEDGE_STORAGE_ROOT", str(repo_root / "sandbox_storage")
    )
    return TenantWorkspaceManager(Path(storage_root))



def _canonical_json(value: Any) -> str:
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False
    )


def _verify_operation_grant(
    grant_header: str,
    secret: str,
    scope: KnowledgeScope,
    *,
    expected_operation: str,
    expected_request_id: Optional[str] = None,
    expected_ref: Optional[Dict[str, Any]] = None,
) -> Optional[Dict[str, Any]]:
    """Verifies platform-api HMAC KnowledgeOperationGrant envelope when secret is configured."""
    if not secret:
        return None
    if not grant_header:
        raise ValueError("knowledge_upload_denied")
    try:
        envelope = json.loads(grant_header)
    except Exception as exc:
        raise ValueError("knowledge_upload_denied") from exc
    if (
        not isinstance(envelope, dict)
        or envelope.get("version") != 1
        or not isinstance(envelope.get("values"), dict)
        or not isinstance(envelope.get("signature"), str)
    ):
        raise ValueError("knowledge_upload_denied")

    values = envelope["values"]
    expected_sig = hmac.new(
        secret.encode("utf-8"),
        f"knowledge-operation-grant\n{_canonical_json(values)}".encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    if not hmac.compare_digest(envelope["signature"], expected_sig):
        raise ValueError("knowledge_upload_denied")

    now = time.time()
    iat = values.get("iat")
    exp = values.get("exp")
    if (
        values.get("issuer") != "platform-api"
        or values.get("audience") != "rag-knowledge"
        or values.get("operation") != expected_operation
        or type(iat) is not int
        or type(exp) is not int
        or iat > now + 5
        or now >= exp
        or exp - iat > 30
    ):
        raise ValueError("knowledge_upload_denied")

    if values.get("tenant_id") != scope.tenant_id or str(values.get("project_id")) != str(scope.project_id):
        raise ValueError("knowledge_upload_denied")
    if expected_request_id and values.get("request_id") != expected_request_id:
        raise ValueError("knowledge_upload_denied")
    if expected_ref is not None:
        for key in ("sha256", "size_bytes", "file_name", "mime_type"):
            if values.get(key) != expected_ref.get(key):
                raise ValueError("knowledge_upload_denied")
    return values


def _normalize_contract_doc_id(
    raw_doc_id: str,
    ingest_service: KnowledgeIngestService,
    tenant_id: str,
    project_id: str,
) -> str:
    """Ensures document_id returned in _Source conforms strictly to ^kd_[a-f0-9]{32}$."""
    if re.fullmatch(r"kd_[a-f0-9]{32}", raw_doc_id or ""):
        return raw_doc_id
    mapping = ingest_service.tracker.get_doc_mapping(tenant_id, project_id, raw_doc_id)
    if mapping and re.fullmatch(r"kd_[a-f0-9]{32}", mapping.get("document_id") or ""):
        return mapping["document_id"]
    m_doc = re.fullmatch(r"doc-([a-f0-9]{32})", raw_doc_id or "")
    if m_doc:
        return f"kd_{m_doc.group(1)}"
    digest = hashlib.sha256((raw_doc_id or "unknown").encode("utf-8")).hexdigest()[:32]
    return f"kd_{digest}"


def _allow_default_scope(explicit: Optional[bool] = None) -> bool:
    if explicit is not None:
        return bool(explicit)
    raw = os.getenv("KNOWLEDGE_MCP_ALLOW_DEFAULT_SCOPE", "false").strip().lower()
    return raw in {"1", "true", "yes", "on"}


def create_mcp_server(
    workspace_mgr: Optional[TenantWorkspaceManager] = None,
    token_verifier: Optional[KnowledgeTokenVerifier] = None,
    name: str = "knowledge-gateway",
    allow_default_scope: Optional[bool] = None,
) -> FastMCP:
    """Creates a production FastMCP server instance for platform knowledge integration."""
    mgr = workspace_mgr or build_default_workspace_manager()
    verifier = token_verifier or KnowledgeTokenVerifier()
    locator_resolver = LocatorResolver(repo_root)
    ingest_service = KnowledgeIngestService(mgr)
    graph_explorer = GraphExplorer(mgr.storage_root)

    server = FastMCP(name=name)

    def _get_current_scope() -> KnowledgeScope:
        """Resolves target tenant and project from FastMCP HTTP request, token or defaults."""
        try:
            from fastmcp.server.dependencies import get_http_headers, get_http_request
            headers = get_http_headers(include_all=True)
            auth_header = headers.get("authorization", "")
            token = ""
            if auth_header.lower().startswith("bearer "):
                token = auth_header[7:].strip()
            if token:
                sc = verifier.verify_token(token)
                if sc:
                    if sc.project_name and sc.project_name.strip():
                        try:
                            curr_meta = mgr.get_project_meta(sc.tenant_id, sc.project_id)
                            if curr_meta.get("name") != sc.project_name.strip():
                                mgr.save_project_meta(
                                    sc.tenant_id,
                                    sc.project_id,
                                    name=sc.project_name.strip(),
                                    code=curr_meta.get("code"),
                                    description=curr_meta.get("description", ""),
                                )
                        except Exception:
                            pass
                    logger.info(f"Resolved scope from FastMCP headers: {sc}")
                    return sc
            try:
                req = get_http_request()
                if req:
                    t_param = req.query_params.get("tenant_id") or "__default"
                    p_param = req.query_params.get("project_id")
                    name_param = req.query_params.get("project_name") or req.query_params.get("name")
                    if p_param:
                        if name_param and name_param.strip():
                            try:
                                mgr.save_project_meta(t_param, p_param, name=name_param.strip())
                            except Exception:
                                pass
                        sc = KnowledgeScope(tenant_id=t_param, project_id=p_param, project_name=name_param)
                        logger.info(f"Resolved scope from FastMCP query params: {sc}")
                        return sc
            except Exception:
                pass
        except Exception as e:
            logger.debug(f"Unable to extract scope from FastMCP HTTP context: {e}")

        sc = current_scope_ctx.get()
        if sc:
            logger.info(f"Resolved scope from ContextVar: {sc}")
            return sc

        if _allow_default_scope(allow_default_scope):
            default_sc = verifier.resolve_default_or_first_scope()
            logger.warning(f"Explicit dev default scope enabled: {default_sc}")
            return default_sc
        raise ToolError(
            "knowledge_scope_missing: Authorization Bearer token or scope context is required"
        )

    # 1. Query Tool (Enhanced with mode, document filtering, history)
    @server.tool(annotations={"readOnlyHint": True})
    @trace_mcp_tool(tool_name="mcp_query_project_knowledge", span_type="RETRIEVER")
    async def mcp_query_project_knowledge(
        query: str,
        top_k: int = 8,
        sources_version: int = 1,
        mode: Annotated[
            Literal["mix", "local", "global", "naive", "hybrid"],
            Field(
                description=(
                    "Retrieval mode: mix (default, KG+vector hybrid for multi-rule reasoning), "
                    "naive (fast vector chunk lookup for direct factual queries), "
                    "local (entity-focused), global (theme summary), hybrid (local+global)."
                )
            ),
        ] = "mix",
        document_ids: Optional[List[str]] = None,
        history_messages: Optional[List[Dict[str, str]]] = None,
    ) -> Dict[str, Any]:
        """Query project knowledge base with structured sources and locator support.

        Conforms strictly to ai-agent-platform _Result / _ResultV2 schema while
        enabling deep multi-turn reasoning and precise document scope filtering.
        """
        scope = _get_current_scope()
        query = (query or "").strip()
        if not query or len(query) > 2000:
            out = {"status": "no_hit", "sources": []}
            if sources_version == 2:
                out["sources_version"] = 2
            return out

        desired_top_k = max(1, min(int(top_k), 8))
        kg_top_k = max(1, int(os.getenv("MCP_KG_TOP_K", "40")))
        enable_rerank = os.getenv("MCP_ENABLE_RERANK", "true").strip().lower() not in ("0", "false", "no", "off")

        # Sanitize query mode (default aligned to benchmark-verified "mix")
        valid_modes = {"hybrid", "local", "global", "naive", "mix"}
        target_mode = mode if mode in valid_modes else "mix"

        # Normalize document_ids filter BEFORE retrieval so chunk_top_k expansion prevents premature no_hit
        allowed_docs: Optional[set[str]] = None
        if document_ids:
            cleaned_ids = [str(did).strip() for did in document_ids if str(did).strip()]
            if cleaned_ids:
                allowed_docs = set()
                for did in cleaned_ids:
                    allowed_docs.add(did)
                    mapping = ingest_service.tracker.get_doc_mapping(
                        scope.tenant_id, scope.project_id, did
                    )
                    if mapping:
                        if mapping.get("document_id"):
                            allowed_docs.add(mapping["document_id"])
                        if mapping.get("internal_doc_id"):
                            allowed_docs.add(mapping["internal_doc_id"])

        # Expand retrieval candidate pool when document filtering is active before applying desired_top_k cap
        retrieval_chunk_top_k = (
            min(64, max(desired_top_k * 6, 40)) if allowed_docs else desired_top_k
        )

        # Prepare conversation history for LightRAG 1.5.8
        conv_hist = history_messages if isinstance(history_messages, list) else []

        try:
            async with mgr.acquire_read_lease(scope.tenant_id, scope.project_id) as rag:
                param = QueryParam(
                    mode=target_mode,
                    top_k=kg_top_k,
                    chunk_top_k=retrieval_chunk_top_k,
                    enable_rerank=enable_rerank,
                    conversation_history=conv_hist,
                )
                res = await rag.aquery_data(query, param=param)
        except Exception as e:
            logger.error(f"Error querying LightRAG engine: {e}", exc_info=True)
            raise ToolError(
                json.dumps(
                    {
                        "code": "knowledge_retrieval_failed",
                        "message": "Knowledge engine query failed",
                    }
                )
            ) from e

        chunks = res.get("data", {}).get("chunks", [])
        synthesized_response = res.get("data", {}).get("response") or res.get("response")

        sources: List[Dict[str, Any]] = []
        seen = set()
        retrieval_id = uuid.uuid4().hex[:12]

        for idx, c in enumerate(chunks):
            content = (c.get("content") or "").strip()
            if not content:
                continue
            raw_chunk_id = c.get("chunk_id") or f"chunk-{idx}"
            chunk_id = re.sub(r"[^A-Za-z0-9_.:-]", "_", raw_chunk_id)[:128] or f"chunk-{idx}"
            if chunk_id in seen:
                continue
            seen.add(chunk_id)

            file_path = c.get("file_path") or "document.pdf"
            raw_doc_id = c.get("full_doc_id") or "kd_00000000000000000000000000000000"
            if chunk_id.startswith("kd_"):
                raw_doc_id = chunk_id.split("-")[0]

            doc_id = _normalize_contract_doc_id(
                raw_doc_id, ingest_service, scope.tenant_id, scope.project_id
            )

            # Document filtering
            if allowed_docs is not None and raw_doc_id not in allowed_docs and doc_id not in allowed_docs:
                continue

            # Title sanitization: Must match platform regex r"^\[\d{1,2}\] [^/\\\r\n]{1,160}$"
            base_name = Path(file_path).name.replace("/", "_").replace("\\", "_")
            source_num = len(sources) + 1
            title = f"[{source_num}] {base_name}"[:160]

            src_item: Dict[str, Any] = {
                "source_id": f"{retrieval_id}-{source_num}",
                "document_id": doc_id,
                "chunk_id": chunk_id,
                "title": title,
                "kind": "knowledge",
                "preview": content[:800],
                "truncated": len(content) > 800,
            }

            if sources_version == 2:
                src_item["locator"] = locator_resolver.resolve_locator(
                    doc_id, file_path, content
                )

            sources.append(src_item)
            if len(sources) >= desired_top_k:
                break

        out: Dict[str, Any] = {
            "status": "ok" if sources else "no_hit",
            "sources": sources,
        }
        if synthesized_response:
            out["response"] = synthesized_response
        if sources_version == 2:
            out["sources_version"] = 2
        return out

    # 2. List Documents Tool
    @server.tool(annotations={"readOnlyHint": True})
    async def mcp_list_project_knowledge_documents(
        limit: int = 20,
    ) -> Dict[str, Any]:
        """Lists managed documents in the project knowledge base."""
        limit = max(1, min(int(limit), 100))
        scope = _get_current_scope()

        documents = []
        total_count = 0
        try:
            async with mgr.acquire_read_lease(scope.tenant_id, scope.project_id) as rag:
                if hasattr(rag, "doc_status") and rag.doc_status is not None:
                    docs_tuple = await rag.doc_status.get_docs_paginated(
                        page=1,
                        page_size=limit,
                        sort_field="updated_at",
                        sort_direction="desc",
                    )
                    docs_list, total_count = docs_tuple
                    for item in docs_list:
                        info = _extract_doc_info(item)
                        doc_entry: Dict[str, Any] = {
                            "document_id": info["document_id"],
                            "filename": info["filename"],
                            "status": info["status"],
                        }
                        if info.get("chunks_count") is not None:
                            doc_entry["chunks_count"] = info["chunks_count"]
                        if info.get("content_length") is not None:
                            doc_entry["content_length"] = info["content_length"]
                        if info.get("updated_at"):
                            doc_entry["updated_at"] = info["updated_at"]
                        documents.append(doc_entry)
        except Exception as e:
            logger.warning(f"Failed to query doc_status for scope {scope}: {e}", exc_info=True)

        # Fallback to managed_assets only if doc_status returned zero documents
        if not documents:
            project_dir = mgr.get_project_dir(scope.tenant_id, scope.project_id)
            managed_dir = project_dir / "managed_assets"
            if managed_dir.exists():
                for f in sorted(managed_dir.iterdir()):
                    if f.is_file() and not f.name.startswith("."):
                        documents.append(
                            {
                                "document_id": f"kd_{uuid.uuid5(uuid.NAMESPACE_DNS, f.name).hex[:32]}",
                                "filename": f.name,
                                "status": "ready",
                            }
                        )
                    if len(documents) >= limit:
                        break
            total_count = len(documents)

        return {"status": "ok", "total": total_count, "documents": documents}

    # 3. Document Status Tool
    @server.tool(annotations={"readOnlyHint": True})
    async def mcp_get_project_knowledge_document_status(
        document_id: str,
    ) -> Dict[str, Any]:
        """Returns indexing status of a specific document."""
        scope = _get_current_scope()
        doc_id = (document_id or "").strip()
        lookup_ids = [doc_id]
        mapping = ingest_service.tracker.get_doc_mapping(scope.tenant_id, scope.project_id, doc_id)
        if mapping and mapping.get("internal_doc_id") and mapping["internal_doc_id"] not in lookup_ids:
            lookup_ids.append(mapping["internal_doc_id"])
        status_val = "ready"
        try:
            async with mgr.acquire_read_lease(scope.tenant_id, scope.project_id) as rag:
                if hasattr(rag, "doc_status") and rag.doc_status is not None:
                    if hasattr(rag.doc_status, "get_docs_by_ids"):
                        found = await rag.doc_status.get_docs_by_ids(lookup_ids)
                        if found:
                            for lid in lookup_ids:
                                if lid in found:
                                    raw = str(found[lid].get("status", "ready")).lower()
                                    status_val = "ready" if raw in ("processed", "ready") else raw
                                    break
                    elif hasattr(rag.doc_status, "get_full_docs_by_ids"):
                        found = await rag.doc_status.get_full_docs_by_ids(lookup_ids)
                        if found:
                            raw = str(found[0].get("status", "ready")).lower()
                            status_val = "ready" if raw in ("processed", "ready") else raw
        except Exception as e:
            logger.warning(f"Failed to probe doc status for {doc_id}: {e}")
        return {
            "status": "ok",
            "document_id": doc_id,
            "overall_status": status_val,
        }

    # 4. Ingest Submit Tool
    @server.tool(
        annotations={
            "readOnlyHint": False,
            "destructiveHint": False,
            "idempotentHint": True,
            "openWorldHint": False,
        }
    )
    async def mcp_submit_project_knowledge_document(
        file_ref: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Submits a platform managed file upload for asynchronous indexing."""
        scope = _get_current_scope()
        if isinstance(file_ref, dict):
            proj_name = (
                file_ref.get("project_name")
                or file_ref.get("metadata", {}).get("project_name")
            )
            if proj_name and isinstance(proj_name, str) and proj_name.strip():
                try:
                    mgr.save_project_meta(scope.tenant_id, scope.project_id, name=proj_name.strip())
                except Exception as e:
                    logger.warning(f"Failed to auto-heal project meta on submit: {e}")

        upload_id = ""
        grant_header = ""
        try:
            from fastmcp.server.dependencies import get_http_headers
            http_headers = get_http_headers(include_all=True) or {}
            upload_id = (http_headers.get("x-knowledge-upload-id") or "").strip()
            grant_header = (http_headers.get("x-knowledge-operation-grant") or "").strip()
        except Exception:
            pass

        if upload_id:
            staged = ingest_service.get_staged_upload(scope.tenant_id, scope.project_id, upload_id)
            if not staged:
                return {"status": "error", "error_code": "invalid_upload_id"}
            if verifier.dynamic_secret:
                try:
                    _verify_operation_grant(
                        grant_header,
                        verifier.dynamic_secret,
                        scope,
                        expected_operation="upload",
                        expected_request_id=staged["request_id"],
                        expected_ref=file_ref if isinstance(file_ref, dict) else None,
                    )
                except ValueError as ve:
                    return {"status": "error", "error_code": str(ve)}

        try:
            receipt = ingest_service.submit_document(
                scope.tenant_id,
                scope.project_id,
                file_ref,
                staged_upload_id=upload_id or None,
            )
            return receipt
        except ValueError as ve:
            return {
                "status": "error",
                "error_code": str(ve),
            }

    # 5. Ingest Job Query Tool
    @server.tool(annotations={"readOnlyHint": True})
    async def mcp_get_project_knowledge_ingest_job(
        job_id: str,
    ) -> Dict[str, Any]:
        """Queries status of an ongoing or completed document ingestion job."""
        job = ingest_service.get_job_status(job_id)
        if not job:
            return {
                "status": "failed",
                "error_code": "job_not_found",
            }
        return job

    # 6. Knowledge Graph Exploration Tool [NEW]
    @server.tool(annotations={"readOnlyHint": True})
    @trace_mcp_tool(tool_name="mcp_query_knowledge_graph", span_type="RETRIEVER")
    async def mcp_query_knowledge_graph(
        entity_name: str,
        depth: Annotated[int, Field(description="Neighborhood traversal depth, clamped to 1..3")] = 1,
        max_nodes: Annotated[int, Field(description="Maximum subgraph nodes returned, clamped to 1..50")] = 30,
    ) -> Dict[str, Any]:
        """Explores N-degree relational neighborhood around a target entity in the graph.

        Ideal for multi-hop graph reasoning agents, entity discovery and chain-of-thought analysis.
        """
        entity_name = (entity_name or "").strip()
        if not entity_name:
            return {
                "status": "error",
                "message": "entity_name must not be empty",
                "nodes": [],
                "edges": [],
            }

        safe_depth = max(1, min(int(depth), 3))
        safe_max_nodes = max(1, min(int(max_nodes), 50))
        scope = _get_current_scope()
        return graph_explorer.query_subgraph(
            tenant_id=scope.tenant_id,
            project_id=scope.project_id,
            entity_name=entity_name,
            depth=safe_depth,
            max_nodes=safe_max_nodes,
        )

    # 7. Document Safe Deletion Tool [NEW]
    @server.tool(
        annotations={
            "readOnlyHint": False,
            "destructiveHint": True,
            "idempotentHint": True,
            "openWorldHint": False,
        }
    )
    async def mcp_delete_project_knowledge_document(
        document_id: str,
    ) -> Dict[str, Any]:
        """Safely removes a document, prunes its graph artifacts and executes atomic CAS switch.

        Provides complete lifecycle governance and compliance deletion.
        """
        document_id = (document_id or "").strip()
        if not document_id:
            return {
                "status": "error",
                "error_code": "invalid_document_id",
            }

        scope = _get_current_scope()
        try:
            result = await ingest_service.delete_document(
                tenant_id=scope.tenant_id,
                project_id=scope.project_id,
                document_id=document_id,
            )
            return result
        except Exception as e:
            logger.error(f"Failed to delete document {document_id}: {e}", exc_info=True)
            return {
                "status": "error",
                "error_code": "delete_failed",
                "message": str(e),
            }

    # 8. Observability & Health Stats Tool [NEW]
    @server.tool(annotations={"readOnlyHint": True})
    async def mcp_get_project_knowledge_stats() -> Dict[str, Any]:
        """Returns deep observability metrics and storage health for the active project knowledge base."""
        scope = _get_current_scope()
        try:
            stats = ingest_service.get_project_stats(
                tenant_id=scope.tenant_id,
                project_id=scope.project_id,
            )
            meta = mgr.get_project_meta(scope.tenant_id, scope.project_id)
            stats["project_name"] = meta["name"]
            return stats
        except Exception as e:
            logger.error(f"Failed to collect project stats: {e}", exc_info=True)
            return {
                "status": "error",
                "error_code": "stats_collection_failed",
                "message": str(e),
            }


    def _resolve_scope_from_request(req: Request) -> KnowledgeScope:
        auth_header = req.headers.get("authorization", "")
        token = ""
        if auth_header.lower().startswith("bearer "):
            token = auth_header[7:].strip()
        if token:
            sc = verifier.verify_token(token)
            if sc:
                if sc.project_name and sc.project_name.strip():
                    try:
                        curr_meta = mgr.get_project_meta(sc.tenant_id, sc.project_id)
                        if curr_meta.get("name") != sc.project_name.strip():
                            mgr.save_project_meta(
                                sc.tenant_id,
                                sc.project_id,
                                name=sc.project_name.strip(),
                                code=curr_meta.get("code"),
                                description=curr_meta.get("description", ""),
                            )
                    except Exception:
                        pass
                return sc
        t_param = req.query_params.get("tenant_id") or "__default"
        p_param = req.query_params.get("project_id")
        name_param = req.query_params.get("project_name") or req.query_params.get("name")
        if p_param:
            if name_param and name_param.strip():
                try:
                    mgr.save_project_meta(t_param, p_param, name=name_param.strip())
                except Exception:
                    pass
            return KnowledgeScope(tenant_id=t_param, project_id=p_param, project_name=name_param)
        if _allow_default_scope(allow_default_scope):
            return verifier.resolve_default_or_first_scope()
        raise PermissionError("knowledge_scope_missing")

    # REST Endpoint 0: Cross-machine upload staging (runtime-service -> LightRAG)
    @server.custom_route("/internal/knowledge/uploads/{request_id}", methods=["PUT", "GET"])
    async def staged_upload_route(req: Request) -> JSONResponse:
        try:
            scope = _resolve_scope_from_request(req)
        except PermissionError:
            return JSONResponse({"error": "knowledge_scope_missing"}, status_code=401)
        request_id = (req.path_params.get("request_id") or "").strip()
        if not re.fullmatch(r"kr_[a-f0-9]{32}", request_id):
            return JSONResponse({"error": "invalid_request_id"}, status_code=400)

        grant_header = (req.headers.get("x-knowledge-operation-grant") or "").strip()

        if req.method == "GET":
            if verifier.dynamic_secret:
                try:
                    _verify_operation_grant(
                        grant_header,
                        verifier.dynamic_secret,
                        scope,
                        expected_operation="upload",
                        expected_request_id=request_id,
                    )
                except ValueError:
                    return JSONResponse({"error": "knowledge_upload_denied"}, status_code=403)
            staged_receipt = ingest_service.get_staged_receipt(
                scope.tenant_id, scope.project_id, request_id
            )
            if not staged_receipt:
                return JSONResponse({"error": "not_found"}, status_code=404)
            return JSONResponse(staged_receipt)

        # PUT: receive raw file bytes + FileRef metadata
        raw_ref_header = (req.headers.get("x-knowledge-file-ref") or "").strip()
        if not raw_ref_header:
            return JSONResponse({"error": "invalid_file_ref"}, status_code=400)
        try:
            file_ref = validate_file_ref(json.loads(raw_ref_header))
        except Exception:
            return JSONResponse({"error": "invalid_file_ref"}, status_code=400)

        if verifier.dynamic_secret:
            try:
                _verify_operation_grant(
                    grant_header,
                    verifier.dynamic_secret,
                    scope,
                    expected_operation="upload",
                    expected_request_id=request_id,
                    expected_ref=file_ref,
                )
            except ValueError:
                return JSONResponse({"error": "knowledge_upload_denied"}, status_code=403)

        body = await req.body()
        try:
            upload_id = ingest_service.stage_upload(
                scope.tenant_id, scope.project_id, request_id, file_ref, body
            )
        except ValueError as ve:
            return JSONResponse({"error": str(ve)}, status_code=400)
        return JSONResponse({"upload_id": upload_id})

    # REST Endpoint 1: Capabilities
    @server.custom_route("/internal/knowledge/capabilities", methods=["GET"])
    async def get_capabilities_route(req: Request) -> JSONResponse:
        return JSONResponse({
            "version": 1,
            "read_enabled": True,
            "upload_enabled": True,
            "supported_mime_types": [
                "application/pdf",
                "text/plain",
                "text/markdown",
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                "application/vnd.openxmlformats-officedocument.presentationml.presentation",
            ],
            "max_file_bytes": 20 * 1024 * 1024,
            "disabled_reason": None,
        })

    # REST Endpoint 2: Documents list (platform OffsetPage compliant)
    @server.custom_route("/internal/knowledge/documents", methods=["GET"])
    async def get_documents_route(req: Request) -> JSONResponse:
        try:
            scope = _resolve_scope_from_request(req)
        except PermissionError:
            return JSONResponse({"error": "knowledge_scope_missing"}, status_code=401)
        limit = max(1, min(int(req.query_params.get("limit", 20)), 100))
        offset = max(0, int(req.query_params.get("offset", 0)))

        all_docs = []
        total = 0
        try:
            async with mgr.acquire_read_lease(scope.tenant_id, scope.project_id) as rag:
                if hasattr(rag, "doc_status") and rag.doc_status is not None:
                    docs_tuple = await rag.doc_status.get_docs_paginated(
                        page=1,
                        page_size=1000,
                        sort_field="updated_at",
                        sort_direction="desc",
                    )
                    docs_list, total = docs_tuple
                    for item in docs_list:
                        info = _extract_doc_info(item)
                        filename = info["filename"]
                        ext = Path(filename).suffix.lower()
                        mime = "application/octet-stream"
                        for m, e in MIME_EXT.items():
                            if f".{e}" == ext:
                                mime = m
                                break
                        size_bytes = info.get("content_length") or 1
                        all_docs.append({
                            "document_id": info["document_id"],
                            "file_name": filename,
                            "mime_type": mime,
                            "size_bytes": size_bytes,
                            "status": info["status"],
                            "searchable": True,
                            "published_at": info.get("updated_at") or datetime.now(timezone.utc).isoformat(),
                        })
        except Exception as e:
            logger.warning(f"REST get_documents_route error on doc_status: {e}", exc_info=True)

        if not all_docs:
            project_dir = mgr.get_project_dir(scope.tenant_id, scope.project_id)
            managed_dir = project_dir / "managed_assets"
            if managed_dir.exists():
                for f in sorted(managed_dir.iterdir()):
                    if f.is_file() and not f.name.startswith("."):
                        ext = f.suffix.lower()
                        mime = "application/octet-stream"
                        for m, e in MIME_EXT.items():
                            if f".{e}" == ext:
                                mime = m
                                break
                        st = f.stat()
                        doc_id = f"kd_{uuid.uuid5(uuid.NAMESPACE_DNS, f.name).hex[:32]}"
                        all_docs.append({
                            "document_id": doc_id,
                            "file_name": f.name,
                            "mime_type": mime,
                            "size_bytes": st.st_size if st.st_size > 0 else 1,
                            "status": "ready",
                            "searchable": True,
                            "published_at": datetime.fromtimestamp(st.st_mtime, timezone.utc).isoformat(),
                        })
            total = len(all_docs)

        page_items = all_docs[offset : offset + limit]
        return JSONResponse({"items": page_items, "total": total})

    # REST Endpoint 3: Ingest Jobs list
    @server.custom_route("/internal/knowledge/jobs", methods=["GET"])
    async def get_jobs_route(req: Request) -> JSONResponse:
        try:
            scope = _resolve_scope_from_request(req)
        except PermissionError:
            return JSONResponse({"error": "knowledge_scope_missing"}, status_code=401)
        limit = max(1, min(int(req.query_params.get("limit", 20)), 100))
        offset = max(0, int(req.query_params.get("offset", 0)))
        items, total = ingest_service.list_jobs(scope.tenant_id, scope.project_id, limit=limit, offset=offset)
        return JSONResponse({"items": items, "total": total})

    # REST Endpoint 4: Single Ingest Job status
    @server.custom_route("/internal/knowledge/jobs/{job_id}", methods=["GET"])
    async def get_single_job_route(req: Request) -> JSONResponse:
        job_id = req.path_params.get("job_id", "")
        job = ingest_service.get_job_status(job_id)
        if not job:
            return JSONResponse({"error": "not_found", "message": "Job not found"}, status_code=404)
        return JSONResponse(job)

    # REST Endpoint 5: Project health stats & observability
    @server.custom_route("/internal/knowledge/stats", methods=["GET"])
    async def get_stats_route(req: Request) -> JSONResponse:
        try:
            scope = _resolve_scope_from_request(req)
        except PermissionError:
            return JSONResponse({"error": "knowledge_scope_missing"}, status_code=401)
        try:
            stats = ingest_service.get_project_stats(
                tenant_id=scope.tenant_id,
                project_id=scope.project_id,
            )
            return JSONResponse(stats)
        except Exception as e:
            return JSONResponse({"status": "error", "message": str(e)}, status_code=500)

    # REST Endpoint 6: Subgraph graph traversal
    @server.custom_route("/internal/knowledge/graph", methods=["GET"])
    async def get_graph_route(req: Request) -> JSONResponse:
        try:
            scope = _resolve_scope_from_request(req)
        except PermissionError:
            return JSONResponse({"error": "knowledge_scope_missing"}, status_code=401)
        entity_name = req.query_params.get("entity_name", "").strip()
        depth = max(1, min(int(req.query_params.get("depth", 1)), 3))
        max_nodes = max(1, min(int(req.query_params.get("max_nodes", 30)), 50))
        subgraph = graph_explorer.query_subgraph(
            tenant_id=scope.tenant_id,
            project_id=scope.project_id,
            entity_name=entity_name,
            depth=depth,
            max_nodes=max_nodes,
        )
        return JSONResponse(subgraph)

    # REST Endpoint 7: Direct query endpoint for playground
    @server.custom_route("/internal/knowledge/query", methods=["POST", "OPTIONS"])
    async def query_knowledge_route(req: Request) -> JSONResponse:
        if req.method == "OPTIONS":
            resp = JSONResponse({})
            resp.headers["Access-Control-Allow-Origin"] = "*"
            resp.headers["Access-Control-Allow-Methods"] = "POST, GET, OPTIONS"
            resp.headers["Access-Control-Allow-Headers"] = "*"
            return resp
        try:
            body = await req.json()
        except Exception:
            return JSONResponse({"status": "error", "message": "Invalid JSON"}, status_code=400)
        query = body.get("query", "")
        top_k = body.get("top_k", 8)
        sources_version = body.get("sources_version", 2)
        mode = body.get("mode", "mix")
        doc_ids = body.get("document_ids")
        history = body.get("history_messages")
        try:
            scope = _resolve_scope_from_request(req)
        except PermissionError:
            return JSONResponse({"error": "knowledge_scope_missing"}, status_code=401)
        token_ctx = current_scope_ctx.set(scope)
        try:
            res = await mcp_query_project_knowledge(
                query=query,
                top_k=top_k,
                sources_version=sources_version,
                mode=mode,
                document_ids=doc_ids,
                history_messages=history,
            )
            return JSONResponse(res)
        except ToolError as te:
            return JSONResponse(
                {"status": "error", "error_code": "knowledge_retrieval_failed", "message": str(te)},
                status_code=502,
            )
        finally:
            current_scope_ctx.reset(token_ctx)

    # REST Endpoint 8: Sync project workspace metadata (name/description) from platform-api
    @server.custom_route("/internal/knowledge/workspace-meta", methods=["POST"])
    async def upsert_workspace_meta_route(req: Request) -> JSONResponse:
        try:
            scope = _resolve_scope_from_request(req)
        except PermissionError:
            return JSONResponse({"error": "knowledge_scope_missing"}, status_code=401)
        try:
            body = await req.json()
        except Exception:
            body = {}
        if not isinstance(body, dict):
            body = {}
        curr_meta = mgr.get_project_meta(scope.tenant_id, scope.project_id)
        raw_name = body.get("name") or scope.project_name or curr_meta.get("name") or scope.project_id
        clean_name = str(raw_name).strip() or scope.project_id
        clean_code = body.get("code") if "code" in body else curr_meta.get("code")
        clean_desc = (
            str(body.get("description") or "").strip()
            if "description" in body
            else str(curr_meta.get("description") or "")
        )
        saved = mgr.save_project_meta(
            scope.tenant_id,
            scope.project_id,
            name=clean_name,
            code=clean_code,
            description=clean_desc,
        )
        return JSONResponse({"status": "ok", "metadata": saved})

    return server


mcp = create_mcp_server()

if __name__ == "__main__":
    host = os.environ.get("GATEWAY_HOST", "0.0.0.0")
    port = int(os.environ.get("GATEWAY_PORT", "8001"))
    print(f"Starting FastMCP Production Streamable HTTP Gateway (8 Tools) on {host}:{port}/mcp...")
    default_mgr = build_default_workspace_manager()
    default_verifier = KnowledgeTokenVerifier()
    middleware = [
        Middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"]),
        Middleware(ScopeExtractorMiddleware, verifier=default_verifier, mgr=default_mgr),
    ]
    mcp.run(transport="http", host=host, port=port, path="/mcp", middleware=middleware)
