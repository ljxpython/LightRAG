#!/usr/bin/env python3
"""
Graph-Guided Dataset Synthesizer Agent for LightRAG Evaluation.

Features:
1. Physical Lineage Tracking: Binds project, revision, and document hashes (Corpus Manifest).
2. Graph-Guided CorpusPlanner:
   - Extracts entity-bridge & relation-bridge cross-doc pairs from LightRAG graph KV stores.
   - Stratified round-robin coverage for single-chunk questions (eliminating blind random bias).
3. Generator-Critic Quality Gate:
   - LLM-based Faithfulness, Self-Containment, and Multi-Hop necessity verification.
   - Character bigram Jaccard deduplication across generated questions.
4. Lifecycle Evolution (CRUD):
   - ADD: Generates intra-doc and cross-generation multi-hop questions.
   - MODIFY: Locates relevant chunks by chunk_id / bigram similarity before reverifying ground truth.
   - DELETE: Converts obsolete questions into Negative/Refusal QA (Huawei RGB standard).
5. MLflow Dataset Registration & Visual Table Logging.
"""

import os
import re
import sys
import json
import time
import random
import hashlib
import asyncio
import logging
import argparse
from collections import defaultdict
from pathlib import Path
from typing import List, Dict, Any, Optional, Tuple, Set

# 强制行缓冲推流
try:
    sys.stdout.reconfigure(line_buffering=True)
    sys.stderr.reconfigure(line_buffering=True)
except Exception:
    pass

# Ensure project root in sys.path
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import httpx
from dotenv import load_dotenv

env_file = PROJECT_ROOT / ".env"
if env_file.exists():
    load_dotenv(env_file)
else:
    load_dotenv()

# Configure logging
logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("dataset_generator")


# ----------------------------------------------------------------------
# 1. Project Physical Corpus, Graph Bridges & Lineage Extraction
# ----------------------------------------------------------------------
def _is_valid_project_dir(p: Path) -> bool:
    if not p.is_dir():
        return False
    active = p / "active"
    if active.exists() and (active / "kv_store_full_docs.json").exists():
        return True
    for d in p.iterdir():
        if d.is_dir() and d.name.startswith("rev_") and (d / "kv_store_full_docs.json").exists():
            return True
    rev_parent = p / "revisions"
    if rev_parent.exists() and rev_parent.is_dir():
        for d in rev_parent.iterdir():
            if d.is_dir() and d.name.startswith("rev_") and (d / "kv_store_full_docs.json").exists():
                return True
    return False


def _resolve_project_rev_dir(
    project_id: str,
    storage_base: Optional[Path] = None,
) -> Optional[Path]:
    """Resolves the active (or latest rev_N) physical directory for a project."""
    if storage_base is None:
        storage_base = PROJECT_ROOT / "sandbox_storage"
    if not storage_base.exists():
        return None

    proj_dir: Optional[Path] = None
    direct = storage_base / project_id
    if _is_valid_project_dir(direct):
        proj_dir = direct
    else:
        candidates = []
        for sub in storage_base.iterdir():
            if sub.is_dir() and not sub.name.startswith("."):
                c = sub / project_id
                if c.exists() and c.is_dir():
                    candidates.append(c)
        valid_candidates = [c for c in candidates if _is_valid_project_dir(c)]
        if valid_candidates:
            valid_candidates.sort(key=lambda p: 0 if "__default" in str(p) else 1)
            proj_dir = valid_candidates[0]
        elif candidates:
            proj_dir = candidates[0]
        else:
            proj_dir = direct

    if not proj_dir or not proj_dir.exists():
        return None

    active_link = proj_dir / "active"
    if active_link.exists():
        return active_link.resolve()

    candidate_revs = [d for d in proj_dir.iterdir() if d.is_dir() and d.name.startswith("rev_")]
    if not candidate_revs and (proj_dir / "revisions").exists():
        candidate_revs = [
            d for d in (proj_dir / "revisions").iterdir() if d.is_dir() and d.name.startswith("rev_")
        ]
    if candidate_revs:
        candidate_revs.sort(
            key=lambda d: int(d.name.split("_")[1])
            if len(d.name.split("_")) > 1 and d.name.split("_")[1].isdigit()
            else 0
        )
        return candidate_revs[-1]
    return None


def load_project_graph_bridges(
    project_id: str,
    storage_base: Optional[Path] = None,
) -> Dict[str, Any]:
    """Loads entity->chunks and relation->chunks mappings from physical storage if present."""
    rev_dir = _resolve_project_rev_dir(project_id, storage_base=storage_base)
    if not rev_dir:
        return {"entity_chunks": {}, "relation_chunks": {}}

    entity_file = rev_dir / "kv_store_entity_chunks.json"
    relation_file = rev_dir / "kv_store_relation_chunks.json"

    entity_chunks: Dict[str, List[str]] = {}
    relation_chunks: Dict[str, List[str]] = {}

    if entity_file.exists():
        try:
            raw_ent = json.loads(entity_file.read_text(encoding="utf-8"))
            for ent_name, info in raw_ent.items():
                cids = info.get("chunk_ids", []) if isinstance(info, dict) else []
                if cids:
                    entity_chunks[ent_name] = cids
        except Exception as ex:
            logger.warning(f"⚠️ 读取实体切片映射失败: {ex}")

    if relation_file.exists():
        try:
            raw_rel = json.loads(relation_file.read_text(encoding="utf-8"))
            for rel_key, info in raw_rel.items():
                cids = info.get("chunk_ids", []) if isinstance(info, dict) else []
                if cids:
                    relation_chunks[rel_key] = cids
        except Exception as ex:
            logger.warning(f"⚠️ 读取关系切片映射失败: {ex}")

    if entity_chunks or relation_chunks:
        logger.info(
            f"🕸️ 已加载图谱桥接索引: 实体={len(entity_chunks)} 个, 关系边={len(relation_chunks)} 条"
        )
    return {"entity_chunks": entity_chunks, "relation_chunks": relation_chunks}


