"""Tests for LightRAG Evaluation Diagnosis Agent (cleaner, skills, tools, and API)."""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

import pytest

from evaluation.diagnosis.cleaner import TraceLogCleaner
from evaluation.diagnosis.skills_loader import list_diagnosis_skills, read_diagnosis_skill
from evaluation.diagnosis.tools import DiagnosisToolbox, safe_calculate


class _FakeCatalog:
    def __init__(self, runs: Dict[str, Dict[str, Any]]):
        self._runs = runs

    def get_eval_run(self, task_id: str) -> Optional[Dict[str, Any]]:
        return self._runs.get(task_id)

    def list_eval_runs(self, project_id: Optional[str] = None, limit: int = 50) -> List[Dict[str, Any]]:
        items = list(self._runs.values())
        if project_id and project_id != "all":
            items = [x for x in items if x.get("project_id") == project_id]
        return items[:limit]


def test_cleaner_redacts_secrets_and_host_paths():
    dirty = (
        "Using key sk-proj-1234567890abcdef and Bearer secret_jwt_token_9988 "
        "at http://admin:superpass123@10.0.0.1:9128/api?token=abcxyz "
        "from /home/ubuntu/lightrag-v2-exploration/LightRAG/eval_data/doc.md "
        "and /Users/alice/work/file.txt"
    )
    cleaned, count = TraceLogCleaner.redact_text(dirty)
    assert "sk-proj-1234567890abcdef" not in cleaned
    assert "secret_jwt_token_9988" not in cleaned
    assert "superpass123" not in cleaned
    assert "abcxyz" not in cleaned
    assert "/home/ubuntu/" not in cleaned
    assert "/Users/alice/" not in cleaned
    assert "<REPO_ROOT>/eval_data/doc.md" in cleaned
    assert count >= 6


def test_cleaner_deduplicates_and_truncates_contexts():
    long_text = "# DocA\n" + ("A" * 1500) + "TAIL_MARKER_XYZ"
    contexts = [
        long_text,
        long_text,
        "short chunk with api_key=my_secret_value_1234",
    ]
    res = TraceLogCleaner.clean_contexts(contexts, max_chars_per_chunk=400, max_chunks=10)
    assert res["total_raw_chunks"] == 3
    assert res["unique_chunks"] == 2
    assert res["duplicate_count"] == 1
    assert res["redacted_count"] >= 1
    items = res["items"]
    assert items[0]["anchor"] == "[Chunk #1 | DocA]"
    assert items[0]["truncated"] is True
    assert "TAIL_MARKER_XYZ" in items[0]["content"]
    assert items[1]["duplicate_of"] == 1
    assert "my_secret_value_1234" not in items[2]["content"]


def test_cleaner_mlflow_trace_waterfall_and_error_extraction():
    trace_data = {
        "trace_id": "tr-123",
        "status": "ERROR",
        "spans": [
            {
                "span_id": "sp1",
                "name": "eval_case_#01",
                "span_type": "CHAIN",
                "status": "ERROR",
                "start_time_ns": 1_000_000_000,
                "end_time_ns": 3_000_000_000,
                "inputs": {"api_key": "sk-1234567890ab", "query": "test"},
                "outputs": {"error": "timeout"},
            },
            {
                "span_id": "sp2",
                "parent_id": "sp1",
                "name": "lightrag_retrieval",
                "span_type": "RETRIEVER",
                "status": "OK",
                "start_time_ns": 1_100_000_000,
                "end_time_ns": 2_600_000_000,
                "inputs": {"mode": "mix"},
                "outputs": {"contexts_count": 8},
            },
        ],
    }
    res = TraceLogCleaner.clean_mlflow_trace(trace_data)
    assert res["trace_id"] == "tr-123"
    assert res["span_count"] == 2
    assert res["total_duration_ms"] == 2000.0
    assert res["redacted_count"] >= 1
    assert len(res["error_spans"]) == 1
    assert res["waterfall"][0]["name"] == "eval_case_#01"
    assert res["waterfall"][1]["duration_ms"] == 1500.0
    assert "***REDACTED***" in res["waterfall"][0]["inputs_preview"]


