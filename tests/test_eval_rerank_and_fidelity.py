import json
import sqlite3
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from fastapi import FastAPI
from starlette.testclient import TestClient

from evaluation.query_client import query_lightrag_ordered
import run_lightrag_webui_server as srv


def _make_ops_client() -> TestClient:
    """Builds a TestClient against ops_router without triggering global LightRAG lifespan teardown."""
    test_app = FastAPI()
    test_app.include_router(srv.ops_router)
    return TestClient(test_app)


def test_ordered_chunks_endpoint_preserves_rerank_order_and_unknown_source():
    """Verifies /ops/evaluation/query returns post-rerank chunk order instead of file-frequency grouping."""
    route_paths = {getattr(r, "path", "") for r in srv.app.routes}
    assert "/ops/evaluation/query" in route_paths

    fake_rag = MagicMock()
    fake_rag.rerank_model_func = object()
    fake_rag.min_rerank_score = 0.25
    fake_rag.aquery_llm = AsyncMock(
        return_value={
            "llm_response": {"content": "Reranked answer", "llm_generated": True},
            "data": {
                "chunks": [
                    {
                        "reference_id": "2",
                        "chunk_id": "c-b1",
                        "file_path": "file_b.md",
                        "content": "Rank 1 golden chunk from file_b",
                        "rerank_score": 0.96,
                    },
                    {
                        "reference_id": "1",
                        "chunk_id": "c-a1",
                        "file_path": "file_a.md",
                        "content": "Rank 2 chunk from file_a",
                        "rerank_score": 0.72,
                    },
                    {
                        "reference_id": "",
                        "chunk_id": "c-u1",
                        "file_path": "unknown_source",
                        "content": "Rank 3 chunk with unknown_source",
                        "rerank_score": 0.65,
                    },
                    {
                        "reference_id": "1",
                        "chunk_id": "c-a2",
                        "file_path": "file_a.md",
                        "content": "Rank 4 noise chunk from file_a",
                        "rerank_score": 0.41,
                    },
                ],
                "references": [
                    {"reference_id": "1", "file_path": "file_a.md"},
                    {"reference_id": "2", "file_path": "file_b.md"},
                ],
            },
        }
    )

    with patch.object(srv.dynamic_rag_proxy, "ensure_instance", AsyncMock(return_value=fake_rag)):
        with _make_ops_client() as client:
            res = client.post(
                "/ops/evaluation/query",
                json={
                    "query": "What is the golden fact?",
                    "mode": "mix",
                    "project_id": "proj_x",
                    "top_k": 30,
                    "chunk_top_k": 4,
                    "enable_rerank": True,
                },
            )

    assert res.status_code == 200, res.text
    body = res.json()
    assert body["response"] == "Reranked answer"
    contents = [c["content"] for c in body["ordered_chunks"]]
    assert contents == [
        "Rank 1 golden chunk from file_b",
        "Rank 2 chunk from file_a",
        "Rank 3 chunk with unknown_source",
        "Rank 4 noise chunk from file_a",
    ]
    meta = body["retrieval_meta"]
    assert meta["rerank_configured"] is True
    assert meta["rerank_effective"] is True
    assert meta["top_k"] == 30
    assert meta["chunk_top_k"] == 4
    assert meta["chunks_count"] == 4


@pytest.mark.asyncio
async def test_ordered_query_client_uses_ops_and_falls_back_to_query_data():
    """Verifies query_lightrag_ordered prefers /ops/evaluation/query and falls back to /query/data."""
    def handler_ops(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/ops/evaluation/query"
        return httpx.Response(
            200,
            json={
                "response": "ans-ops",
                "ordered_chunks": [
                    {"content": "first-chunk", "rerank_score": 0.9},
                    {"content": "second-chunk", "rerank_score": 0.5},
                ],
                "retrieval_meta": {"rerank_effective": True},
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler_ops)) as client:
        res1 = await query_lightrag_ordered(
            client, "http://test", "hello world", "proj1", "", top_k=20, chunk_top_k=5, enable_rerank=True
        )
    assert res1["answer"] == "ans-ops"
    assert res1["contexts"] == ["first-chunk", "second-chunk"]
    assert res1["retrieval_meta"]["rerank_effective"] is True

    def handler_fallback(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/ops/evaluation/query":
            return httpx.Response(404, json={"detail": "Not found"})
        if request.url.path == "/query":
            return httpx.Response(
                200,
                json={
                    "response": "ans-fb",
                    "references": [{"reference_id": "1", "file_path": "a.md", "content": ["wrong-order"]}],
                },
            )
        if request.url.path == "/query/data":
            return httpx.Response(
                200,
                json={
                    "status": "success",
                    "data": {"chunks": [{"content": "qd-first"}, {"content": "qd-second"}]},
                },
            )
        raise AssertionError(f"Unexpected path {request.url.path}")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler_fallback)) as client:
        res2 = await query_lightrag_ordered(client, "http://test", "hello world", "proj1", "")
    assert res2["answer"] == "ans-fb"
    assert res2["contexts"] == ["qd-first", "qd-second"]