def extract_project_corpus(
    project_id: str,
    storage_base: Optional[Path] = None,
) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    """
    Extracts actual indexed documents and text chunks directly from LightRAG physical storage.
    Returns:
        corpus_manifest: Metadata dict containing doc_ids, file names, and content hashes.
        chunks: List of chunk dicts with real chunk_ids, source_doc_id, and text.
    """
    if storage_base is None:
        storage_base = PROJECT_ROOT / "sandbox_storage"

    rev_dir = _resolve_project_rev_dir(project_id, storage_base=storage_base)
    if rev_dir is None or not rev_dir.exists():
        logger.error(f"❌ 找不到项目有效物理存储目录或版本 (rev_*): {project_id}")
        return {}, []

    logger.info(f"📂 成功命中有效项目物理目录: {rev_dir}")

    docs_file = rev_dir / "kv_store_full_docs.json"
    chunks_file = rev_dir / "kv_store_text_chunks.json"

    if not docs_file.exists():
        logger.error(f"❌ 找不到文档索引文件: {docs_file}")
        return {}, []

    docs_raw = json.loads(docs_file.read_text(encoding="utf-8"))
    chunks_raw = json.loads(chunks_file.read_text(encoding="utf-8")) if chunks_file.exists() else {}

    manifest_docs = []
    hasher = hashlib.sha256()

    for doc_id, doc_info in sorted(docs_raw.items()):
        fpath = doc_info.get("file_path", doc_id)
        fname = Path(fpath).name
        c_hash = doc_info.get("content_hash")
        if not c_hash:
            c_hash = hashlib.sha256(doc_info.get("content", "").encode("utf-8")).hexdigest()
        hasher.update(c_hash.encode("utf-8"))

        manifest_docs.append({
            "doc_id": doc_id,
            "file_name": fname,
            "file_path": fpath,
            "content_hash": c_hash,
            "status": "ACTIVE",
            "chunks_count": 0,
        })

    doc_id_to_manifest = {d["doc_id"]: d for d in manifest_docs}
    extracted_chunks = []

    for chunk_id, chunk_info in chunks_raw.items():
        doc_id = chunk_info.get("full_doc_id")
        content = chunk_info.get("content", "").strip()
        if not _is_meaningful_text_chunk(content):
            continue

        parent_doc = doc_id_to_manifest.get(doc_id)
        src_name = parent_doc["file_name"] if parent_doc else "unknown"
        if parent_doc:
            parent_doc["chunks_count"] += 1

        extracted_chunks.append({
            "chunk_id": chunk_id,
            "doc_id": doc_id,
            "source": src_name,
            "text": content,
        })

    snapshot_hash = hasher.hexdigest()
    corpus_manifest = {
        "project_id": project_id,
        "revision_id": rev_dir.name,
        "snapshot_hash": f"sha256:{snapshot_hash}",
        "total_docs": len(manifest_docs),
        "total_chunks": len(extracted_chunks),
        "docs": manifest_docs,
    }

    logger.info(
        f"📦 成功从物理索引抽取血缘: 项目={project_id}, 版本={rev_dir.name}, "
        f"文档数={len(manifest_docs)}, 切片数={len(extracted_chunks)}"
    )
    return corpus_manifest, extracted_chunks


def load_documents_from_dir(
    docs_dir: Path, chunk_size: int = 600, overlap: int = 100
) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    """Fallback loader: loads local markdown/text files when not extracting from physical storage."""
    chunks = []
    manifest_docs = []
    hasher = hashlib.sha256()

    if not docs_dir.exists():
        logger.warning(f"⚠️ 语料目录不存在: {docs_dir}")
        return {}, []

    supported_exts = [".md", ".txt", ".json"]
    files = [f for f in docs_dir.iterdir() if f.suffix.lower() in supported_exts and f.name != "README.md"]

    for fpath in sorted(files):
        try:
            content = fpath.read_text(encoding="utf-8").strip()
            if not content:
                continue
            doc_id = f"doc_{fpath.stem}_{hashlib.md5(fpath.name.encode()).hexdigest()[:8]}"
            c_hash = hashlib.sha256(content.encode("utf-8")).hexdigest()
            hasher.update(c_hash.encode("utf-8"))

            manifest_docs.append({
                "doc_id": doc_id,
                "file_name": fpath.name,
                "file_path": str(fpath),
                "content_hash": c_hash,
                "status": "ACTIVE",
            })

            start = 0
            doc_chunks = 0
            while start < len(content):
                end = min(start + chunk_size, len(content))
                chunk_text = content[start:end].strip()
                if len(chunk_text) > 80:
                    chunks.append({
                        "chunk_id": f"{fpath.stem}_chunk_{doc_chunks:03d}",
                        "doc_id": doc_id,
                        "source": fpath.name,
                        "text": chunk_text,
                    })
                    doc_chunks += 1
                if end == len(content):
                    break
                start += chunk_size - overlap
        except Exception as e:
            logger.error(f"❌ 读取文档失败 {fpath}: {e}")

    corpus_manifest = {
        "project_id": "local_directory",
        "revision_id": "file_system",
        "snapshot_hash": f"sha256:{hasher.hexdigest()}",
        "total_docs": len(manifest_docs),
        "total_chunks": len(chunks),
        "docs": manifest_docs,
    }
    return corpus_manifest, chunks


# ----------------------------------------------------------------------
# 2. Native Evol-Instruct & Critic Prompts
# ----------------------------------------------------------------------
PROMPT_SIMPLE = """你是一位专业的 RAG 基准测试专家。请仔细阅读以下知识切片，设计一道直接、明确的事实型问答题目（Simple Fact Retrieval）。

【知识切片 (来源: {src})】：
{context}

要求：
1. 题目考察切片中的核心事实、专有名词、定义或关键数据；
2. 问题必须指代明确（包含具体的系统、模块或概念名称），禁止使用“该文档”、“上述内容”等悬空指代；
3. 答案（ground_truth）必须完全根据上述切片总结，简明扼要，严禁编造；
4. 以 JSON 格式输出，不要有任何多余文字：
{{"question": "问题", "ground_truth": "基于切片的准确答案"}}
"""

PROMPT_REASONING = """你是一位专业的知识推理专家。请仔细阅读以下知识切片，设计一道具有因果逻辑或机制推理深度的问题（Reasoning QA）。

【知识切片 (来源: {src})】：
{context}

要求：
1. 问题关注“为什么（Why）”、“背后的机理是什么（How）”或“带来了何种架构/性能影响”；
2. 问题必须指代明确，脱离切片依然能看懂问的是什么具体对象；
3. 答案（ground_truth）必须包含逻辑推理过程，步步紧扣上下文切片；
4. 以 JSON 格式输出，不要有任何多余文字：
{{"question": "问题", "ground_truth": "清晰严谨的推理答案"}}
"""