def test_skills_listing_and_path_traversal_guard():
    skills = list_diagnosis_skills()
    topics = {s["topic"] for s in skills}
    assert len(topics) == 6
    assert "rag-trace-and-funnel-analysis" in topics
    assert "rerank-and-precision-hardening" in topics

    content = read_diagnosis_skill("rerank-and-precision-hardening")
    assert "enable_rerank" in content

    with pytest.raises(ValueError):
        read_diagnosis_skill("../.env")
    with pytest.raises(ValueError):
        read_diagnosis_skill("/etc/passwd")
    with pytest.raises(FileNotFoundError):
        read_diagnosis_skill("non-existent-skill-xyz")


def test_calculate_ast_safety_and_precision():
    assert safe_calculate("(0.85 - 0.62) / 0.62 * 100")["result"] == 37.096774
    assert safe_calculate("round(abs(-3.14159), 2)")["result"] == 3.14
    with pytest.raises(ValueError):
        safe_calculate("10 / 0")
    with pytest.raises(ValueError):
        safe_calculate("__import__('os').system('ls')")
    with pytest.raises(ValueError):
        safe_calculate("2 ** 1000")


@pytest.fixture
def sample_toolbox(tmp_path: Path) -> DiagnosisToolbox:
    results_dir = tmp_path / "evaluation" / "results"
    results_dir.mkdir(parents=True)
    storage_dir = tmp_path / "sandbox_storage"
    active_dir = storage_dir / "__default" / "proj_a" / "active"
    active_dir.mkdir(parents=True)
    (active_dir / "kv_store_full_docs.json").write_text(
        json.dumps({
            "doc-1": {"file_path": "arch.md"},
            "doc-2": {"file_path": "unknown_source"},
        }),
        encoding="utf-8",
    )

    mix_cases = [
        {
            "test_number": 1,
            "question": "Q1",
            "ground_truth": "GT1",
            "answer": "A1",
            "contexts": ["chunk-alpha", "chunk-beta"],
            "scores": {"faithfulness": 1.0, "contextual_precision": 0.35},
            "passed": {"faithfulness": True, "contextual_precision": False},
            "reasons": {"contextual_precision": "irrelevant nodes ranked first"},
            "overall_score": 0.675,
            "all_passed": False,
            "rag_duration_seconds": 4.2,
            "judge_duration_seconds": 8.0,
            "trace_id": "tr-q1",
        },
        {
            "test_number": 2,
            "question": "Q2",
            "ground_truth": "GT2",
            "answer": "A2",
            "contexts": ["chunk-gamma"],
            "scores": {"faithfulness": 1.0, "contextual_precision": 1.0},
            "passed": {"faithfulness": True, "contextual_precision": True},
            "reasons": {},
            "overall_score": 1.0,
            "all_passed": True,
            "rag_duration_seconds": 1.5,
            "judge_duration_seconds": 3.0,
        },
    ]
    hybrid_cases = [
        dict(mix_cases[0], overall_score=0.95, all_passed=True, passed={"faithfulness": True, "contextual_precision": True}),
        dict(mix_cases[1], overall_score=0.50, all_passed=False, passed={"faithfulness": False, "contextual_precision": True}),
    ]
    (results_dir / "mix_report.json").write_text(json.dumps(mix_cases), encoding="utf-8")
    (results_dir / "hybrid_report.json").write_text(json.dumps(hybrid_cases), encoding="utf-8")

    fake_cat = _FakeCatalog({
        "run_1": {
            "task_id": "run_1",
            "project_id": "proj_a",
            "dataset_name": "bench.json",
            "modes": ["mix", "hybrid"],
            "top_k": 40,
            "status": "completed",
            "overall_score": 0.8375,
            "pass_rate": 0.5,
            "report_file": "mix_report.json",
            "metrics_summary": {
                "mode_breakdown": [
                    {"mode": "mix", "overall_score": 0.8375, "pass_rate": 0.5, "report_file": "mix_report.json"},
                    {"mode": "hybrid", "overall_score": 0.725, "pass_rate": 0.5, "report_file": "hybrid_report.json"},
                ]
            },
            "created_at": "2026-11-29T10:00:00Z",
        }
    })

    return DiagnosisToolbox(repo_root=tmp_path, catalog_mgr=fake_cat, storage_root=storage_dir)


