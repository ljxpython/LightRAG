import json
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

from evaluation.dataset_generator import (
    CorpusPlanner,
    NativeSynthesizer,
    _locate_relevant_chunks,
    evolve_lifecycle_dataset,
    extract_json_from_llm,
)


def test_extract_json_from_llm_handles_fences_and_trailing_commas():
    raw = """当然，以下是生成的 JSON：
```json
{
  "question": "LightRAG 如何实现零锁版本切换？",
  "ground_truth": "通过 POSIX 原子软链切换。",
}
```
请查收。"""
    parsed = extract_json_from_llm(raw)
    assert parsed is not None
    assert parsed["question"] == "LightRAG 如何实现零锁版本切换？"
    assert parsed["ground_truth"] == "通过 POSIX 原子软链切换。"


def test_locate_relevant_chunks_prefers_exact_chunk_id_then_similarity():
    chunks = [
        {"chunk_id": "c_intro", "doc_id": "d1", "text": "第一章 目录与项目简介，介绍基本背景信息。" * 5},
        {"chunk_id": "c_cas", "doc_id": "d1", "text": "POSIX CAS 原子发布机制通过软链接 active 指向 revisions/rev_N。" * 4},
        {"chunk_id": "c_lease", "doc_id": "d1", "text": "异步读租约管理器负责在旧版本排空前保护正在进行的查询。" * 4},
    ]

    # Exact chunk_id hit
    case_exact = {
        "question": "简介是什么？",
        "ground_truth": "背景",
        "source_chunk_ids": ["c_lease"],
    }
    res_exact = _locate_relevant_chunks(case_exact, chunks, top_k=1)
    assert [c["chunk_id"] for c in res_exact] == ["c_lease"]

    # Re-chunked (chunk_id changed) -> falls back to bigram overlap instead of chunks[0]
    case_rechunked = {
        "question": "POSIX CAS 原子发布机制是如何指向 revisions 的？",
        "ground_truth": "通过软链接 active 指向 revisions/rev_N。",
        "source_chunk_ids": ["old_deleted_id"],
    }
    res_sim = _locate_relevant_chunks(case_rechunked, chunks, top_k=1)
    assert [c["chunk_id"] for c in res_sim] == ["c_cas"]


def test_corpus_planner_graph_guided_multihop_and_stratified_coverage():
    chunks = [
        {"chunk_id": "c1", "doc_id": "doc_a", "source": "a.md", "text": "LightRAG 网关提供 8 个 MCP 工具。" * 6},
        {"chunk_id": "c2", "doc_id": "doc_b", "source": "b.md", "text": "FastMCP 网关通过 JWT 鉴权保护服务。" * 6},
        {"chunk_id": "c3", "doc_id": "doc_c", "source": "c.md", "text": "Docling 解析器提取 PDF 页码定位信息。" * 6},
    ]
    graph_bridges = {
        "entity_chunks": {
            "FastMCP网关": ["c1", "c2"],
        },
        "relation_chunks": {
            "FastMCP网关<SEP>Docling": ["c2", "c3"],
        },
    }
    planner = CorpusPlanner(chunks=chunks, graph_bridges=graph_bridges)

    # Single-chunk round-robin should cover all 3 docs in first 3 picks
    picked_docs = {planner.next_single_chunk()["doc_id"] for _ in range(3)}
    assert picked_docs == {"doc_a", "doc_b", "doc_c"}

    # Multi-hop pair should hit graph bridge rather than random unrelated chunks
    p1, p2, hint = planner.next_multihop_pair()
    assert p1["doc_id"] != p2["doc_id"]
    assert "FastMCP网关" in hint


@pytest.mark.asyncio
async def test_checkpoint_lineage_mismatch_resets_stale_cache(tmp_path: Path):
    chk = tmp_path / ".chk_out.json"
    chk.write_text(
        json.dumps({
            "project_id": "old_project",
            "snapshot_hash": "sha256:oldhash",
            "cases": [{"test_id": "OLD_001", "question": "旧项目的问题？", "ground_truth": "旧答案"}],
        }),
        encoding="utf-8",
    )

    chunks = [
        {"chunk_id": "c1", "doc_id": "d1", "source": "d1.md", "text": "新项目使用独立存储隔离不同租户。" * 6},
    ]
    synth = NativeSynthesizer("http://mock", "k", "m", enable_critic=False)
    with patch.object(
        synth,
        "_call_llm",
        new=AsyncMock(return_value={"question": "新项目如何隔离不同租户？", "ground_truth": "使用独立存储。"}),
    ):
        res = await synth.generate_cases(
            chunks=chunks,
            target_size=1,
            checkpoint_path=chk,
            project_id="new_project",
            snapshot_hash="sha256:newhash",
        )

    assert len(res) == 1
    assert res[0]["question"] == "新项目如何隔离不同租户？"