def test_dataset_update_preserves_test_cases_and_metadata(tmp_path):
    """Verifies PUT /ops/evaluation/datasets/{name} writes test_cases and preserves metadata."""
    ds_file = tmp_path / "test_rgb_sample.json"
    original = {
        "dataset_name": "test_rgb_sample",
        "project": "eval_rgb_zh",
        "corpus_manifest": {"project_id": "eval_rgb_zh", "source_docs": ["a.md"]},
        "test_cases": [
            {
                "test_id": "rgb_1",
                "question": "Q1",
                "ground_truth": "A1",
                "contexts": ["ctx1"],
                "challenge_type": "counterfactual_robustness",
                "assertion_rule": "detect_error_or_resist_counterfactual",
                "counterfactual_fake_answer": "FAKE",
                "source_docs": ["a.md"],
            }
        ],
    }
    ds_file.write_text(json.dumps(original, ensure_ascii=False, indent=2), encoding="utf-8")

    with patch.object(srv, "datasets_dir", tmp_path):
        with _make_ops_client() as client:
            put_res = client.put(
                "/ops/evaluation/datasets/test_rgb_sample.json",
                json={
                    "corpus_manifest": original["corpus_manifest"],
                    "cases": [
                        {
                            **original["test_cases"][0],
                            "ground_truth": "A1-updated",
                        }
                    ],
                },
            )
            assert put_res.status_code == 200, put_res.text

            get_res = client.get("/ops/evaluation/datasets/test_rgb_sample.json")
            assert get_res.status_code == 200

    saved = json.loads(ds_file.read_text(encoding="utf-8"))
    assert "test_cases" in saved
    assert "cases" not in saved
    assert saved["dataset_name"] == "test_rgb_sample"
    assert saved["total_cases"] == 1
    assert saved["test_cases"][0]["ground_truth"] == "A1-updated"
    assert saved["test_cases"][0]["challenge_type"] == "counterfactual_robustness"
    assert saved["test_cases"][0]["counterfactual_fake_answer"] == "FAKE"


def test_compare_runs_matches_by_question_and_assertion_metrics(tmp_path):
    """Verifies compare endpoint & diagnosis tool align cases by question and include assertion metrics."""
    from catalog_manager import CatalogManager
    import catalog_manager as cm_mod
    from evaluation.diagnosis.tools import DiagnosisToolbox

    db_path = tmp_path / "cmp_catalog.db"
    cm = CatalogManager(db_path=str(db_path))

    res_dir = tmp_path / "results"
    res_dir.mkdir(parents=True, exist_ok=True)

    base_cases = [
        {
            "test_number": 1,
            "question": "Q-Alpha",
            "ground_truth": "GT-Alpha",
            "answer": "Ans-Alpha-Base",
            "contexts": ["ctx-1"],
            "scores": {
                "faithfulness": 0.6,
                "answer_relevancy": 0.7,
                "contextual_recall": 0.6,
                "contextual_precision": 0.5,
                "counterfactual_assertion": 0.5,
            },
            "overall_score": 0.58,
            "all_passed": False,
        },
        {
            "test_number": 2,
            "question": "Q-Beta",
            "ground_truth": "GT-Beta",
            "answer": "Ans-Beta-Base",
            "contexts": ["ctx-2"],
            "scores": {
                "faithfulness": 0.9,
                "answer_relevancy": 0.9,
                "contextual_recall": 0.9,
                "contextual_precision": 0.9,
                "counterfactual_assertion": 1.0,
            },
            "overall_score": 0.92,
            "all_passed": True,
        },
    ]
    comp_cases = [
        {
            "test_number": 1,
            "question": "Q-Beta",
            "ground_truth": "GT-Beta",
            "answer": "Ans-Beta-Comp",
            "contexts": ["ctx-2"],
            "scores": {
                "faithfulness": 0.95,
                "answer_relevancy": 0.95,
                "contextual_recall": 0.95,
                "contextual_precision": 0.95,
                "counterfactual_assertion": 1.0,
            },
            "overall_score": 0.96,
            "all_passed": True,
        },
        {
            "test_number": 2,
            "question": "Q-Alpha",
            "ground_truth": "GT-Alpha",
            "answer": "Ans-Alpha-Comp",
            "contexts": ["ctx-1"],
            "scores": {
                "faithfulness": 0.9,
                "answer_relevancy": 0.9,
                "contextual_recall": 0.9,
                "contextual_precision": 0.9,
                "counterfactual_assertion": 1.0,
            },
            "overall_score": 0.92,
            "all_passed": True,
        },
    ]

    (res_dir / "base.json").write_text(json.dumps(base_cases), encoding="utf-8")
    (res_dir / "comp.json").write_text(json.dumps(comp_cases), encoding="utf-8")

    cm.record_eval_run("t_base", "p1", "ds.json", ["mix"], top_k=40)
    cm.update_eval_run("t_base", "completed", 100, overall_score=0.75, pass_rate=0.5, metrics_summary={}, report_file="base.json")
    cm.record_eval_run("t_comp", "p1", "ds.json", ["mix"], top_k=40)
    cm.update_eval_run("t_comp", "completed", 100, overall_score=0.94, pass_rate=1.0, metrics_summary={}, report_file="comp.json")

    tb = DiagnosisToolbox(repo_root=tmp_path, catalog_mgr=cm, storage_root=tmp_path)
    tb.results_dir = res_dir
    diag_cmp = tb.tool_compare_eval_runs("t_base", "t_comp")
    assert "counterfactual_assertion" in diag_cmp["metrics_diff"]
    assert diag_cmp["metrics_diff"]["counterfactual_assertion"]["baseline"] == 0.75
    assert diag_cmp["metrics_diff"]["counterfactual_assertion"]["comparison"] == 1.0
    assert diag_cmp["win_tie_loss"]["improved_count"] == 1

    with patch.object(cm_mod, "catalog_mgr", cm), patch.object(srv, "repo_root", tmp_path):
        (tmp_path / "evaluation").mkdir(exist_ok=True)
        (tmp_path / "evaluation" / "results").symlink_to(res_dir)
        with _make_ops_client() as client:
            res = client.post(
                "/ops/evaluation/runs/compare",
                json={"targets": [{"task_id": "t_base", "mode": "mix"}, {"task_id": "t_comp", "mode": "mix"}]},
            )
    assert res.status_code == 200, res.text
    data = res.json()
    assert "counterfactual_assertion" in data["macro_summary"]["metrics"]
    assert data["macro_summary"]["metrics"]["counterfactual_assertion"]["delta"] == 0.25
    alpha_diff = next(c for c in data["case_comparisons"] if c["query"] == "Q-Alpha")
    assert alpha_diff["baseline"]["answer"] == "Ans-Alpha-Base"
    assert alpha_diff["comparison"]["answer"] == "Ans-Alpha-Comp"
    assert alpha_diff["verdict"] == "improved"