async def test_tools_clustering_comparison_and_isolation(sample_toolbox: DiagnosisToolbox):
    overview = sample_toolbox.tool_read_run_overview("run_1", mode="mix")
    assert overview["current_mode"] == "mix"
    assert overview["cases_count"] == 2

    cluster = sample_toolbox.tool_analyze_run_failures("run_1", mode="mix")
    assert cluster["failed_cases"] == 1
    assert cluster["metric_failure_cluster"]["contextual_precision"]["fail_count"] == 1
    assert cluster["worst_failed_cases"][0]["test_number"] == 1

    ev = sample_toolbox.tool_inspect_case_evidence("run_1", 1, mode="mix")
    assert ev["cleaned_contexts"]["total_raw_chunks"] == 2
    chunk_single = sample_toolbox.tool_inspect_case_evidence("run_1", 1, mode="mix", chunk_index=2)
    assert chunk_single["content"] == "chunk-beta"

    comp = sample_toolbox.tool_compare_eval_runs("run_1", "run_1", baseline_mode="mix", comparison_mode="hybrid")
    assert comp["win_tie_loss"]["regressed_count"] == 1
    assert comp["win_tie_loss"]["improved_count"] == 1

    hist = sample_toolbox.tool_list_dataset_run_history(dataset_name="bench.json")
    assert hist["count"] == 1

    corpus = sample_toolbox.tool_inspect_workspace_corpus_and_graph("run_1")
    assert corpus["corpus_docs"]["total_docs"] == 2
    assert corpus["corpus_docs"]["unknown_source_count"] == 1

    # Cross-project isolation check
    res_err = await sample_toolbox.execute(
        "inspect_workspace_corpus_and_graph", {"task_id": "run_1", "project_id": "proj_other"}
    )
    assert "error" in res_err and "越权" in res_err["error"]

    # Plan emission
    plan_res = sample_toolbox.tool_emit_optimization_plan(
        title="启用 Rerank 提升精确度",
        root_cause_layer="retrieval_or_generation_gap",
        summary="无关切片占据前排",
        recommended_params={"mode": "mix", "top_k": 20, "enable_rerank": True},
        action_items=[{"title": "开启 Rerank", "target": "rerank", "before": "false", "after": "true"}],
        tradeoffs=["检索耗时约增加 0.3s"],
        verification_steps=["带入推荐参数重跑 bench.json"],
    )
    assert plan_res["emitted"] is True
    assert plan_res["plan"]["recommended_params"]["enable_rerank"] is True


async def test_tools_mlflow_timeout_graceful_degradation(sample_toolbox: DiagnosisToolbox):
    def _boom(_trace_id: str) -> Dict[str, Any]:
        raise ConnectionError("Connection refused http://admin:secretpass@127.0.0.1:9128")

    sample_toolbox._mlflow_fetcher = _boom
    res = await sample_toolbox.tool_fetch_cleaned_mlflow_trace("run_1", 1, mode="mix")
    assert res["available"] is False
    assert "secretpass" not in res["message"]
    assert "降级" in res["message"]


class _FakeDelta:
    def __init__(self, content=None, tool_calls=None):
        self.content = content
        self.tool_calls = tool_calls


class _FakeChoice:
    def __init__(self, delta):
        self.delta = delta


class _FakeChunk:
    def __init__(self, delta):
        self.choices = [_FakeChoice(delta)]


class _FakeFnDelta:
    def __init__(self, name=None, arguments=None):
        self.name = name
        self.arguments = arguments