@pytest.mark.asyncio
async def test_critic_rejects_bad_qa_and_dedup_prevents_duplicates():
    chunks = [
        {"chunk_id": "c1", "doc_id": "d1", "source": "d1.md", "text": "LeaseManager 通过异步读租约实现平滑排空。" * 6},
    ]
    synth = NativeSynthesizer("http://mock", "k", "m", enable_critic=True)

    # 1st generation -> fails critic; 2nd generation -> passes critic
    call_side_effects = [
        {"question": "该组件如何工作？", "ground_truth": "平滑排空。"},  # gen 1 (ambiguous)
        {"passed": False, "reason": "存在悬空指代‘该组件’"},          # critic 1
        {"question": "LeaseManager 如何实现旧版本平滑排空？", "ground_truth": "通过异步读租约实现。"},  # gen 2
        {"passed": True, "reason": "忠实且指代明确"},               # critic 2
    ]
    with patch.object(synth, "_call_llm", new=AsyncMock(side_effect=call_side_effects)):
        res = await synth.generate_cases(chunks=chunks, target_size=1, concurrency=1)

    assert len(res) == 1
    assert "LeaseManager" in res[0]["question"]


@pytest.mark.asyncio
async def test_evolve_lifecycle_dataset_modify_and_delete(tmp_path: Path):
    base_ds = tmp_path / "base.json"
    base_ds.write_text(
        json.dumps({
            "corpus_manifest": {
                "project_id": "p1",
                "docs": [
                    {"doc_id": "doc_mod", "file_name": "mod.md", "content_hash": "h_old"},
                    {"doc_id": "doc_del", "file_name": "del.md", "content_hash": "h_del"},
                ],
            },
            "test_cases": [
                {
                    "test_id": "GEN_001_simple",
                    "question": "Rerank 默认阈值是多少？",
                    "ground_truth": "旧阈值 0.2。",
                    "contexts": ["旧上下文"],
                    "source_doc_ids": ["doc_mod"],
                    "source_chunk_ids": ["missing_old_cid"],
                },
                {
                    "test_id": "GEN_002_simple",
                    "question": "已删除文档的问题？",
                    "ground_truth": "旧答案。",
                    "contexts": ["旧上下文"],
                    "source_doc_ids": ["doc_del"],
                    "source_chunk_ids": ["c_del"],
                },
            ],
        }),
        encoding="utf-8",
    )

    current_manifest = {
        "project_id": "p1",
        "snapshot_hash": "sha256:curr",
        "docs": [
            {"doc_id": "doc_mod", "file_name": "mod.md", "content_hash": "h_new"},
        ],
    }
    current_chunks = [
        {"chunk_id": "c_mod_0", "doc_id": "doc_mod", "source": "mod.md", "text": "本文档为系统总览目录，不包含具体阈值。" * 5},
        {"chunk_id": "c_mod_1", "doc_id": "doc_mod", "source": "mod.md", "text": "Rerank 默认阈值已调整为 0.45，用于过滤低相关切片。" * 5},
    ]

    with patch.object(
        NativeSynthesizer,
        "_call_llm",
        new=AsyncMock(return_value={"ground_truth": "新阈值 0.45。", "change_summary": "阈值更新"}),
    ) as mock_llm:
        _, updated_cases = await evolve_lifecycle_dataset(
            base_dataset_path=base_ds,
            current_manifest=current_manifest,
            current_chunks=current_chunks,
            target_size=2,
            base_url="http://mock",
            api_key="k",
            model="m",
        )

    mod_case = next(c for c in updated_cases if c["test_id"] == "GEN_001_simple")
    del_case = next(c for c in updated_cases if c["test_id"] == "GEN_002_simple")

    assert mod_case["ground_truth"] == "新阈值 0.45。"
    assert "c_mod_1" in mod_case["source_chunk_ids"]
    # Verify the prompt sent to LLM contained the relevant chunk, not just chunks[0]
    sent_prompt = mock_llm.call_args[0][1]
    assert "0.45" in sent_prompt

    assert del_case["lifecycle_tag"] == "REFUSAL_NEGATIVE"
    assert del_case["contexts"] == []