PROMPT_MULTI_HOP = """你是一位专业的知识图谱基准评测专家。以下提供两个存在关联的知识切片，请围绕两者的关联设计一道多跳推理问答（Multi-Hop Reasoning QA）。

【图谱关联线索】：{bridge_hint}

【切片 1 (来自 {src1})】：
{context1}

【切片 2 (来自 {src2})】：
{context2}

要求：
1. 问题必须同时依赖两个切片的信息才能得出完整答案，仅看其中一个切片无法完全回答；
2. 问题必须指代明确，不得使用“切片1”、“上述两份文档”等元描述；
3. 答案（ground_truth）完整整合两个切片的依据，阐明跨切片的逻辑关联；
4. 以 JSON 格式输出，不要有任何多余文字：
{{"question": "多跳推理问题", "ground_truth": "融合两处依据的完整答案"}}
"""

PROMPT_CONDITIONAL = """你是一位专业的鲁棒性与边界条件测试专家。请根据以下知识切片，设计一道带有假设条件或边界约束的应用题（Conditional / Constraint QA）。

【知识切片 (来源: {src})】：
{context}

要求：
1. 问题设定一个具体的工程场景或假设前置条件，并明确点出所涉及的具体系统或组件名称；
2. 答案（ground_truth）基于切片原理做出针对性的判断与推演；
3. 以 JSON 格式输出，不要有任何多余文字：
{{"question": "带条件约束的问题", "ground_truth": "结合假设的推演答案"}}
"""

PROMPT_REVERIFY = """知识库文档已更新。请根据最新切片内容，审查并修正历史问题的标准答案（Ground Truth）。如果新切片中已经不再支持或修改了关键信息，请给出最新准确答案。

【最新相关切片】：
{context}

【原题目】：{question}
【原标准答案】：{old_gt}

请以 JSON 格式输出：
{{"ground_truth": "修正后的最新标准答案", "change_summary": "改动说明"}}
"""

PROMPT_CRITIC = """你是一位严格的 RAG 评测集质量审查专家（Critic）。请审查以下合成问答对是否合格。

【题型】：{evo_type}
【参考切片】：
{contexts_text}

【待审查问题】：{question}
【待审查标准答案】：{ground_truth}

审查铁律（任一不满足即判为 false）：
1. 忠实度：标准答案的核心结论必须完全可以从【参考切片】中直接推导，严禁存在切片之外的脑补或编造；
2. 自包含性：问题本身表意清晰完整，不能出现“本文”、“该系统”、“上述切片”、“它”等脱离上下文就无法理解的悬空指代；
3. 多跳必要性（仅当题型为 multi_hop 时检查）：问题必须真正结合了两处切片信息，不能仅凭单一切片就完全作答。

请只输出严格 JSON：
{{"passed": true, "reason": "简短说明通过或不通过的原因"}}
"""


# ----------------------------------------------------------------------
# 3. Text Validation, Similarity, JSON Extraction & Chunk Locator
# ----------------------------------------------------------------------
def _is_meaningful_text_chunk(content: str) -> bool:
    """Filters out SVG paths, base64 data, dense CSS/code snippets that are unsuitable for QA synthesis."""
    if not content or len(content) < 120:
        return False
    lower = content.lower()
    if "<svg" in lower or "viewbox=" in lower or 'xmlns="http://www.w3.org/2000/svg' in lower:
        return False
    if "<path d=" in lower or "%3cpath d=" in lower or "fill-rule=" in lower or "d='m" in lower or 'd="m' in lower:
        return False
    if content.startswith("Title:") and len(content) < 250:
        return False
    alphanumeric_count = sum(1 for ch in content if ch.isalnum() or "\u4e00" <= ch <= "\u9fff")
    if alphanumeric_count / max(len(content), 1) < 0.40:
        return False
    return True


def _is_valid_qa_pair(q: Any, gt: Any) -> bool:
    """Strictly validates question and ground_truth to prevent placeholder ellipses or empty QAs."""
    if not q or not gt:
        return False
    q_str = str(q).strip()
    gt_str = str(gt).strip()
    if "..." in q_str or q_str == "…" or "…" in gt_str or gt_str == "..." or "…" in q_str:
        return False
    if len(q_str) < 6 or len(gt_str) < 3:
        return False
    refusal_keywords = ["cannot answer", "not able to", "无法回答", "无法从提供的上下文", "无法生成", "抱歉"]
    if any(kw in q_str.lower() for kw in refusal_keywords):
        return False
    return True


def _char_bigrams(text: str) -> Set[str]:
    """Extracts normalized character bigrams for fast cross-lingual overlap/dedup."""
    cleaned = re.sub(r"\s+", "", text.lower())
    if len(cleaned) < 2:
        return {cleaned} if cleaned else set()
    return {cleaned[i : i + 2] for i in range(len(cleaned) - 1)}


def _bigram_jaccard(text_a: str, text_b: str) -> float:
    bg_a = _char_bigrams(text_a)
    bg_b = _char_bigrams(text_b)
    if not bg_a or not bg_b:
        return 0.0
    return len(bg_a & bg_b) / len(bg_a | bg_b)


def _locate_relevant_chunks(
    case: Dict[str, Any],
    candidate_chunks: List[Dict[str, Any]],
    top_k: int = 2,
) -> List[Dict[str, Any]]:
    """
    Locates the most relevant chunks in a modified document for a stale test case.
    Priority 1: Exact chunk_id match from source_chunk_ids.
    Priority 2: Highest bigram Jaccard overlap against question + ground_truth.
    """
    if not candidate_chunks:
        return []

    old_cids = set(case.get("source_chunk_ids") or [])
    exact_hits = [c for c in candidate_chunks if c.get("chunk_id") in old_cids]
    if exact_hits:
        return exact_hits[:top_k]

    query_text = f"{case.get('question', '')} {case.get('ground_truth', '')}"
    scored = sorted(
        candidate_chunks,
        key=lambda c: _bigram_jaccard(query_text, c.get("text", "")),
        reverse=True,
    )
    return scored[:top_k]