class _FakeTCDelta:
    def __init__(self, index=0, tc_id=None, name=None, arguments=None):
        self.index = index
        self.id = tc_id
        self.function = _FakeFnDelta(name=name, arguments=arguments)


async def _async_iter(items):
    for it in items:
        yield it


class _FakeCompletions:
    def __init__(self, script_fn):
        self._script_fn = script_fn
        self.calls = 0

    async def create(self, **kwargs):
        self.calls += 1
        return _async_iter(self._script_fn(self.calls, kwargs))


class _FakeChat:
    def __init__(self, script_fn):
        self.completions = _FakeCompletions(script_fn)


class _FakeOpenAIClient:
    def __init__(self, script_fn):
        self.chat = _FakeChat(script_fn)


async def test_agent_streams_tool_calls_optimization_plan_and_text(sample_toolbox: DiagnosisToolbox):
    from evaluation.diagnosis.agent import stream_diagnosis_chat
    from evaluation.diagnosis.schemas import DiagnosisChatRequest, DiagnosisTargetContext

    def _script(call_idx: int, _kwargs: Dict[str, Any]):
        if call_idx == 1:
            plan_args = json.dumps({
                "title": "开启 Rerank 优化精确度",
                "root_cause_layer": "retrieval_or_generation_gap",
                "summary": "无关切片排前排导致 contextual_precision 偏低",
                "recommended_params": {"mode": "mix", "top_k": 20, "enable_rerank": True},
                "action_items": [{"title": "启用精排", "target": "rerank", "before": "false", "after": "true"}],
            }, ensure_ascii=False)
            return [
                _FakeChunk(_FakeDelta(tool_calls=[
                    _FakeTCDelta(index=0, tc_id="c1", name="analyze_run_failures", arguments='{"task_id": "run_1"}'),
                    _FakeTCDelta(index=1, tc_id="c2", name="emit_optimization_plan", arguments=plan_args),
                ]))
            ]
        return [
            _FakeChunk(_FakeDelta(content="① 定性：")),
            _FakeChunk(_FakeDelta(content="retrieval_or_generation_gap")),
        ]

    req = DiagnosisChatRequest(
        context=DiagnosisTargetContext(task_id="run_1", mode="mix"),
        question="请诊断本场失败原因并给处方",
    )
    events = []
    async for ev, data in stream_diagnosis_chat(req, toolbox=sample_toolbox, client=_FakeOpenAIClient(_script)):
        events.append((ev, data))

    ev_names = [e[0] for e in events]
    assert "tool_call" in ev_names
    assert "tool_result" in ev_names
    assert "optimization_plan" in ev_names
    assert "text_delta" in ev_names
    assert ev_names[-1] == "done"
    assert events[-1][1]["tool_calls_used"] == 2
    assert events[-1][1]["budget_exhausted"] is False


async def test_agent_budget_exhausted_graceful_wrapup(sample_toolbox: DiagnosisToolbox):
    from evaluation.diagnosis.agent import stream_diagnosis_chat
    from evaluation.diagnosis.schemas import DiagnosisChatRequest, DiagnosisTargetContext

    def _always_tools_until_no_tools(_call_idx: int, kwargs: Dict[str, Any]):
        if "tools" in kwargs:
            return [
                _FakeChunk(_FakeDelta(tool_calls=[
                    _FakeTCDelta(index=0, tc_id="c_loop", name="list_diagnosis_skills", arguments="{}")
                ]))
            ]
        return [_FakeChunk(_FakeDelta(content="已达步数上限，给出阶段结论。"))]

    req = DiagnosisChatRequest(
        context=DiagnosisTargetContext(task_id="run_1"),
        question="一直查直到停",
    )
    events = []
    async for ev, data in stream_diagnosis_chat(
        req, toolbox=sample_toolbox, client=_FakeOpenAIClient(_always_tools_until_no_tools), max_tool_calls=1
    ):
        events.append((ev, data))

    texts = "".join(d["content"] for e, d in events if e == "text_delta")
    assert "阶段结论" in texts
    assert events[-1] == ("done", {"tool_calls_used": 1, "budget_exhausted": True})