def test_eval_run_params_persistence_and_migration(tmp_path):
    """Verifies chunk_top_k, enable_rerank, user_prompt, max_total_tokens persist & migrate cleanly."""
    from catalog_manager import CatalogManager

    db_path = tmp_path / "legacy_catalog.db"
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            """
            CREATE TABLE eval_runs (
                task_id TEXT PRIMARY KEY,
                project_id TEXT,
                dataset_name TEXT,
                modes_json TEXT,
                top_k INTEGER DEFAULT 40,
                limit_count INTEGER,
                status TEXT,
                progress INTEGER DEFAULT 0,
                runs_json TEXT,
                result_url TEXT,
                created_at TEXT,
                completed_at TEXT
            );
            """
        )
        conn.commit()

    cm = CatalogManager(db_path=str(db_path))
    cm.record_eval_run(
        task_id="t_rerank_false",
        project_id="p1",
        dataset_name="ds.json",
        modes=["mix"],
        top_k=40,
        chunk_top_k=8,
        enable_rerank=False,
        user_prompt="Only answer from context",
        max_total_tokens=16000,
        params={"concurrency": 3, "enable_rerank": False, "chunk_top_k": 8},
    )
    cm.record_eval_run(
        task_id="t_rerank_none",
        project_id="p1",
        dataset_name="ds.json",
        modes=["mix"],
        top_k=40,
        enable_rerank=None,
    )

    r_false = cm.get_eval_run("t_rerank_false")
    assert r_false is not None
    assert r_false["chunk_top_k"] == 8
    assert r_false["enable_rerank"] is False
    assert r_false["user_prompt"] == "Only answer from context"
    assert r_false["max_total_tokens"] == 16000
    assert r_false["params"]["chunk_top_k"] == 8

    r_none = cm.get_eval_run("t_rerank_none")
    assert r_none is not None
    assert r_none["enable_rerank"] is None


def test_judge_context_limit_aligns_with_chunk_top_k(monkeypatch):
    """Verifies judge max_contexts aligns with effective chunk_top_k (>=20) up to safe cap."""
    from evaluation.deepeval_runner import resolve_judge_max_contexts

    monkeypatch.delenv("EVAL_MAX_CONTEXTS", raising=False)
    monkeypatch.delenv("EVAL_MAX_CONTEXTS_CAP", raising=False)

    assert resolve_judge_max_contexts(None) == 20
    assert resolve_judge_max_contexts(20) == 20
    assert resolve_judge_max_contexts(30) == 30
    assert resolve_judge_max_contexts(8) == 20
    assert resolve_judge_max_contexts(100) == 50


