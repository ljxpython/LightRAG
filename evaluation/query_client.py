"""Shared evaluation query client preserving post-rerank chunk order."""

from __future__ import annotations

import urllib.parse
from typing import Any, Dict, List, Optional

import httpx


def _extract_contexts_from_chunks(chunks: List[Dict[str, Any]]) -> List[str]:
    contexts: List[str] = []
    for ch in chunks or []:
        if isinstance(ch, dict):
            text = ch.get("content") or ""
            if isinstance(text, str) and text.strip():
                contexts.append(text)
    return contexts


def _extract_contexts_from_references(references: List[Dict[str, Any]]) -> List[str]:
    contexts: List[str] = []
    for ref in references or []:
        if not isinstance(ref, dict):
            continue
        content = ref.get("content", [])
        if isinstance(content, list):
            contexts.extend(c for c in content if isinstance(c, str) and c.strip())
        elif isinstance(content, str) and content.strip():
            contexts.append(content)
    return contexts


async def query_lightrag_ordered(
    client: httpx.AsyncClient,
    rag_url: str,
    question: str,
    project_id: str,
    token: str,
    top_k: int = 40,
    mode: str = "mix",
    chunk_top_k: Optional[int] = None,
    enable_rerank: Optional[bool] = None,
    user_prompt: Optional[str] = None,
    max_total_tokens: Optional[int] = None,
) -> Dict[str, Any]:
    """Queries /ops/evaluation/query for ordered chunks; falls back to /query/data + /query."""
    base_url = rag_url.rstrip("/")
    quoted_pid = urllib.parse.quote(str(project_id))
    headers = {
        "Content-Type": "application/json",
        "X-Project-Id": quoted_pid,
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"

    base_payload: Dict[str, Any] = {
        "query": question,
        "mode": mode,
        "response_type": "Multiple Paragraphs",
        "top_k": top_k,
    }
    if chunk_top_k is not None:
        base_payload["chunk_top_k"] = chunk_top_k
    if enable_rerank is not None:
        base_payload["enable_rerank"] = enable_rerank
    if user_prompt:
        base_payload["user_prompt"] = user_prompt
    if max_total_tokens is not None:
        base_payload["max_total_tokens"] = max_total_tokens

    eval_payload = {**base_payload, "project_id": str(project_id)}
    eval_url = f"{base_url}/ops/evaluation/query?project_id={quoted_pid}"
    resp = await client.post(eval_url, json=eval_payload, headers=headers)

    if resp.status_code not in (404, 405):
        resp.raise_for_status()
        data = resp.json()
        answer = data.get("response", "")
        contexts = _extract_contexts_from_chunks(data.get("ordered_chunks") or [])
        if not contexts and data.get("references"):
            contexts = _extract_contexts_from_references(data.get("references") or [])
        return {
            "answer": answer,
            "contexts": contexts,
            "retrieval_meta": data.get("retrieval_meta") or {},
        }

    # Fallback path for raw upstream LightRAG server without /ops/evaluation/query
    query_payload = {
        **base_payload,
        "include_references": True,
        "include_chunk_content": True,
    }
    q_resp = await client.post(f"{base_url}/query?project_id={quoted_pid}", json=query_payload, headers=headers)
    q_resp.raise_for_status()
    q_data = q_resp.json()
    answer = q_data.get("response", "")

    contexts: List[str] = []
    try:
        qd_payload = {k: v for k, v in base_payload.items() if k != "response_type"}
        qd_resp = await client.post(f"{base_url}/query/data?project_id={quoted_pid}", json=qd_payload, headers=headers)
        if qd_resp.status_code == 200:
            qd_chunks = (qd_resp.json().get("data") or {}).get("chunks") or []
            contexts = _extract_contexts_from_chunks(qd_chunks)
    except Exception:
        contexts = []

    if not contexts:
        contexts = _extract_contexts_from_references(q_data.get("references") or [])

    return {"answer": answer, "contexts": contexts, "retrieval_meta": {}}