def test_api_diagnosis_routes_mounted_and_skills_endpoint():
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    import run_lightrag_webui_server as srv

    route_paths = {getattr(r, "path", "") for r in srv.app.routes}
    assert "/ops/evaluation/diagnosis/skills" in route_paths
    assert "/ops/evaluation/diagnosis/chat" in route_paths

    test_app = FastAPI()
    test_app.include_router(srv.ops_router)
    client = TestClient(test_app)
    resp = client.get("/ops/evaluation/diagnosis/skills")
    assert resp.status_code == 200
    assert len(resp.json()["skills"]) == 6

    bad_resp = client.post("/ops/evaluation/diagnosis/chat", json={"bad": "payload"})
    assert bad_resp.status_code == 422


def test_diagnosis_session_persistence_and_rest_endpoints(tmp_path: Path):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from catalog_manager import CatalogManager
    import run_lightrag_webui_server as srv

    temp_cat = CatalogManager(db_path=tmp_path / "diag_test.sqlite")
    res1 = temp_cat.append_diagnosis_turn(
        session_id="diag_abc123",
        context={"task_id": "run_x", "mode": "mix", "test_number": 2, "project_id": "proj_1", "dataset_name": "bench.json"},
        user_message={"id": "u1", "role": "user", "content": "第1轮问题：为什么召回低？"},
        assistant_message={
            "id": "a1",
            "role": "assistant",
            "content": "### 诊断结论\n| 指标 | 分数 |\n|---|---|\n| recall | 0.4 |",
            "tools": [{"name": "analyze_run_failures", "ok": True}],
        },
    )
    assert res1["message_count"] == 2

    res2 = temp_cat.append_diagnosis_turn(
        session_id="diag_abc123",
        context={"task_id": "run_x", "mode": "mix"},
        user_message={"id": "u2", "role": "user", "content": "第2轮追问：给个处方卡"},
        assistant_message={"id": "a2", "role": "assistant", "content": "已生成处方", "plan": {"title": "调优处方"}},
    )
    assert res2["message_count"] == 4

    sess_list = temp_cat.list_diagnosis_sessions(task_id="run_x")
    assert len(sess_list) == 1
    assert sess_list[0]["message_count"] == 4
    assert "第1轮问题" in sess_list[0]["title"]

    full = temp_cat.get_diagnosis_session("diag_abc123")
    assert full is not None and len(full["messages"]) == 4
    assert full["messages"][3]["plan"]["title"] == "调优处方"

    # Verify REST routes mounted on ops_router using patched catalog_mgr
    import catalog_manager as cm_mod
    orig_mgr = cm_mod.catalog_mgr
    cm_mod.catalog_mgr = temp_cat
    try:
        test_app = FastAPI()
        test_app.include_router(srv.ops_router)
        client = TestClient(test_app)

        r_list = client.get("/ops/evaluation/diagnosis/sessions?task_id=run_x")
        assert r_list.status_code == 200
        assert len(r_list.json()["sessions"]) == 1

        r_get = client.get("/ops/evaluation/diagnosis/sessions/diag_abc123")
        assert r_get.status_code == 200
        assert len(r_get.json()["messages"]) == 4

        r_del = client.delete("/ops/evaluation/diagnosis/sessions/diag_abc123")
        assert r_del.status_code == 200
        assert client.get("/ops/evaluation/diagnosis/sessions/diag_abc123").status_code == 404
    finally:
        cm_mod.catalog_mgr = orig_mgr