def extract_json_from_llm(raw_text: str) -> Optional[Dict[str, Any]]:
    """Robustly extracts JSON object from LLM output (supports markdown fences & trailing commas)."""
    if not raw_text:
        return None
    text = raw_text.strip()
    fence_match = re.search(r"```(?:json)?\s*([\s\S]*?)```", text, re.IGNORECASE)
    if fence_match:
        text = fence_match.group(1).strip()

    s = text.find("{")
    e = text.rfind("}")
    if s != -1 and e != -1 and e > s:
        candidate = text[s : e + 1]
        for attempt_str in (candidate, re.sub(r",\s*([}\]])", r"\1", candidate)):
            try:
                parsed = json.loads(attempt_str)
                if isinstance(parsed, dict):
                    return parsed
            except Exception:
                continue
    return None


# ----------------------------------------------------------------------
# 4. Graph-Guided Corpus Planner (Replaces Blind Random Sampling)
# ----------------------------------------------------------------------
class CorpusPlanner:
    """
    Plans chunk selection with:
    1. Stratified round-robin document coverage for single-chunk questions.
    2. Graph-guided cross-document chunk pairing (entity-bridge & relation-bridge) for multi-hop QA.
    """

    def __init__(
        self,
        chunks: List[Dict[str, Any]],
        existing_chunks: Optional[List[Dict[str, Any]]] = None,
        graph_bridges: Optional[Dict[str, Any]] = None,
    ):
        self.chunks = chunks
        self.existing_chunks = existing_chunks or []
        self.all_chunks = chunks + self.existing_chunks
        self.chunk_by_id: Dict[str, Dict[str, Any]] = {
            c["chunk_id"]: c for c in self.all_chunks if c.get("chunk_id")
        }
        self.primary_ids: Set[str] = {c["chunk_id"] for c in chunks if c.get("chunk_id")}

        by_doc: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
        for c in chunks:
            by_doc[c.get("doc_id") or c.get("source") or "default"].append(c)
        self._doc_buckets = list(by_doc.values())
        self._single_queue: List[Dict[str, Any]] = []
        self._refill_single_queue()

        self._multihop_pool: List[Tuple[Dict[str, Any], Dict[str, Any], str]] = []
        self._used_pair_keys: Set[Tuple[str, str]] = set()
        self._build_multihop_pool(graph_bridges or {})

    def _refill_single_queue(self) -> None:
        buckets = [list(b) for b in self._doc_buckets]
        for b in buckets:
            random.shuffle(b)
        random.shuffle(buckets)
        queue: List[Dict[str, Any]] = []
        while any(buckets):
            for b in buckets:
                if b:
                    queue.append(b.pop())
        self._single_queue = queue

    def _add_pair(
        self,
        c1: Dict[str, Any],
        c2: Dict[str, Any],
        bridge_hint: str,
        seen_keys: Set[Tuple[str, str]],
    ) -> None:
        id1, id2 = c1.get("chunk_id", ""), c2.get("chunk_id", "")
        if not id1 or not id2 or id1 == id2:
            return
        if id1 not in self.primary_ids and id2 not in self.primary_ids:
            return
        if id2 in self.primary_ids and id1 not in self.primary_ids:
            c1, c2 = c2, c1
            id1, id2 = id2, id1
        key = tuple(sorted((id1, id2)))
        if key in seen_keys:
            return
        seen_keys.add(key)
        self._multihop_pool.append((c1, c2, bridge_hint))

    def _build_multihop_pool(self, graph_bridges: Dict[str, Any]) -> None:
        seen_keys: Set[Tuple[str, str]] = set()
        entity_chunks: Dict[str, List[str]] = graph_bridges.get("entity_chunks") or {}
        relation_chunks: Dict[str, List[str]] = graph_bridges.get("relation_chunks") or {}

        for ent_name, cids in entity_chunks.items():
            valid = [self.chunk_by_id[cid] for cid in cids if cid in self.chunk_by_id]
            if len(valid) < 2:
                continue
            for i in range(len(valid)):
                for j in range(i + 1, len(valid)):
                    if valid[i].get("doc_id") != valid[j].get("doc_id"):
                        self._add_pair(
                            valid[i],
                            valid[j],
                            f"共享核心实体【{ent_name}】",
                            seen_keys,
                        )
                        if len(self._multihop_pool) >= 400:
                            break
                if len(self._multihop_pool) >= 400:
                    break

        for rel_key in relation_chunks.keys():
            if len(self._multihop_pool) >= 600:
                break
            parts = rel_key.split("<SEP>")
            if len(parts) != 2:
                continue
            src_ent, tgt_ent = parts[0].strip(), parts[1].strip()
            src_cids = [self.chunk_by_id[cid] for cid in entity_chunks.get(src_ent, []) if cid in self.chunk_by_id]
            tgt_cids = [self.chunk_by_id[cid] for cid in entity_chunks.get(tgt_ent, []) if cid in self.chunk_by_id]
            if not src_cids or not tgt_cids:
                continue
            for c1 in src_cids[:3]:
                for c2 in tgt_cids[:3]:
                    if c1.get("doc_id") != c2.get("doc_id"):
                        self._add_pair(
                            c1,
                            c2,
                            f"知识图谱关系【{src_ent} <-> {tgt_ent}】",
                            seen_keys,
                        )

        random.shuffle(self._multihop_pool)
        if self._multihop_pool:
            logger.info(f"🧭 图谱规划器已就绪: 构建 {len(self._multihop_pool)} 组真实跨文档多跳候选对")

    def next_single_chunk(self) -> Dict[str, Any]:
        if not self._single_queue:
            self._refill_single_queue()
        return self._single_queue.pop(0)

    def next_multihop_pair(self) -> Tuple[Dict[str, Any], Dict[str, Any], str]:
        while self._multihop_pool:
            c1, c2, hint = self._multihop_pool.pop(0)
            key = tuple(sorted((c1.get("chunk_id", ""), c2.get("chunk_id", ""))))
            if key not in self._used_pair_keys:
                self._used_pair_keys.add(key)
                return c1, c2, hint

        c1 = self.next_single_chunk()
        pool = self.existing_chunks if self.existing_chunks else [
            c for c in self.chunks if c.get("doc_id") != c1.get("doc_id")
        ]
        if not pool:
            pool = [c for c in self.chunks if c.get("chunk_id") != c1.get("chunk_id")] or self.chunks

        sample_pool = random.sample(pool, min(len(pool), 12))
        best_c2 = max(sample_pool, key=lambda c: _bigram_jaccard(c1["text"][:400], c["text"][:400]))
        return c1, best_c2, "跨文档语义关联（启发式匹配）"