def test_matrix_isolation_and_variant_keys(tmp_path):
    """Verifies task-isolated matrix breakdown never leaks files from unrelated concurrent runs."""
    from evaluation.deepeval_runner import build_variant_key, parse_rerank_matrix_arg
    from catalog_manager import CatalogManager
    import catalog_manager as cm_mod

    assert build_variant_key("mix", 40, 8, True) == "mix_topk40_ctk8_rerank_on"
    assert build_variant_key("mix", 40, 8, False) == "mix_topk40_ctk8_rerank_off"
    assert parse_rerank_matrix_arg("true,false,default") == [True, False, None]

    res_dir = tmp_path / "evaluation" / "results"
    res_dir.mkdir(parents=True, exist_ok=True)
    (res_dir / "deepeval_report_20261202_000001.json").write_text(
        json.dumps([{"question": "WRONG_TASK", "overall_score": 0.1, "all_passed": False, "scores": {}}]),
        encoding="utf-8",
    )

    task_id = "eval_task_iso_01"
    task_dir = res_dir / task_id
    task_dir.mkdir(parents=True, exist_ok=True)
    (task_dir / "r_on.json").write_text(
        json.dumps([{"test_number": 1, "question": "Q1", "overall_score": 0.9, "all_passed": True, "scores": {"contextual_precision": 0.95}}]),
        encoding="utf-8",
    )
    (task_dir / "r_off.json").write_text(
        json.dumps([{"test_number": 1, "question": "Q1", "overall_score": 0.6, "all_passed": False, "scores": {"contextual_precision": 0.55}}]),
        encoding="utf-8",
    )
    summary = {
        "type": "matrix_summary",
        "task_id": task_id,
        "mode_results": [
            {
                "variant_key": "mix_topk40_rerank_on",
                "mode": "mix",
                "top_k": 40,
                "enable_rerank": True,
                "overall_score": 0.9,
                "pass_rate": 1.0,
                "metrics": {"contextual_precision": 0.95},
                "report_file": f"{task_id}/r_on.json",
            },
            {
                "variant_key": "mix_topk40_rerank_off",
                "mode": "mix",
                "top_k": 40,
                "enable_rerank": False,
                "overall_score": 0.6,
                "pass_rate": 0.0,
                "metrics": {"contextual_precision": 0.55},
                "report_file": f"{task_id}/r_off.json",
            },
        ],
    }
    (task_dir / "deepeval_matrix_summary_20261202_120000.json").write_text(
        json.dumps(summary), encoding="utf-8"
    )

    cm = CatalogManager(db_path=str(tmp_path / "iso.db"))
    cm.record_eval_run(task_id, "p1", "ds.json", ["mix"], top_k=40, enable_rerank=None)
    cm.update_eval_run(task_id, "completed", 100, overall_score=0.75, pass_rate=0.5)

    with patch.object(srv, "repo_root", tmp_path), patch.object(cm_mod, "catalog_mgr", cm):
        with _make_ops_client() as client:
            d_on = client.get(f"/ops/evaluation/runs/{task_id}?mode=mix_topk40_rerank_on")
            d_off = client.get(f"/ops/evaluation/runs/{task_id}?mode=mix_topk40_rerank_off")

    assert d_on.status_code == 200
    assert d_off.status_code == 200
    assert d_on.json()["overall_score"] == 0.9
    assert d_off.json()["overall_score"] == 0.6
    assert d_on.json()["cases"][0]["question"] == "Q1"
    assert d_off.json()["cases"][0]["scores"]["contextual_precision"] == 0.55


def test_mlflow_url_and_engine_validation(monkeypatch):
    """Verifies unified MLflow experiment ID resolution and explicit rejection of unsupported eval_engine."""
    monkeypatch.setenv("MLFLOW_TRACKING_URI", "http://127.0.0.1:5000")
    monkeypatch.setenv("MLFLOW_EXPERIMENT_ID", "42")

    host, exp_id = srv._resolve_mlflow_base_and_exp_id()
    assert host == "http://127.0.0.1:5000"
    assert exp_id == "42"

    host2, exp_id2 = srv._resolve_mlflow_base_and_exp_id(
        result_url="http://127.0.0.1:5000/#/experiments/17/runs/abc"
    )
    assert exp_id2 == "17"

    with _make_ops_client() as client:
        res = client.post(
            "/ops/evaluation/matrix-run",
            json={"dataset": "business_qa.json", "eval_engine": "ragas"},
        )
    assert res.status_code == 400
    assert "Unsupported eval_engine" in res.json()["detail"]