async def test_agent_filters_intermediate_english_cot_and_recovers_from_length_truncation(
    sample_toolbox: DiagnosisToolbox,
):
    from evaluation.diagnosis.agent import stream_diagnosis_chat
    from evaluation.diagnosis.schemas import DiagnosisChatRequest, DiagnosisTargetContext

    class _FakeChoiceWithReason:
        def __init__(self, delta, finish_reason=None):
            self.delta = delta
            self.finish_reason = finish_reason

    class _FakeChunkWithReason:
        def __init__(self, delta, finish_reason=None):
            self.choices = [_FakeChoiceWithReason(delta, finish_reason)]

    def _script_with_cot_and_length(call_idx: int, kwargs: Dict[str, Any]):
        if call_idx == 1:
            return [
                _FakeChunkWithReason(
                    _FakeDelta(
                        content="Let me check the failures first.",
                        tool_calls=[
                            _FakeTCDelta(
                                index=0, tc_id="c1", name="analyze_run_failures", arguments='{"task_id": "run_1"}'
                            )
                        ],
                    ),
                    finish_reason="tool_calls",
                )
            ]
        if call_idx == 2:
            return [
                _FakeChunkWithReason(
                    _FakeDelta(content="Now I have a clear picture. Let me verify hybrid score could"),
                    finish_reason="length",
                )
            ]
        assert "tools" not in kwargs
        return [
            _FakeChunkWithReason(
                _FakeDelta(content="## ① 定性与证据锚点\n已核实 `run_1` 失败根因为 `contextual_precision` 偏低。"),
                finish_reason="stop",
            )
        ]

    req = DiagnosisChatRequest(
        context=DiagnosisTargetContext(task_id="run_1", mode="mix"),
        question="诊断本场问题",
    )
    events = []
    async for ev, data in stream_diagnosis_chat(
        req, toolbox=sample_toolbox, client=_FakeOpenAIClient(_script_with_cot_and_length)
    ):
        events.append((ev, data))

    full_text = "".join(d["content"] for e, d in events if e == "text_delta")
    assert "Let me check" not in full_text
    assert "Now I have a clear picture" not in full_text
    assert "定性与证据锚点" in full_text
    assert events[-1] == ("done", {"tool_calls_used": 1, "budget_exhausted": False})


async def test_compactor_preserves_evidence_ledger_and_recovers_from_context_overflow(
    sample_toolbox: DiagnosisToolbox,
):
    from evaluation.diagnosis.agent import stream_diagnosis_chat
    from evaluation.diagnosis.compactor import ContextCompactor, EvidenceLedger
    from evaluation.diagnosis.schemas import DiagnosisChatRequest, DiagnosisTargetContext

    # 1. Verify EvidenceLedger deterministically captures exact numbers & Tier-1 folds bulky chunks
    ledger = EvidenceLedger("task_id=run_1 | mode=mix")
    ev = sample_toolbox.tool_inspect_case_evidence("run_1", 1, mode="mix")
    ledger.record_tool_result("inspect_case_evidence", {"task_id": "run_1", "test_number": 1}, ev)
    pinned = ledger.render_pinned_block()
    assert "0.675" in pinned
    assert "contextual_precision" in pinned

    compactor = ContextCompactor(soft_chars=200, hard_chars=1200)
    msgs = [
        {"role": "system", "content": "sys"},
        {"role": "assistant", "content": None, "tool_calls": [{"id": "t1", "function": {"name": "read_diagnosis_skill"}}]},
        {"role": "tool", "tool_call_id": "t1", "content": json.dumps({"topic": "rerank-and-precision-hardening", "content": "X" * 3000})},
        {"role": "user", "content": "recent1"},
        {"role": "assistant", "content": "recent2"},
    ]
    folded, notice = await compactor.compact_if_needed(msgs, ledger)
    assert notice is not None
    assert len(json.dumps(folded)) < 1500

    # 2. Verify 400 context_length_exceeded triggers emergency compaction & auto-retry instead of crashing
    def _overflow_then_recover(call_idx: int, _kwargs: Dict[str, Any]):
        if call_idx == 1:
            raise RuntimeError("Error code: 400 - maximum context length exceeded (context_length_exceeded)")
        if call_idx == 2:
            # Repeat same tool call twice in one turn to also verify deduplication
            return [
                _FakeChunk(_FakeDelta(tool_calls=[
                    _FakeTCDelta(index=0, tc_id="d1", name="read_run_overview", arguments='{"task_id": "run_1"}'),
                    _FakeTCDelta(index=1, tc_id="d2", name="read_run_overview", arguments='{"task_id": "run_1"}'),
                ]))
            ]
        return [_FakeChunk(_FakeDelta(content="## ① 定性与证据锚点\n已自愈压缩并完成诊断。"))]

    req = DiagnosisChatRequest(
        context=DiagnosisTargetContext(task_id="run_1", mode="mix"),
        messages=[
            {"role": "user", "content": "历史长对话" + ("A" * 2000)},
            {"role": "assistant", "content": "历史回复" + ("B" * 2000)},
        ],
        question="继续分析",
    )
    events = []
    async for ev_name, data in stream_diagnosis_chat(
        req, toolbox=sample_toolbox, client=_FakeOpenAIClient(_overflow_then_recover)
    ):
        events.append((ev_name, data))

    txt = "".join(d["content"] for e, d in events if e == "text_delta")
    assert "已自愈压缩并完成诊断" in txt
    assert not any(e == "error" for e, _ in events)
    # Deduplicated identical call in same turn => only 1 real tool_call emitted
    real_tcs = [d["name"] for e, d in events if e == "tool_call" and d["name"] != "context_compaction"]
    assert real_tcs == ["read_run_overview"]