# ----------------------------------------------------------------------
# 5. Native Evol-Instruct + Critic Agent Synthesizer
# ----------------------------------------------------------------------
class NativeSynthesizer:
    """Graph-Guided Evol-Instruct + Critic Agent Synthesizer."""

    def __init__(
        self,
        base_url: str,
        api_key: str,
        model: str,
        enable_critic: Optional[bool] = None,
    ):
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        if enable_critic is None:
            self.enable_critic = os.getenv("SYNTHESIZER_ENABLE_CRITIC", "true").lower() in ("1", "true", "yes")
        else:
            self.enable_critic = enable_critic

    async def _call_llm(
        self,
        client: httpx.AsyncClient,
        prompt: str,
        system_prompt: str = "你是一个严格输出合规 JSON 的资深评测集生成专家。请只输出合规 JSON 对象。",
        temperature: float = 0.7,
        max_tokens: int = 2048,
    ) -> Optional[Dict[str, Any]]:
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self.api_key}",
        }
        payload: Dict[str, Any] = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": prompt},
            ],
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        for retry in range(3):
            try:
                url = f"{self.base_url}/chat/completions"
                resp = await client.post(url, headers=headers, json=payload, timeout=45.0)
                resp.raise_for_status()
                data = resp.json()
                raw_text = data["choices"][0]["message"]["content"]
                parsed = extract_json_from_llm(raw_text)
                if parsed:
                    return parsed
            except Exception as e:
                if retry == 2:
                    logger.warning(f"⚠️ LLM 调用异常: {e}")
                await asyncio.sleep(1.0)
        return None

    async def _critic_verify(
        self,
        client: httpx.AsyncClient,
        question: str,
        ground_truth: str,
        contexts: List[str],
        evo_type: str,
    ) -> Tuple[bool, str]:
        """Runs lightweight Critic gate to reject ungrounded, ambiguous, or pseudo-multihop QAs."""
        if not self.enable_critic:
            return True, "critic_disabled"

        contexts_text = "\n\n---\n\n".join(
            f"[切片 {idx + 1}]: {ctx[:1000]}" for idx, ctx in enumerate(contexts)
        )
        prompt = PROMPT_CRITIC.format(
            evo_type=evo_type,
            contexts_text=contexts_text,
            question=question,
            ground_truth=ground_truth,
        )
        res = await self._call_llm(
            client,
            prompt,
            system_prompt="你是严格且客观的 QA 质检裁判，只输出 JSON。",
            temperature=0.1,
            max_tokens=256,
        )
        if not res:
            return True, "critic_unavailable_fail_open"
        passed = bool(res.get("passed", True))
        reason = str(res.get("reason", ""))
        return passed, reason

    async def generate_cases(
        self,
        chunks: List[Dict[str, Any]],
        target_size: int,
        existing_chunks: Optional[List[Dict[str, Any]]] = None,
        prefix: str = "GEN",
        checkpoint_path: Optional[Path] = None,
        concurrency: int = 4,
        graph_bridges: Optional[Dict[str, Any]] = None,
        project_id: str = "",
        snapshot_hash: str = "",
    ) -> List[Dict[str, Any]]:
        if not chunks:
            return []

        results: List[Dict[str, Any]] = []
        if checkpoint_path and checkpoint_path.exists():
            try:
                raw_chk = json.loads(checkpoint_path.read_text(encoding="utf-8"))
                if isinstance(raw_chk, dict):
                    chk_proj = raw_chk.get("project_id", "")
                    chk_hash = raw_chk.get("snapshot_hash", "")
                    if (project_id and chk_proj != project_id) or (snapshot_hash and chk_hash != snapshot_hash):
                        logger.warning(
                            f"⚠️ Checkpoint 血缘不匹配 (chk={chk_proj}/{chk_hash[:12]} != curr={project_id}/{snapshot_hash[:12]})，已作废重建！"
                        )
                    else:
                        results = raw_chk.get("cases", [])
                        if results:
                            logger.info(f"⚡ 血缘校验通过，已从 Checkpoint 恢复 {len(results)}/{target_size} 题！")
                elif isinstance(raw_chk, list) and not project_id:
                    results = raw_chk
            except Exception as ex:
                logger.warning(f"⚠️ 读取 Checkpoint 失败，重新生成: {ex}")

        if len(results) >= target_size:
            logger.info(f"🎉 Checkpoint 已包含足够考题 ({len(results)} >= {target_size})，直接跳过生成！")
            return results[:target_size]

        planner = CorpusPlanner(chunks=chunks, existing_chunks=existing_chunks, graph_bridges=graph_bridges)
        seen_questions: List[str] = [c.get("question", "") for c in results if c.get("question")]

        sem = asyncio.Semaphore(concurrency)
        lock = asyncio.Lock()

        def _write_checkpoint() -> None:
            if not checkpoint_path:
                return
            try:
                envelope = {
                    "project_id": project_id,
                    "snapshot_hash": snapshot_hash,
                    "cases": results,
                }
                with open(checkpoint_path, "w", encoding="utf-8") as chk_f:
                    json.dump(envelope, chk_f, ensure_ascii=False, indent=2)
            except Exception as chk_ex:
                logger.warning(f"写入 Checkpoint 异常: {chk_ex}")

        async def _worker(evo_type: str, client: httpx.AsyncClient):
            async with sem:
                async with lock:
                    if len(results) >= target_size:
                        return

                gen: Optional[Dict[str, Any]] = None
                evidence_contexts: List[str] = []
                source_doc_ids: List[str] = []
                sources: List[str] = []
                chunk_ids: List[str] = []
                bridge_hint = ""

                for attempt in range(4):
                    async with lock:
                        if evo_type == "multi_hop":
                            c1, c2, bridge_hint = planner.next_multihop_pair()
                        else:
                            c_single = planner.next_single_chunk()

                    if evo_type == "multi_hop":
                        prompt = PROMPT_MULTI_HOP.format(
                            bridge_hint=bridge_hint,
                            src1=c1.get("source", "doc1"),
                            context1=c1["text"][:1000],
                            src2=c2.get("source", "doc2"),
                            context2=c2["text"][:1000],
                        )
                        evidence_contexts = [c1["text"], c2["text"]]
                        source_doc_ids = list({c1.get("doc_id", ""), c2.get("doc_id", "")})
                        sources = list({c1.get("source", ""), c2.get("source", "")})
                        chunk_ids = list({c1.get("chunk_id", ""), c2.get("chunk_id", "")})
                    else:
                        src_name = c_single.get("source", "unknown")
                        if evo_type == "reasoning":
                            prompt = PROMPT_REASONING.format(src=src_name, context=c_single["text"][:1200])
                        elif evo_type == "conditional":
                            prompt = PROMPT_CONDITIONAL.format(src=src_name, context=c_single["text"][:1200])
                        else:
                            prompt = PROMPT_SIMPLE.format(src=src_name, context=c_single["text"][:1200])
                        evidence_contexts = [c_single["text"]]
                        source_doc_ids = [c_single.get("doc_id", "")]
                        sources = [src_name]
                        chunk_ids = [c_single.get("chunk_id", "")]

                    candidate = await self._call_llm(client, prompt)
                    if not (candidate and "question" in candidate and "ground_truth" in candidate):
                        continue
                    q_text = str(candidate["question"]).strip()
                    gt_text = str(candidate["ground_truth"]).strip()
                    if not _is_valid_qa_pair(q_text, gt_text):
                        continue

                    async with lock:
                        is_dup = any(_bigram_jaccard(q_text, old_q) >= 0.65 for old_q in seen_questions)
                    if is_dup:
                        logger.info(f"      ♻️ 题目查重拦截（与已有题干高度相似），重试换片: {q_text[:40]}...")
                        continue

                    passed, reason = await self._critic_verify(
                        client, q_text, gt_text, evidence_contexts, evo_type
                    )
                    if not passed:
                        logger.info(f"      🛡️ Critic 质检淘汰 [{evo_type}]: {reason} | 题干: {q_text[:36]}...")
                        continue

                    gen = {"question": q_text, "ground_truth": gt_text}
                    break

                async with lock:
                    if len(results) >= target_size:
                        return
                    if gen:
                        curr_total = len(results) + 1
                        seen_questions.append(gen["question"])
                        test_case = {
                            "test_id": f"{prefix}_{curr_total:03d}_{evo_type}",
                            "question": gen["question"],
                            "ground_truth": gen["ground_truth"],
                            "contexts": evidence_contexts,
                            "source_doc_ids": [d for d in source_doc_ids if d],
                            "source_docs": [s for s in sources if s],
                            "source_chunk_ids": [cid for cid in chunk_ids if cid],
                            "evolution_type": evo_type,
                            "lifecycle_tag": "ACTIVE",
                        }
                        if bridge_hint:
                            test_case["graph_bridge"] = bridge_hint
                        results.append(test_case)
                        _write_checkpoint()

                        pct = min(85, int(30 + (curr_total / target_size) * 55))
                        print(f"[PROGRESS: {pct}%] [CASE: {curr_total}/{target_size}] 正在演化类型: 【{evo_type}】...", flush=True)
                        print(f"      ✅ [{curr_total:02d}/{target_size:02d}] 题干: {gen['question'][:60]}...", flush=True)
                    else:
                        logger.warning(f"      ❌ 类型 {evo_type} 多次重试未通过质检，将在补偿轮次重试")

        async with httpx.AsyncClient(timeout=60.0) as client:
            round_idx = 0
            while len(results) < target_size and round_idx < 4:
                round_idx += 1
                needed_size = target_size - len(results)
                types = (
                    ["multi_hop"] * int(needed_size * 0.4)
                    + ["reasoning"] * int(needed_size * 0.3)
                    + ["simple"] * int(needed_size * 0.2)
                    + ["conditional"] * (
                        needed_size - int(needed_size * 0.4) - int(needed_size * 0.3) - int(needed_size * 0.2)
                    )
                )
                if not types:
                    types = ["simple"] * needed_size
                random.shuffle(types)
                if round_idx > 1:
                    logger.info(
                        f"🔄 启动第 {round_idx} 轮差额补偿生成: 当前已完成 {len(results)}/{target_size} 题，补充派发 {len(types)} 个生成任务..."
                    )

                tasks = [_worker(evo_type, client) for evo_type in types]
                await asyncio.gather(*tasks)

        return results[:target_size]

    async def reverify_stale_case(
        self,
        client: httpx.AsyncClient,
        case: Dict[str, Any],
        relevant_chunks: List[Dict[str, Any]],
    ) -> Dict[str, Any]:
        combined_text = "\n\n---\n\n".join(c["text"] for c in relevant_chunks)
        prompt = PROMPT_REVERIFY.format(
            context=combined_text[:2400],
            question=case["question"],
            old_gt=case["ground_truth"],
        )
        res = await self._call_llm(client, prompt)
        if res and "ground_truth" in res:
            case["ground_truth"] = res["ground_truth"]
            case["lifecycle_tag"] = "ACTIVE"
            case["contexts"] = [c["text"] for c in relevant_chunks]
            case["source_chunk_ids"] = [c["chunk_id"] for c in relevant_chunks if c.get("chunk_id")]
            case["reverified_note"] = res.get("change_summary", "Updated from modified doc chunks")
            logger.info(f"   🔄 已重校题目 {case['test_id']} 的标准答案 (命中 {len(relevant_chunks)} 个相关切片)")
        return case


