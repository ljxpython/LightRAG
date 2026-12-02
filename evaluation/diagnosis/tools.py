"""Read-only diagnostic and analysis tools for the LightRAG Evaluation Diagnosis Agent."""

from __future__ import annotations

import ast
import asyncio
import json
import operator
import os
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from evaluation.diagnosis.cleaner import TraceLogCleaner
from evaluation.diagnosis.schemas import OptimizationPlanPayload
from evaluation.diagnosis.skills_loader import list_diagnosis_skills, read_diagnosis_skill


_BIN_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}
_UNARY_OPS = {
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
}
_SAFE_FUNCS = {
    "abs": abs,
    "round": round,
    "min": min,
    "max": max,
}


def safe_calculate(expression: str) -> Dict[str, Any]:
    """Evaluates arithmetic expressions safely via AST whitelist (no eval/exec)."""
    expr = (expression or "").strip()
    if not expr or len(expr) > 200:
        raise ValueError("表达式为空或长度超过 200 字符")

    try:
        tree = ast.parse(expr, mode="eval")
    except SyntaxError as exc:
        raise ValueError(f"数学表达式语法错误: {exc.msg}") from exc

    def _eval_node(node: ast.AST) -> float | int:
        if isinstance(node, ast.Expression):
            return _eval_node(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
            return node.value
        if isinstance(node, ast.BinOp) and type(node.op) in _BIN_OPS:
            left = _eval_node(node.left)
            right = _eval_node(node.right)
            if isinstance(node.op, (ast.Div, ast.FloorDiv, ast.Mod)) and right == 0:
                raise ValueError("算式存在除零错误")
            if isinstance(node.op, ast.Pow) and abs(right) > 100:
                raise ValueError("幂指数过大，超过安全限制 (<= 100)")
            return _BIN_OPS[type(node.op)](left, right)
        if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY_OPS:
            return _UNARY_OPS[type(node.op)](_eval_node(node.operand))
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in _SAFE_FUNCS:
            if node.keywords:
                raise ValueError("不允许使用关键字参数")
            args = [_eval_node(a) for a in node.args]
            return _SAFE_FUNCS[node.func.id](*args)
        raise ValueError(f"不支持或禁止的表达式节点: {type(node).__name__}")

    result = _eval_node(tree)
    if isinstance(result, float):
        result = round(result, 6)
    return {"expression": expr, "result": result}


class DiagnosisToolbox:
    """Strict read-only toolbox scoped to evaluation runs, cleaned traces, and tenant-isolated corpus."""

    def __init__(
        self,
        repo_root: Optional[Path] = None,
        catalog_mgr: Optional[Any] = None,
        storage_root: Optional[Path] = None,
        mlflow_fetcher: Optional[Callable[[str], Dict[str, Any]]] = None,
    ):
        self.repo_root = Path(repo_root) if repo_root else Path(__file__).resolve().parent.parent.parent
        self.results_dir = self.repo_root / "evaluation" / "results"
        self.storage_root = Path(storage_root) if storage_root else (self.repo_root / "sandbox_storage")
        if catalog_mgr is not None:
            self.catalog_mgr = catalog_mgr
        else:
            from catalog_manager import catalog_mgr as default_catalog_mgr
            self.catalog_mgr = default_catalog_mgr
        self._mlflow_fetcher = mlflow_fetcher

    def _resolve_run_and_cases(
        self, task_id: str, mode: str = ""
    ) -> Tuple[Dict[str, Any], str, List[Dict[str, Any]]]:
        run_info = self.catalog_mgr.get_eval_run(task_id)
        if not run_info:
            raise ValueError(f"未找到评测运行记录 task_id={task_id!r}")

        modes_list = run_info.get("modes") or ["mix"]
        target_mode = mode if (mode and mode in modes_list) else modes_list[0]

        metrics_summary = run_info.get("metrics_summary") or {}
        report_name: Optional[str] = None
        for mb in metrics_summary.get("mode_breakdown", []):
            if mb.get("variant_key") == mode or mb.get("mode") == target_mode:
                report_name = mb.get("report_file")
                break
        if not report_name:
            report_name = run_info.get("report_file")

        cases: List[Dict[str, Any]] = []
        if report_name:
            base_res = self.results_dir.resolve()
            cand_rel = (self.results_dir / report_name).resolve()
            cand_flat = (self.results_dir / Path(report_name).name).resolve()
            candidate = cand_rel if (base_res in cand_rel.parents and cand_rel.is_file()) else cand_flat
            if base_res in candidate.parents and candidate.is_file():
                try:
                    raw = json.loads(candidate.read_text(encoding="utf-8"))
                    if isinstance(raw, list):
                        cases = raw
                except Exception as exc:
                    raise ValueError(f"读取评测报告文件失败: {exc}") from exc

        return run_info, target_mode, cases

    def _resolve_project_active_dir(self, project_id: str) -> Optional[Path]:
        for tenant in ("__default", "default"):
            active = self.storage_root / tenant / project_id / "active"
            if active.exists():
                return active.resolve() if active.is_symlink() else active
        legacy = self.storage_root / project_id / "rev_1"
        if legacy.exists():
            return legacy
        return None

    def tool_list_diagnosis_skills(self) -> Dict[str, Any]:
        return {"skills": list_diagnosis_skills()}

    def tool_read_diagnosis_skill(self, topic: str) -> Dict[str, Any]:
        return {"topic": topic, "content": read_diagnosis_skill(topic)}

    def tool_read_run_overview(self, task_id: str, mode: str = "") -> Dict[str, Any]:
        run_info, target_mode, cases = self._resolve_run_and_cases(task_id, mode)
        metrics_summary = dict(run_info.get("metrics_summary") or {})
        target_mb = None
        for mb in metrics_summary.get("mode_breakdown", []):
            if mb.get("mode") == target_mode:
                target_mb = mb
                break

        overall_score = target_mb.get("overall_score", run_info.get("overall_score")) if target_mb else run_info.get("overall_score")
        pass_rate = target_mb.get("pass_rate", run_info.get("pass_rate")) if target_mb else run_info.get("pass_rate")

        rag_durs = [float(c.get("rag_duration_seconds") or 0.0) for c in cases]
        judge_durs = [float(c.get("judge_duration_seconds") or 0.0) for c in cases]
        payload = {
            "task_id": run_info["task_id"],
            "project_id": run_info.get("project_id"),
            "dataset_name": run_info.get("dataset_name"),
            "available_modes": run_info.get("modes") or [],
            "current_mode": target_mode,
            "top_k": run_info.get("top_k"),
            "chunk_top_k": run_info.get("chunk_top_k"),
            "enable_rerank": run_info.get("enable_rerank"),
            "user_prompt": run_info.get("user_prompt"),
            "status": run_info.get("status"),
            "overall_score": overall_score,
            "pass_rate": pass_rate,
            "cases_count": len(cases),
            "metrics": (target_mb.get("metrics") if target_mb else None) or {
                k: v for k, v in metrics_summary.items() if k not in ("mode_breakdown", "timing")
            },
            "timing_summary": {
                "avg_rag_seconds": round(sum(rag_durs) / len(rag_durs), 2) if rag_durs else 0.0,
                "avg_judge_seconds": round(sum(judge_durs) / len(judge_durs), 2) if judge_durs else 0.0,
                "max_rag_seconds": round(max(rag_durs), 2) if rag_durs else 0.0,
            },
            "mode_breakdown_summary": [
                {
                    "mode": m.get("mode"),
                    "overall_score": m.get("overall_score"),
                    "pass_rate": m.get("pass_rate"),
                }
                for m in metrics_summary.get("mode_breakdown", [])
            ],
            "created_at": run_info.get("created_at"),
            "completed_at": run_info.get("completed_at"),
        }
        cleaned, _ = TraceLogCleaner.redact_obj(payload)
        return cleaned

    def tool_analyze_run_failures(self, task_id: str, mode: str = "") -> Dict[str, Any]:
        run_info, target_mode, cases = self._resolve_run_and_cases(task_id, mode)
        if not cases:
            return {
                "task_id": task_id,
                "mode": target_mode,
                "message": "当前运行暂无用例明细数据（可能尚未完成或报告文件缺失）。",
            }

        failed_cases = [c for c in cases if not c.get("all_passed")]
        metric_stats: Dict[str, Dict[str, Any]] = {}
        error_cases_count = 0

        for c in cases:
            if c.get("error"):
                error_cases_count += 1
            scores = c.get("scores") or {}
            passed = c.get("passed") or {}
            for m_name, val in scores.items():
                st = metric_stats.setdefault(m_name, {"sum": 0.0, "count": 0, "fail_count": 0})
                if isinstance(val, (int, float)):
                    st["sum"] += float(val)
                    st["count"] += 1
                if passed.get(m_name) is False:
                    st["fail_count"] += 1

        metric_summary = {
            m: {
                "avg_score": round(st["sum"] / st["count"], 4) if st["count"] else None,
                "fail_count": st["fail_count"],
            }
            for m, st in metric_stats.items()
        }

        worst_cases = []
        for c in sorted(failed_cases, key=lambda x: float(x.get("overall_score") or 0.0))[:8]:
            failed_metrics = [k for k, v in (c.get("passed") or {}).items() if v is False]
            reasons = c.get("reasons") or {}
            first_reason = ""
            for fm in failed_metrics:
                if reasons.get(fm):
                    first_reason = str(reasons[fm])
                    break
            if not first_reason and reasons:
                first_reason = str(next(iter(reasons.values())))
            clipped_reason, _, _ = TraceLogCleaner.truncate_head_tail(first_reason, 220)
            worst_cases.append({
                "test_number": c.get("test_number"),
                "overall_score": c.get("overall_score"),
                "failed_metrics": failed_metrics,
                "contexts_count": c.get("contexts_count", len(c.get("contexts") or [])),
                "rag_seconds": c.get("rag_duration_seconds", 0.0),
                "has_trace": bool(c.get("trace_id")),
                "question_preview": str(c.get("question") or "")[:100],
                "reason_preview": clipped_reason,
            })

        slowest = sorted(
            [
                {
                    "test_number": c.get("test_number"),
                    "rag_seconds": c.get("rag_duration_seconds", 0.0),
                    "contexts_count": c.get("contexts_count", len(c.get("contexts") or [])),
                }
                for c in cases
            ],
            key=lambda x: float(x["rag_seconds"] or 0.0),
            reverse=True,
        )[:5]

        result = {
            "task_id": run_info["task_id"],
            "project_id": run_info.get("project_id"),
            "dataset_name": run_info.get("dataset_name"),
            "mode": target_mode,
            "total_cases": len(cases),
            "passed_cases": len(cases) - len(failed_cases),
            "failed_cases": len(failed_cases),
            "execution_errors": error_cases_count,
            "metric_failure_cluster": metric_summary,
            "worst_failed_cases": worst_cases,
            "slowest_rag_cases": slowest,
        }
        cleaned, _ = TraceLogCleaner.redact_obj(result)
        return cleaned

    def tool_inspect_case_evidence(
        self, task_id: str, test_number: int, mode: str = "", chunk_index: int = 0
    ) -> Dict[str, Any]:
        _, target_mode, cases = self._resolve_run_and_cases(task_id, mode)
        target_case = next((c for c in cases if int(c.get("test_number") or 0) == int(test_number)), None)
        if not target_case:
            available = [c.get("test_number") for c in cases[:20]]
            raise ValueError(f"在 mode={target_mode!r} 报告中未找到 test_number={test_number}，可用题号: {available}")

        raw_contexts = target_case.get("contexts") or target_case.get("sources") or []
        if chunk_index and int(chunk_index) > 0:
            idx = int(chunk_index)
            if idx > len(raw_contexts):
                raise ValueError(f"chunk_index={idx} 超出范围（共有 {len(raw_contexts)} 个切片）")
            item = raw_contexts[idx - 1]
            raw_text = item.get("content") or str(item) if isinstance(item, dict) else str(item)
            redacted, n_red = TraceLogCleaner.redact_text(raw_text)
            clipped, is_trunc, raw_len = TraceLogCleaner.truncate_head_tail(redacted, max_chars=4000)
            return {
                "task_id": task_id,
                "mode": target_mode,
                "test_number": test_number,
                "chunk_index": idx,
                "raw_length": raw_len,
                "truncated": is_trunc,
                "redacted_count": n_red,
                "content": clipped,
            }

        cleaned_contexts = TraceLogCleaner.clean_contexts(raw_contexts, max_chars_per_chunk=900, max_chunks=15)
        payload = {
            "task_id": task_id,
            "mode": target_mode,
            "test_number": target_case.get("test_number"),
            "question": target_case.get("question"),
            "ground_truth": target_case.get("ground_truth"),
            "answer": target_case.get("answer") or target_case.get("actual_output") or "",
            "scores": target_case.get("scores") or {},
            "passed": target_case.get("passed") or {},
            "reasons": target_case.get("reasons") or {},
            "overall_score": target_case.get("overall_score"),
            "all_passed": target_case.get("all_passed"),
            "rag_duration_seconds": target_case.get("rag_duration_seconds", 0.0),
            "judge_duration_seconds": target_case.get("judge_duration_seconds", 0.0),
            "trace_id": target_case.get("trace_id"),
            "error": target_case.get("error"),
            "cleaned_contexts": cleaned_contexts,
        }
        cleaned, _ = TraceLogCleaner.redact_obj(payload)
        return cleaned

    def _default_fetch_mlflow_trace(self, trace_id: str) -> Dict[str, Any]:
        import mlflow
        from evaluation.mlflow_adapter import MLflowEvaluationTracker

        tracking_uri = os.getenv("MLFLOW_TRACKING_URI") or MLflowEvaluationTracker.DEFAULT_TRACKING_URI
        if not os.getenv("MLFLOW_TRACKING_USERNAME"):
            os.environ["MLFLOW_TRACKING_USERNAME"] = MLflowEvaluationTracker.DEFAULT_TRACKING_USERNAME
        if not os.getenv("MLFLOW_TRACKING_PASSWORD"):
            os.environ["MLFLOW_TRACKING_PASSWORD"] = MLflowEvaluationTracker.DEFAULT_TRACKING_PASSWORD

        client = mlflow.MlflowClient(tracking_uri=tracking_uri)
        trace_obj = client.get_trace(trace_id)
        spans_out: List[Dict[str, Any]] = []
        raw_spans = getattr(getattr(trace_obj, "data", None), "spans", None) or []
        for sp in raw_spans:
            spans_out.append({
                "span_id": getattr(sp, "span_id", None),
                "parent_id": getattr(sp, "parent_id", None),
                "name": getattr(sp, "name", None),
                "span_type": getattr(sp, "span_type", None),
                "status": str(getattr(getattr(sp, "status", None), "status_code", None) or getattr(sp, "status", "OK")),
                "start_time_ns": getattr(sp, "start_time_ns", None),
                "end_time_ns": getattr(sp, "end_time_ns", None),
                "inputs": getattr(sp, "inputs", None),
                "outputs": getattr(sp, "outputs", None),
            })
        info = getattr(trace_obj, "info", None)
        return {
            "trace_id": trace_id,
            "status": str(getattr(info, "status", "OK")),
            "execution_time_ms": getattr(info, "execution_time_ms", 0),
            "spans": spans_out,
        }

    async def tool_fetch_cleaned_mlflow_trace(
        self, task_id: str, test_number: int, mode: str = ""
    ) -> Dict[str, Any]:
        _, target_mode, cases = self._resolve_run_and_cases(task_id, mode)
        target_case = next((c for c in cases if int(c.get("test_number") or 0) == int(test_number)), None)
        if not target_case:
            raise ValueError(f"未找到 test_number={test_number}")

        trace_id = target_case.get("trace_id")
        if not trace_id:
            return {
                "available": False,
                "task_id": task_id,
                "mode": target_mode,
                "test_number": test_number,
                "message": "该用例未记录 MLflow trace_id（可能打擂时未开启 MLflow 或旧版报告）。请直接基于 inspect_case_evidence 返回的本地切片与裁判评语继续诊断。",
            }

        fetcher = self._mlflow_fetcher or self._default_fetch_mlflow_trace
        try:
            raw_trace = await asyncio.wait_for(asyncio.to_thread(fetcher, str(trace_id)), timeout=8.0)
            cleaned = TraceLogCleaner.clean_mlflow_trace(raw_trace)
            cleaned["available"] = True
            return cleaned
        except asyncio.TimeoutError:
            return {
                "available": False,
                "trace_id": trace_id,
                "message": "读取远端 EvalFlow (MLflow) Trace 超时（>8s），已自动降级。请使用本地报告中的耗时与切片证据继续诊断。",
            }
        except Exception as exc:
            msg, _ = TraceLogCleaner.redact_text(str(exc))
            return {
                "available": False,
                "trace_id": trace_id,
                "message": f"EvalFlow (MLflow) Trace 读取失败并已降级 ({msg[:180]})。请使用本地报告中的耗时与切片证据继续诊断。",
            }

    def tool_compare_eval_runs(
        self,
        baseline_task_id: str,
        comparison_task_id: str,
        baseline_mode: str = "",
        comparison_mode: str = "",
    ) -> Dict[str, Any]:
        b_run, b_mode, b_cases = self._resolve_run_and_cases(baseline_task_id, baseline_mode)
        c_run, c_mode, c_cases = self._resolve_run_and_cases(comparison_task_id, comparison_mode)

        c_map = {str(c.get("question") or "").strip(): c for c in c_cases if c.get("question")}
        regressed, improved = [], []
        jaccards = []
        win = loss = tie = 0

        for idx, bc in enumerate(b_cases):
            q = str(bc.get("question") or "").strip()
            cc = c_map.get(q) or (c_cases[idx] if idx < len(c_cases) else None)
            if not cc:
                continue

            b_sc = float(bc.get("overall_score") or 0.0)
            c_sc = float(cc.get("overall_score") or 0.0)
            delta = round(c_sc - b_sc, 4)
            b_pass = bool(bc.get("all_passed"))
            c_pass = bool(cc.get("all_passed"))

            b_keys = {str(x)[:40] for x in (bc.get("contexts") or [])}
            c_keys = {str(x)[:40] for x in (cc.get("contexts") or [])}
            union = b_keys | c_keys
            jac = round(len(b_keys & c_keys) / len(union), 3) if union else 1.0
            jaccards.append(jac)

            item_summary = {
                "test_number": bc.get("test_number"),
                "question_preview": q[:90],
                "baseline_score": b_sc,
                "comparison_score": c_sc,
                "score_delta": delta,
                "jaccard_similarity": jac,
            }
            if b_pass and not c_pass:
                regressed.append(item_summary)
                loss += 1
            elif not b_pass and c_pass:
                improved.append(item_summary)
                win += 1
            elif delta > 0.01:
                win += 1
            elif delta < -0.01:
                loss += 1
            else:
                tie += 1

        def _avg_metric(cases_list: List[Dict[str, Any]], key: str) -> float:
            vals = [float((c.get("scores") or {}).get(key)) for c in cases_list if isinstance((c.get("scores") or {}).get(key), (int, float))]
            return round(sum(vals) / len(vals), 4) if vals else 0.0

        metric_keys = [
            "faithfulness",
            "answer_relevancy",
            "contextual_recall",
            "contextual_precision",
            "refusal_assertion",
            "counterfactual_assertion",
        ]
        metrics_diff = {}
        for mk in metric_keys:
            has_b = any((c.get("scores") or {}).get(mk) is not None for c in b_cases)
            has_c = any((c.get("scores") or {}).get(mk) is not None for c in c_cases)
            if mk in ("refusal_assertion", "counterfactual_assertion") and not has_b and not has_c:
                continue
            bv = _avg_metric(b_cases, mk)
            cv = _avg_metric(c_cases, mk)
            metrics_diff[mk] = {"baseline": bv, "comparison": cv, "delta": round(cv - bv, 4)}

        def _mode_overall(run_dict: Dict[str, Any], target_m: str, case_list: List[Dict[str, Any]]) -> Any:
            for mb in (run_dict.get("metrics_summary") or {}).get("mode_breakdown", []):
                if mb.get("mode") == target_m and mb.get("overall_score") is not None:
                    return mb.get("overall_score")
            vals = [float(x.get("overall_score")) for x in case_list if isinstance(x.get("overall_score"), (int, float))]
            if vals:
                return round(sum(vals) / len(vals), 4)
            return run_dict.get("overall_score")

        payload = {
            "baseline": {"task_id": b_run["task_id"], "mode": b_mode, "overall_score": _mode_overall(b_run, b_mode, b_cases), "cases": len(b_cases)},
            "comparison": {"task_id": c_run["task_id"], "mode": c_mode, "overall_score": _mode_overall(c_run, c_mode, c_cases), "cases": len(c_cases)},
            "win_tie_loss": {"comparison_won": win, "baseline_won": loss, "tie": tie, "regressed_count": len(regressed), "improved_count": len(improved)},
            "avg_context_jaccard": round(sum(jaccards) / len(jaccards), 3) if jaccards else None,
            "metrics_diff": metrics_diff,
            "regressed_cases": regressed[:8],
            "improved_cases": improved[:5],
        }
        cleaned, _ = TraceLogCleaner.redact_obj(payload)
        return cleaned

    def tool_list_dataset_run_history(
        self, dataset_name: str = "", project_id: str = "", limit: int = 10
    ) -> Dict[str, Any]:
        safe_limit = max(1, min(int(limit or 10), 30))
        runs = self.catalog_mgr.list_eval_runs(project_id=project_id or None, limit=50)
        if dataset_name:
            runs = [r for r in runs if r.get("dataset_name") == dataset_name]
        history = [
            {
                "task_id": r["task_id"],
                "project_id": r.get("project_id"),
                "dataset_name": r.get("dataset_name"),
                "modes": r.get("modes"),
                "top_k": r.get("top_k"),
                "chunk_top_k": r.get("chunk_top_k"),
                "enable_rerank": r.get("enable_rerank"),
                "status": r.get("status"),
                "overall_score": r.get("overall_score"),
                "pass_rate": r.get("pass_rate"),
                "created_at": r.get("created_at"),
            }
            for r in runs[:safe_limit]
        ]
        cleaned, _ = TraceLogCleaner.redact_obj({"count": len(history), "runs": history})
        return cleaned

    def tool_inspect_workspace_corpus_and_graph(
        self,
        task_id: str,
        entity_query: str = "",
        max_docs: int = 20,
        project_id: str = "",
    ) -> Dict[str, Any]:
        run_info = self.catalog_mgr.get_eval_run(task_id)
        if not run_info:
            raise ValueError(f"未找到评测运行记录 task_id={task_id!r}")
        bound_project = str(run_info.get("project_id") or "")
        if not bound_project:
            raise ValueError("该评测运行未绑定有效的 project_id")
        if project_id and project_id != bound_project:
            raise PermissionError(
                f"拒绝跨项目越权访问: task_id={task_id} 仅绑定 project_id={bound_project}，无权访问 {project_id}"
            )

        active_dir = self._resolve_project_active_dir(bound_project)
        docs_summary: Dict[str, Any] = {"found": False, "total_docs": 0, "unknown_source_count": 0, "docs_preview": []}
        if active_dir and (active_dir / "kv_store_full_docs.json").is_file():
            try:
                raw_docs = json.loads((active_dir / "kv_store_full_docs.json").read_text(encoding="utf-8"))
                doc_items = []
                unknown_cnt = 0
                safe_max = max(1, min(int(max_docs or 20), 50))
                for did, dval in (raw_docs or {}).items():
                    fp = dval.get("file_path") if isinstance(dval, dict) else "unknown"
                    if not fp or fp == "unknown_source":
                        unknown_cnt += 1
                    if len(doc_items) < safe_max:
                        doc_items.append({"doc_id": did[:18], "file_path": str(fp or "unknown_source")})
                docs_summary = {
                    "found": True,
                    "total_docs": len(raw_docs or {}),
                    "unknown_source_count": unknown_cnt,
                    "docs_preview": doc_items,
                }
            except Exception as exc:
                docs_summary = {"found": False, "error": str(exc)}

        graph_probe: Dict[str, Any] = {"queried": False}
        if entity_query and active_dir:
            try:
                from graph_explorer import GraphExplorer

                explorer = GraphExplorer(self.storage_root)
                tenant_id = "__default"
                for t in ("__default", "default"):
                    if (self.storage_root / t / bound_project / "active").exists():
                        tenant_id = t
                        break
                sub = explorer.query_subgraph(tenant_id, bound_project, entity_query.strip(), depth=1, max_nodes=20)
                graph_probe = {
                    "queried": True,
                    "entity": entity_query,
                    "status": sub.get("status"),
                    "nodes_count": len(sub.get("nodes") or []),
                    "edges_count": len(sub.get("edges") or []),
                    "sample_nodes": (sub.get("nodes") or [])[:12],
                    "message": sub.get("message"),
                }
            except Exception as exc:
                graph_probe = {"queried": True, "entity": entity_query, "status": "error", "message": str(exc)}

        cleaned, _ = TraceLogCleaner.redact_obj({
            "task_id": task_id,
            "project_id": bound_project,
            "corpus_docs": docs_summary,
            "graph_probe": graph_probe,
        })
        return cleaned

    def tool_calculate(self, expression: str) -> Dict[str, Any]:
        return safe_calculate(expression)

    def tool_emit_optimization_plan(self, **kwargs: Any) -> Dict[str, Any]:
        plan = OptimizationPlanPayload.model_validate(kwargs)
        cleaned, _ = TraceLogCleaner.redact_obj(plan.model_dump())
        return {"emitted": True, "plan": cleaned}

    async def execute(self, name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Executes a diagnostic tool by name, returning structured JSON or error dict without crashing."""
        try:
            if name == "list_diagnosis_skills":
                return self.tool_list_diagnosis_skills()
            if name == "read_diagnosis_skill":
                return self.tool_read_diagnosis_skill(**arguments)
            if name == "read_run_overview":
                return self.tool_read_run_overview(**arguments)
            if name == "analyze_run_failures":
                return self.tool_analyze_run_failures(**arguments)
            if name == "inspect_case_evidence":
                return self.tool_inspect_case_evidence(**arguments)
            if name == "fetch_cleaned_mlflow_trace":
                return await self.tool_fetch_cleaned_mlflow_trace(**arguments)
            if name == "compare_eval_runs":
                return self.tool_compare_eval_runs(**arguments)
            if name == "list_dataset_run_history":
                return self.tool_list_dataset_run_history(**arguments)
            if name == "inspect_workspace_corpus_and_graph":
                return self.tool_inspect_workspace_corpus_and_graph(**arguments)
            if name == "calculate":
                return self.tool_calculate(**arguments)
            if name == "emit_optimization_plan":
                return self.tool_emit_optimization_plan(**arguments)
            return {"error": f"未知诊断工具: {name}"}
        except Exception as exc:
            safe_msg, _ = TraceLogCleaner.redact_text(str(exc))
            return {"error": f"工具 {name} 执行受阻: {safe_msg}"}


DIAGNOSIS_TOOL_SCHEMAS: List[Dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "list_diagnosis_skills",
            "description": "列举所有可用的 RAG 诊断与调优专题技能指南（渐进披露知识库）。",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_diagnosis_skill",
            "description": "按 topic 读取指定 RAG 诊断或调优指南正文。",
            "parameters": {
                "type": "object",
                "properties": {"topic": {"type": "string", "description": "技能 topic 标识，如 rerank-and-precision-hardening"}},
                "required": ["topic"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_run_overview",
            "description": "读取指定评测运行 task_id 的宏观指标汇总、mode_breakdown 与平均耗时。",
            "parameters": {
                "type": "object",
                "properties": {
                    "task_id": {"type": "string"},
                    "mode": {"type": "string", "description": "可选检索模式，如 mix/hybrid/naive"},
                },
                "required": ["task_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "analyze_run_failures",
            "description": "一键扫描整场 Run 的所有用例，按失败指标分布、最差用例与耗时分布做全局聚类。",
            "parameters": {
                "type": "object",
                "properties": {
                    "task_id": {"type": "string"},
                    "mode": {"type": "string"},
                },
                "required": ["task_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "inspect_case_evidence",
            "description": "查看单道考题的问答详情、裁判得分与扣分理由，以及经过脱敏去重与锚点化的检索切片；指定 chunk_index>0 可精读单个切片原文。",
            "parameters": {
                "type": "object",
                "properties": {
                    "task_id": {"type": "string"},
                    "test_number": {"type": "integer", "description": "题号（test_number）"},
                    "mode": {"type": "string"},
                    "chunk_index": {"type": "integer", "description": "可选，1 起算，用于精读某单个切片原文"},
                },
                "required": ["task_id", "test_number"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "fetch_cleaned_mlflow_trace",
            "description": "根据 task_id 与 test_number 读取并清洗该题在 EvalFlow (MLflow) 的 Span 耗时瀑布流与异常详情。",
            "parameters": {
                "type": "object",
                "properties": {
                    "task_id": {"type": "string"},
                    "test_number": {"type": "integer"},
                    "mode": {"type": "string"},
                },
                "required": ["task_id", "test_number"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "compare_eval_runs",
            "description": "横向对比两组评测（可为同场不同模式或不同 task_id），输出 5 维指标 Delta、regressed 退化题与切片 Jaccard 重合度。",
            "parameters": {
                "type": "object",
                "properties": {
                    "baseline_task_id": {"type": "string"},
                    "comparison_task_id": {"type": "string"},
                    "baseline_mode": {"type": "string"},
                    "comparison_mode": {"type": "string"},
                },
                "required": ["baseline_task_id", "comparison_task_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_dataset_run_history",
            "description": "查看指定评测集或项目的历史打擂记录与分数演进。",
            "parameters": {
                "type": "object",
                "properties": {
                    "dataset_name": {"type": "string"},
                    "project_id": {"type": "string"},
                    "limit": {"type": "integer"},
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "inspect_workspace_corpus_and_graph",
            "description": "只读核查当前 task_id 绑定项目下的已入库文档清单（含 unknown_source 检查）及局部 1 度图谱实体连通性。",
            "parameters": {
                "type": "object",
                "properties": {
                    "task_id": {"type": "string"},
                    "entity_query": {"type": "string", "description": "可选，待探查的关键实体名称"},
                    "max_docs": {"type": "integer"},
                },
                "required": ["task_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "calculate",
            "description": "AST 安全数学计算器，用于精确计算分数差值、百分比变化与耗时占比，严禁大模型心算。",
            "parameters": {
                "type": "object",
                "properties": {"expression": {"type": "string", "description": "如 '(0.85 - 0.62) / 0.62 * 100'"}},
                "required": ["expression"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "emit_optimization_plan",
            "description": "在讨论收敛或用户请求给出最终调优方案时，生成结构化 LightRAG 调优处方卡供前端渲染与一键重跑。",
            "parameters": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "root_cause_layer": {
                        "type": "string",
                        "description": "infra_or_judge_issue / eval_artifact_issue / ingestion_data_gap / retrieval_or_generation_gap",
                    },
                    "summary": {"type": "string"},
                    "recommended_params": {
                        "type": "object",
                        "properties": {
                            "mode": {"type": "string"},
                            "top_k": {"type": "integer"},
                            "chunk_top_k": {"type": "integer"},
                            "enable_rerank": {"type": "boolean"},
                            "max_total_tokens": {"type": "integer"},
                            "user_prompt": {"type": "string"},
                        },
                    },
                    "action_items": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "title": {"type": "string"},
                                "target": {"type": "string"},
                                "before": {"type": "string"},
                                "after": {"type": "string"},
                                "rationale": {"type": "string"},
                            },
                            "required": ["title", "target"],
                        },
                    },
                    "tradeoffs": {"type": "array", "items": {"type": "string"}},
                    "verification_steps": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["title", "root_cause_layer", "summary", "action_items"],
            },
        },
    },
]