async def test_diagnosis_runner_survives_subscriber_cancel_and_resumes(tmp_path: Path):
    import asyncio
    from catalog_manager import CatalogManager
    from evaluation.diagnosis.runner import DiagnosisRunManager
    from evaluation.diagnosis.schemas import DiagnosisChatRequest, DiagnosisTargetContext

    temp_cat = CatalogManager(db_path=tmp_path / "diag_runner.sqlite")
    mgr = DiagnosisRunManager()
    gate = asyncio.Event()

    async def _slow_stream(req):
        yield ("tool_call", {"name": "read_run_overview", "arguments": {"task_id": req.context.task_id}})
        yield ("tool_result", {"name": "read_run_overview", "ok": True, "preview": "overview ok"})
        await gate.wait()
        yield ("text_delta", {"content": "## ① 定性与证据锚点\n断连后继续执行并持久化成功。"})
        yield ("done", {"tool_calls_used": 1, "budget_exhausted": False})

    req = DiagnosisChatRequest(
        context=DiagnosisTargetContext(task_id="run_runner_1", mode="mix"),
        question="为什么 mix 分数最低？",
    )
    run = mgr.start_run(req, catalog_mgr=temp_cat, stream_fn=_slow_stream)

    # First subscriber disconnects right after first tool_call
    sub1 = mgr.subscribe(run.session_id, offset=0)
    seen1 = []
    async for ev_name, ev_data in sub1:
        seen1.append(ev_name)
        if ev_name == "tool_call":
            await sub1.aclose()
            break
    assert seen1 == ["session", "tool_call"]

    await asyncio.sleep(0.05)
    # List & detail must expose running state and live tools even while DB has nothing yet
    assert temp_cat.get_diagnosis_session(run.session_id) is None
    listed = mgr.merge_session_list([], task_id="run_runner_1")
    assert len(listed) == 1 and listed[0]["active_status"] == "running"
    detail = mgr.merge_session_detail(run.session_id, None)
    assert detail is not None and detail["active_status"] == "running"
    assert detail["messages"][1]["tools"][0]["name"] == "read_run_overview"

    # Let background task finish and attach second subscriber
    gate.set()
    seen2 = [item async for item in mgr.subscribe(run.session_id, offset=0)]
    texts = "".join(d["content"] for e, d in seen2 if e == "text_delta")
    assert "断连后继续执行并持久化成功" in texts
    assert seen2[-1][0] == "done"

    persisted = temp_cat.get_diagnosis_session(run.session_id)
    assert persisted is not None
    assert len(persisted["messages"]) == 2
    assert "断连后继续执行并持久化成功" in persisted["messages"][1]["content"]