# ----------------------------------------------------------------------
# 6. Lifecycle CRUD Incremental Evolution Engine
# ----------------------------------------------------------------------
async def evolve_lifecycle_dataset(
    base_dataset_path: Path,
    current_manifest: Dict[str, Any],
    current_chunks: List[Dict[str, Any]],
    target_size: int,
    base_url: str,
    api_key: str,
    model: str,
    checkpoint_path: Optional[Path] = None,
    concurrency: int = 4,
    graph_bridges: Optional[Dict[str, Any]] = None,
) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    """
    Diffs current physical storage against base dataset manifest:
    - ADD: Generates new questions for new docs + cross-generation multi-hop.
    - MODIFY: Locates exact/similar chunks and re-verifies ground truth.
    - DELETE: Converts obsolete questions into Negative/Refusal QA (Huawei RGB).
    """
    logger.info(f"🔍 启动生命周期 CRUD 差量演化分析: 基准文件={base_dataset_path}")
    base_data = json.loads(base_dataset_path.read_text(encoding="utf-8"))
    base_manifest = base_data.get("corpus_manifest", {})
    base_docs_map = {d["doc_id"]: d for d in base_manifest.get("docs", [])}
    curr_docs_map = {d["doc_id"]: d for d in current_manifest.get("docs", [])}

    base_cases: List[Dict[str, Any]] = base_data.get("test_cases", [])
    synthesizer = NativeSynthesizer(base_url, api_key, model)

    new_doc_ids = set(curr_docs_map.keys()) - set(base_docs_map.keys())
    deleted_doc_ids = set(base_docs_map.keys()) - set(curr_docs_map.keys())
    common_doc_ids = set(base_docs_map.keys()) & set(curr_docs_map.keys())

    modified_doc_ids = {
        doc_id
        for doc_id in common_doc_ids
        if base_docs_map[doc_id].get("content_hash") != curr_docs_map[doc_id].get("content_hash")
    }

    logger.info(
        f"📊 差量探测结果: 新增文档={len(new_doc_ids)}篇, 变更文档={len(modified_doc_ids)}篇, 移除文档={len(deleted_doc_ids)}篇"
    )

    for case in base_cases:
        case_doc_ids = set(case.get("source_doc_ids", []))
        if case_doc_ids & deleted_doc_ids:
            logger.info(f"🛡️ [负样本转化] 题目 {case['test_id']} 所属文档已删除，自动转为负面拒答考题！")
            case["evolution_type"] = "refusal_verification"
            case["lifecycle_tag"] = "REFUSAL_NEGATIVE"
            case["ground_truth"] = "知识库中已不存在该文档或规范信息，系统应当明确表示未找到相关内容或拒答，严禁编造幻觉。"
            case["contexts"] = []

    if modified_doc_ids:
        async with httpx.AsyncClient(timeout=60.0) as client:
            for case in base_cases:
                case_doc_ids = set(case.get("source_doc_ids", []))
                hit_mod = case_doc_ids & modified_doc_ids
                if hit_mod and case.get("lifecycle_tag") != "REFUSAL_NEGATIVE":
                    candidate_chunks = [c for c in current_chunks if c.get("doc_id") in hit_mod]
                    relevant = _locate_relevant_chunks(case, candidate_chunks, top_k=2)
                    if relevant:
                        await synthesizer.reverify_stale_case(client, case, relevant)

    new_cases: List[Dict[str, Any]] = []
    if new_doc_ids:
        new_chunks = [c for c in current_chunks if c.get("doc_id") in new_doc_ids]
        existing_chunks = [c for c in current_chunks if c.get("doc_id") not in new_doc_ids]
        logger.info(f"✨ 正在为新增的 {len(new_doc_ids)} 篇文档生成 {target_size} 道增量题库（含跨代多跳）...")
        new_cases = await synthesizer.generate_cases(
            chunks=new_chunks,
            target_size=target_size,
            existing_chunks=existing_chunks,
            prefix="DELTA",
            checkpoint_path=checkpoint_path,
            concurrency=concurrency,
            graph_bridges=graph_bridges,
            project_id=current_manifest.get("project_id", ""),
            snapshot_hash=current_manifest.get("snapshot_hash", ""),
        )

    all_cases = base_cases + new_cases
    for d in current_manifest.get("docs", []):
        if d["doc_id"] in new_doc_ids:
            d["lifecycle_status"] = "NEW_ADDED"
        elif d["doc_id"] in modified_doc_ids:
            d["lifecycle_status"] = "MODIFIED"
        else:
            d["lifecycle_status"] = "ACTIVE"

    for del_id in deleted_doc_ids:
        del_meta = base_docs_map[del_id].copy()
        del_meta["lifecycle_status"] = "DELETED_CONVERTED_REFUSAL"
        current_manifest["docs"].append(del_meta)

    return current_manifest, all_cases