async def test_diagnosis_real_http_disconnect_and_stream_resume(tmp_path: Path):
    import asyncio
    import json as _json
    import socket
    import httpx
    import uvicorn
    from fastapi import FastAPI
    import catalog_manager as cm_mod
    import evaluation.diagnosis.runner as runner_mod
    from catalog_manager import CatalogManager
    import run_lightrag_webui_server as srv

    temp_cat = CatalogManager(db_path=tmp_path / "diag_http_resume.sqlite")
    gate = asyncio.Event()

    async def _slow_stream(req):
        yield ("tool_call", {"name": "analyze_run_failures", "arguments": {"task_id": req.context.task_id}})
        yield ("tool_result", {"name": "analyze_run_failures", "ok": True, "preview": "3 failures"})
        await gate.wait()
        yield ("text_delta", {"content": "## 诊断结论\n真实 HTTP 断开后重连续流成功。"})
        yield ("done", {"tool_calls_used": 1, "budget_exhausted": False})

    orig_mgr = cm_mod.catalog_mgr
    orig_runner = runner_mod.diagnosis_run_mgr
    cm_mod.catalog_mgr = temp_cat
    test_runner = runner_mod.DiagnosisRunManager()
    orig_start_run = test_runner.start_run
    test_runner.start_run = lambda req, catalog_mgr, stream_fn=_slow_stream: orig_start_run(
        req, catalog_mgr=catalog_mgr, stream_fn=_slow_stream
    )
    runner_mod.diagnosis_run_mgr = test_runner

    test_app = FastAPI()
    test_app.include_router(srv.ops_router)

    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()

    config = uvicorn.Config(test_app, host="127.0.0.1", port=port, log_level="warning")
    server = uvicorn.Server(config)
    srv_task = asyncio.create_task(server.serve())
    while not server.started:
        await asyncio.sleep(0.02)

    try:
        async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}", timeout=10.0) as client:
            payload = {
                "context": {"task_id": "run_http_1", "mode": "mix"},
                "messages": [],
                "question": "为什么 mix 分数最低？",
            }
            session_id = ""
            async with client.stream("POST", "/ops/evaluation/diagnosis/chat", json=payload) as resp:
                assert resp.status_code == 200
                async for line in resp.aiter_lines():
                    if "\"session_id\"" in line:
                        session_id = _json.loads(line.split("data:", 1)[1].strip())["session_id"]
                    if "analyze_run_failures" in line and "tool_result" not in line:
                        # Hard-close TCP SSE stream mid-flight
                        break

            assert session_id.startswith("diag_")
            await asyncio.sleep(0.08)

            r_list = await client.get("/ops/evaluation/diagnosis/sessions?task_id=run_http_1")
            assert r_list.status_code == 200
            assert r_list.json()["sessions"][0]["active_status"] == "running"

            r_detail = await client.get(f"/ops/evaluation/diagnosis/sessions/{session_id}")
            assert r_detail.status_code == 200
            assert r_detail.json()["active_status"] == "running"
            assert r_detail.json()["messages"][1]["tools"][0]["name"] == "analyze_run_failures"

            gate.set()
            lines = []
            async with client.stream("GET", f"/ops/evaluation/diagnosis/sessions/{session_id}/stream") as stream_resp:
                assert stream_resp.status_code == 200
                async for line in stream_resp.aiter_lines():
                    if line:
                        lines.append(line)

            joined = "\n".join(lines)
            assert "真实 HTTP 断开后重连续流成功" in joined
            assert "event: done" in joined

            await asyncio.sleep(0.05)
            persisted = temp_cat.get_diagnosis_session(session_id)
            assert persisted is not None
            assert "真实 HTTP 断开后重连续流成功" in persisted["messages"][1]["content"]
    finally:
        server.should_exit = True
        await srv_task
        cm_mod.catalog_mgr = orig_mgr
        runner_mod.diagnosis_run_mgr = orig_runner