# ----------------------------------------------------------------------
# 7. MLflow Dataset Registration Helper
# ----------------------------------------------------------------------
def sync_dataset_to_mlflow(
    dataset_path: Path,
    dataset_name: str,
    total_cases: int,
    engine: str,
    project_id: str,
    tracking_uri: Optional[str] = None,
    experiment_name: str = "lightrag-benchmark-suite",
):
    """Registers synthesized dataset to remote MLflow platform."""
    try:
        from evaluation.mlflow_adapter import MLflowEvaluationTracker

        tracker = MLflowEvaluationTracker(
            tracking_uri=tracking_uri,
            experiment_name=experiment_name,
            enabled=True,
        )
        run_name = f"dataset_synth_{engine}_{total_cases}cases"
        with tracker.start_run(
            run_name=run_name,
            tags={"task": "dataset_generation", "engine": engine, "project": project_id},
        ):
            if tracker.active_run:
                tracker.log_params({
                    "dataset_name": dataset_name,
                    "engine": engine,
                    "project_id": project_id,
                    "total_cases": total_cases,
                })
                try:
                    data = json.loads(dataset_path.read_text(encoding="utf-8"))
                    cases = data.get("test_cases", [])
                    table_rows = [
                        {
                            "test_id": c.get("test_id", ""),
                            "evolution_type": c.get("evolution_type", ""),
                            "lifecycle_tag": c.get("lifecycle_tag", "ACTIVE"),
                            "question": c.get("question", ""),
                            "ground_truth": c.get("ground_truth", ""),
                            "contexts_count": len(c.get("contexts", [])),
                            "sources": ", ".join(c.get("source_docs", [])),
                        }
                        for c in cases
                    ]
                    if table_rows:
                        import pandas as pd
                        import mlflow

                        df = pd.DataFrame(table_rows)
                        mlflow.log_table(data=df, artifact_file="synthesized_cases_preview.json")
                except Exception as ex:
                    logger.warning(f"⚠️ 生成用例大表预览跳过: {ex}")

                tracker.log_artifacts([dataset_path])
                print(f"📡 [MLflow] 数据集与用例大表已成功归档至平台，Run ID: {tracker.run_id}")
    except Exception as e:
        logger.warning(f"⚠️ MLflow 数据集归档告警: {e}")


# ----------------------------------------------------------------------
# 8. Main CLI Entry
# ----------------------------------------------------------------------
async def main_async():
    parser = argparse.ArgumentParser(description="Graph-Guided Dataset Synthesizer Agent for LightRAG")
    parser.add_argument("--from-project", type=str, default=None, help="Extract corpus from LightRAG physical storage")
    parser.add_argument("--docs-dir", type=Path, default=Path(__file__).parent / "documents", help="Fallback docs dir")
    parser.add_argument(
        "--output",
        type=Path,
        default=Path(__file__).parent / "datasets" / "lineage_benchmark.json",
        help="Path for generated output JSON",
    )
    parser.add_argument("--base-dataset", type=Path, default=None, help="Base dataset JSON for incremental evolution")
    parser.add_argument("--incremental", action="store_true", default=False, help="Enable CRUD incremental evolution")
    parser.add_argument("--size", type=int, default=4, help="Number of synthetic test cases to generate")
    parser.add_argument(
        "--engine",
        type=str,
        default="native",
        choices=["native", "deepeval", "ragas"],
        help="Synthesis engine (currently native Graph-Guided Agent; others fall back to native)",
    )
    parser.add_argument("--project", type=str, default="eval_benchmark", help="LightRAG project ID for test cases")
    parser.add_argument("--no-critic", action="store_true", default=False, help="Disable LLM Critic verification gate")
    parser.add_argument("--mlflow", dest="mlflow_enabled", action="store_true", default=True, help="Sync to MLflow")
    parser.add_argument("--no-mlflow", dest="mlflow_enabled", action="store_false", help="Disable MLflow sync")
    parser.add_argument(
        "--mlflow-tracking-uri",
        type=str,
        default=os.getenv("MLFLOW_TRACKING_URI", "http://49.233.222.54:9128"),
        help="Target MLflow tracking server",
    )

    args = parser.parse_args()

    if args.engine != "native":
        logger.warning(f"⚠️ 引擎 '{args.engine}' 当前已统一收口至原生图谱感知出题 Agent (native)，自动回退使用 native。")

    base_url = (
        os.getenv("EVAL_LLM_BINDING_HOST")
        or os.getenv("LLM_BINDING_HOST")
        or os.getenv("LLM_BASE_URL")
        or "https://hk-api.maomaoai.pro/v1"
    )
    api_key = (
        os.getenv("EVAL_LLM_BINDING_API_KEY")
        or os.getenv("LLM_BINDING_API_KEY")
        or os.getenv("LLM_API_KEY")
        or os.getenv("OPENAI_API_KEY", "")
    )
    model = os.getenv("EVAL_LLM_MODEL") or os.getenv("LLM_MODEL") or "deepseek-v4.1-flash"
    project_id = args.from_project or args.project

    print("=" * 80)
    print("🧬 启动 LightRAG 图谱感知全生命周期出题 Agent (Graph-Guided Synthesizer Agent)")
    print(f"   • 项目血缘绑定: {project_id}")
    print(f"   • 合成引擎:    native (Graph-Guided + Critic)")
    print(f"   • 增量演化模式: {'开启 (基于 ' + str(args.base_dataset) + ')' if args.incremental else '关闭 (全量生成)'}")
    print(f"   • 目标输出:    {args.output}")
    print(f"   • 裁判大模型:  {model}", flush=True)
    print(f"   • MLflow 登记: {'开启 (' + args.mlflow_tracking_uri + ')' if args.mlflow_enabled else '关闭'}", flush=True)
    print("=" * 80, flush=True)
    print("[PROGRESS: 15%]", flush=True)

    graph_bridges: Dict[str, Any] = {}
    if args.from_project:
        manifest, chunks = extract_project_corpus(args.from_project)
        graph_bridges = load_project_graph_bridges(args.from_project)
    else:
        manifest, chunks = load_documents_from_dir(args.docs_dir)

    if not chunks:
        print("❌ 未加载到任何有效切片，程序退出！", flush=True)
        sys.exit(1)

    print("[PROGRESS: 25%]", flush=True)

    checkpoint_path = args.output.parent / f".chk_{args.output.name}"
    concurrency = int(os.getenv("SYNTHESIZER_CONCURRENCY", "4"))
    enable_critic = False if args.no_critic else None

    if args.incremental and args.base_dataset and args.base_dataset.exists():
        manifest, test_cases = await evolve_lifecycle_dataset(
            base_dataset_path=args.base_dataset,
            current_manifest=manifest,
            current_chunks=chunks,
            target_size=args.size,
            base_url=base_url,
            api_key=api_key,
            model=model,
            checkpoint_path=checkpoint_path,
            concurrency=concurrency,
            graph_bridges=graph_bridges,
        )
    else:
        synthesizer = NativeSynthesizer(
            base_url=base_url,
            api_key=api_key,
            model=model,
            enable_critic=enable_critic,
        )
        test_cases = await synthesizer.generate_cases(
            chunks=chunks,
            target_size=args.size,
            checkpoint_path=checkpoint_path,
            concurrency=concurrency,
            graph_bridges=graph_bridges,
            project_id=manifest.get("project_id", project_id),
            snapshot_hash=manifest.get("snapshot_hash", ""),
        )

    if not test_cases:
        print("❌ 评测题生成失败或为空！", flush=True)
        sys.exit(1)

    for tc in test_cases:
        tc["project"] = project_id

    args.output.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "dataset_id": f"ds_{project_id}_{int(time.time())}",
        "project_id": project_id,
        "engine": "native",
        "model": model,
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "total_cases": len(test_cases),
        "corpus_manifest": manifest,
        "test_cases": test_cases,
    }
    with open(args.output, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)

    if checkpoint_path.exists():
        try:
            checkpoint_path.unlink()
            logger.info(f"🧹 临时 Checkpoint 已安全移除: {checkpoint_path.name}")
        except Exception:
            pass

    print(f"[TOTAL_CASES: {len(test_cases)}]", flush=True)
    print("[PROGRESS: 90%]", flush=True)
    print("\n" + "=" * 80, flush=True)
    print(f"🎉 评测集与血缘契约构建成功！共计 {len(test_cases)} 题已保存至: {args.output}", flush=True)
    print("=" * 80, flush=True)

    if args.mlflow_enabled:
        sync_dataset_to_mlflow(
            dataset_path=args.output,
            dataset_name=args.output.name,
            total_cases=len(test_cases),
            engine="native",
            project_id=project_id,
            tracking_uri=args.mlflow_tracking_uri,
        )
    print("[PROGRESS: 100%]", flush=True)


def main():
    asyncio.run(main_async())


if __name__ == "__main__":
    main()
