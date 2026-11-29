"""Lightweight AsyncOpenAI Tool-Calling Diagnosis Agent with industrial compaction & resilience."""

from __future__ import annotations

import asyncio
import json
import os
import re
from typing import Any, AsyncGenerator, Dict, List, Optional, Tuple

from openai import AsyncOpenAI

from evaluation.diagnosis.cleaner import TraceLogCleaner
from evaluation.diagnosis.compactor import (
    ContextCompactor,
    EvidenceLedger,
    is_context_overflow_error,
)
from evaluation.diagnosis.schemas import DiagnosisChatRequest
from evaluation.diagnosis.tools import DIAGNOSIS_TOOL_SCHEMAS, DiagnosisToolbox


SYSTEM_PROMPT = """你是 LightRAG 企业级外挂 RAG 系统的「AI 评测诊断与调优专家」。
你的核心职责是基于真实评测报告、清洗后的检索切片、MLflow Span 瀑布流与知识库只读探针，协助研发人员定位掉分/慢查询根因并探讨可落地的调优方案。

## 必须严守的五条铁律
1. **严格只读与反洗白红线**：你绝不修改题库或系统配置，也**严禁建议通过降低评测阈值（threshold）或删除难题来刷高通过率**！如实区分考题本身瑕疵 vs RAG 系统缺陷。
2. **证据锚点原则**：所有事实结论必须引用工具返回过的精确编号（如 `task_id`、题号 `#N`、`[Chunk #i]`、`span_id`），严禁臆测或编造数字。
3. **四步漏斗工作流**：
   - **PK 对比模式**（上下文含 `baseline_task_id`）：先调 `compare_eval_runs` 找指标 Delta 与 `regressed` 退化题，再针对关键题调 `inspect_case_evidence`。
   - **单题深挖模式**（上下文含 `test_number`）：先调 `inspect_case_evidence`（必要时调 `fetch_cleaned_mlflow_trace`），再按失分指标加载对应调优 Skill。
   - **全局诊断模式**（仅有 `task_id`）：先调 `analyze_run_failures` 与 `read_run_overview` 识别共性短板，再抽查代表性失败用例。
   - 怀疑未入库或图谱孤岛时，调 `inspect_workspace_corpus_and_graph`；计算差值/占比一律调用 `calculate`；讨论需要出方案或用户要求给处方时调用 `emit_optimization_plan`。
4. **按需加载调优知识**：在给出具体调优处方前，先调用 `list_diagnosis_skills` / `read_diagnosis_skill` 读取与当前短板匹配的 RAG 指南（例如 `contextual_precision` 低读 `rerank-and-precision-hardening`，`contextual_recall` 低读 `retrieval-mode-and-topk-tuning`）。
5. **全中文输出规范**：思考与回答必须严格使用**简体中文**，禁止输出英文过程独白（如 "Let me..."、"Now I have..."、"Interesting:"）！调用工具前不要写过程废话；请高效地一次性并行调用所需工具，不要重复调用相同参数的工具，取证完毕后再一次性给出完整中文诊断结论。

## 五段式工程顾问回答结构
1. **① 定性与证据锚点**：明确归属四层根因之一（`infra_or_judge_issue` / `eval_artifact_issue` / `ingestion_data_gap` / `retrieval_or_generation_gap`），列出真实证据引用。
2. **② 真实链路与检索剖析**：讲清哪几条切片干扰了前排、哪些关键事实缺失或哪阶段耗时异常。
3. **③ 具体调优处方（Concrete Diff）**：给出可执行的参数组合（`mode`、`top_k`、`chunk_top_k`、`enable_rerank`、`max_total_tokens`）或 Before/After `user_prompt` 改法。
4. **④ 权衡与回归风险分析（Tradeoff）**：说明改法对耗时、Token 成本及正常题的潜在副作用，并邀请用户探讨取舍。
5. **⑤ 下一步验证建议**：建议需要重点复测的用例或对比基线；方案明确时调用 `emit_optimization_plan` 生成结构化调优处方卡。
"""

_EN_THOUGHT_RE = re.compile(
    r"\b(?:Let me|Now I have|Now the data|Let's check|Interesting:|Wait,|Actually,|So of \d+ failures)\b",
    re.IGNORECASE,
)


def _looks_like_english_cot_or_incomplete(text: str, finish_reason: str) -> bool:
    """Detects truncated output or leaked English chain-of-thought drafts."""
    if finish_reason == "length":
        return True
    cleaned = (text or "").strip()
    if not cleaned:
        return True
    if _EN_THOUGHT_RE.search(cleaned):
        cjk_count = len(re.findall(r"[\u4e00-\u9fff]", cleaned))
        ascii_words = len(re.findall(r"[A-Za-z]{2,}", cleaned))
        if ascii_words > 25 and ascii_words > cjk_count * 0.6:
            return True
        if cjk_count < 60 and ascii_words >= 10:
            return True
    return False


def _is_retryable_transient_error(exc: Exception) -> bool:
    msg = str(exc).lower()
    return any(k in msg for k in ("429", "rate limit", "too many requests", "timeout", "timed out", "temporarily unavailable"))


def _build_default_client() -> Tuple[AsyncOpenAI, str]:
    api_key = (
        os.getenv("EVAL_LLM_BINDING_API_KEY")
        or os.getenv("LLM_BINDING_API_KEY")
        or os.getenv("LLM_API_KEY")
        or os.getenv("OPENAI_API_KEY")
        or "sk-placeholder"
    )
    base_url = (
        os.getenv("EVAL_LLM_BINDING_HOST")
        or os.getenv("LLM_BINDING_HOST")
        or os.getenv("LLM_BASE_URL")
        or os.getenv("OPENAI_BASE_URL")
        or None
    )
    model = os.getenv("EVAL_LLM_MODEL") or os.getenv("LLM_MODEL") or "deepseek-v4.1-flash"
    kwargs: Dict[str, Any] = {"api_key": api_key, "timeout": 120.0}
    if base_url:
        kwargs["base_url"] = base_url
    return AsyncOpenAI(**kwargs), model


def _format_context_banner(req: DiagnosisChatRequest) -> str:
    ctx = req.context
    parts = [f"task_id={ctx.task_id}"]
    if ctx.mode:
        parts.append(f"mode={ctx.mode}")
    if ctx.test_number is not None:
        parts.append(f"test_number={ctx.test_number}")
    if ctx.baseline_task_id:
        parts.append(f"baseline_task_id={ctx.baseline_task_id}")
    if ctx.baseline_mode:
        parts.append(f"baseline_mode={ctx.baseline_mode}")
    if ctx.project_id:
        parts.append(f"project_id={ctx.project_id}")
    if ctx.dataset_name:
        parts.append(f"dataset_name={ctx.dataset_name}")
    return "[当前诊断上下文] " + " | ".join(parts)


async def _create_stream_with_resilience(
    llm_client: AsyncOpenAI,
    model: str,
    messages: List[Dict[str, Any]],
    compactor: ContextCompactor,
    ledger: EvidenceLedger,
    max_tokens: int,
    with_tools: bool = True,
) -> Tuple[Any, List[Dict[str, Any]], Optional[str]]:
    """Calls chat.completions.create with transient rate-limit backoff and context overflow auto-compaction."""
    active_messages = messages
    compaction_notice: Optional[str] = None

    active_messages, notice = await compactor.compact_if_needed(
        active_messages, ledger, client=llm_client, model=model, force_emergency=False
    )
    if notice:
        compaction_notice = notice

    for attempt in range(3):
        try:
            kwargs: Dict[str, Any] = {
                "model": model,
                "messages": active_messages,
                "temperature": 0.2,
                "max_tokens": max_tokens,
                "stream": True,
            }
            if with_tools:
                kwargs["tools"] = DIAGNOSIS_TOOL_SCHEMAS
                kwargs["tool_choice"] = "auto"
            stream = await llm_client.chat.completions.create(**kwargs)
            return stream, active_messages, compaction_notice
        except Exception as exc:
            if is_context_overflow_error(exc) and attempt < 2:
                active_messages, em_notice = await compactor.compact_if_needed(
                    active_messages, ledger, client=llm_client, model=model, force_emergency=True
                )
                compaction_notice = em_notice or "触发上下文防爆紧急压缩并自动重试"
                continue
            if _is_retryable_transient_error(exc) and attempt < 2:
                await asyncio.sleep(1.5 * (attempt + 1))
                continue
            raise

    raise RuntimeError("LLM 推理重试耗尽")


async def stream_diagnosis_chat(
    req: DiagnosisChatRequest,
    toolbox: Optional[DiagnosisToolbox] = None,
    client: Optional[AsyncOpenAI] = None,
    model: Optional[str] = None,
    max_tool_calls: int = 20,
    max_rounds: int = 12,
    compactor: Optional[ContextCompactor] = None,
) -> AsyncGenerator[Tuple[str, Dict[str, Any]], None]:
    """Runs multi-turn tool-calling loop with tiered compaction, deduplication, and guaranteed synthesis."""
    tb = toolbox or DiagnosisToolbox()
    if client is None:
        llm_client, default_model = _build_default_client()
    else:
        llm_client = client
        default_model = model or os.getenv("EVAL_LLM_MODEL") or os.getenv("LLM_MODEL") or "deepseek-v4.1-flash"
    active_model = model or default_model
    max_tokens = int(os.getenv("DIAGNOSIS_MAX_TOKENS", "8192"))
    soft_chars = int(os.getenv("DIAGNOSIS_SOFT_CONTEXT_CHARS", "48000"))
    hard_chars = int(os.getenv("DIAGNOSIS_HARD_CONTEXT_CHARS", "88000"))
    active_compactor = compactor or ContextCompactor(soft_chars=soft_chars, hard_chars=hard_chars)

    context_banner = _format_context_banner(req)
    ledger = EvidenceLedger(context_banner=context_banner)

    messages: List[Dict[str, Any]] = [{"role": "system", "content": SYSTEM_PROMPT}]
    for m in req.messages[-12:]:
        content_val = m.content
        if m.role == "assistant" and getattr(m, "tools", None):
            used_names = [t.get("name") for t in m.tools if isinstance(t, dict) and t.get("name")]
            if used_names:
                content_val = f"[该轮已真实执行只读取证工具: {', '.join(used_names)}]\n{content_val}"
        messages.append({"role": m.role, "content": content_val})
    messages.append({"role": "user", "content": f"{context_banner}\n\n用户问题：{req.question}"})

    tool_calls_used = 0
    budget_exhausted = False
    final_answer_emitted = False
    seen_calls: Dict[str, Dict[str, Any]] = {}

    try:
        for _round in range(max_rounds):
            if tool_calls_used >= max_tool_calls:
                budget_exhausted = True
                break

            stream, messages, notice = await _create_stream_with_resilience(
                llm_client=llm_client,
                model=active_model,
                messages=messages,
                compactor=active_compactor,
                ledger=ledger,
                max_tokens=max_tokens,
                with_tools=True,
            )
            if notice:
                yield ("tool_call", {"name": "context_compaction", "arguments": {"strategy": "tiered"}})
                yield ("tool_result", {"name": "context_compaction", "ok": True, "preview": notice})

            assistant_text_parts: List[str] = []
            tool_call_acc: Dict[int, Dict[str, str]] = {}
            finish_reason = ""

            async for chunk in stream:
                choices = getattr(chunk, "choices", None) or []
                if not choices:
                    continue
                c0 = choices[0]
                if getattr(c0, "finish_reason", None):
                    finish_reason = str(c0.finish_reason)
                delta = c0.delta
                content_piece = getattr(delta, "content", None)
                if content_piece:
                    safe_piece, _ = TraceLogCleaner.redact_text(content_piece)
                    assistant_text_parts.append(safe_piece)

                delta_tcs = getattr(delta, "tool_calls", None) or []
                for tc in delta_tcs:
                    raw_idx = getattr(tc, "index", None)
                    if raw_idx is None:
                        tc_id = getattr(tc, "id", None)
                        idx = len(tool_call_acc) if tc_id else (max(tool_call_acc.keys()) if tool_call_acc else 0)
                    else:
                        idx = int(raw_idx)
                    slot = tool_call_acc.setdefault(idx, {"id": "", "name": "", "arguments": ""})
                    if getattr(tc, "id", None):
                        slot["id"] = tc.id
                    fn = getattr(tc, "function", None)
                    if fn:
                        if getattr(fn, "name", None):
                            slot["name"] += fn.name
                        if getattr(fn, "arguments", None):
                            slot["arguments"] += fn.arguments

            full_round_text = "".join(assistant_text_parts)

            if not tool_call_acc:
                if _looks_like_english_cot_or_incomplete(full_round_text, finish_reason):
                    messages.append({
                        "role": "user",
                        "content": (
                            f"{ledger.render_pinned_block()}\n\n"
                            "请直接面向用户输出完整结论，严格使用简体中文并遵循五段式结构。"
                            "不要输出任何英文思考过程或内部草稿。"
                        ),
                    })
                    break

                if full_round_text:
                    yield ("text_delta", {"content": full_round_text})
                final_answer_emitted = True
                yield ("done", {"tool_calls_used": tool_calls_used, "budget_exhausted": False})
                return

            ordered_calls = [tool_call_acc[k] for k in sorted(tool_call_acc.keys())]
            assistant_msg: Dict[str, Any] = {
                "role": "assistant",
                "content": None if _EN_THOUGHT_RE.search(full_round_text) else (full_round_text or None),
                "tool_calls": [
                    {
                        "id": tc["id"] or f"call_{tool_calls_used + i}",
                        "type": "function",
                        "function": {"name": tc["name"], "arguments": tc["arguments"] or "{}"},
                    }
                    for i, tc in enumerate(ordered_calls)
                ],
            }
            messages.append(assistant_msg)

            for i, tc in enumerate(ordered_calls):
                tc_id = assistant_msg["tool_calls"][i]["id"]
                fn_name = tc["name"]
                raw_args = tc["arguments"] or "{}"
                try:
                    parsed_args = json.loads(raw_args) if raw_args.strip() else {}
                    if not isinstance(parsed_args, dict):
                        parsed_args = {}
                except Exception:
                    parsed_args = {}

                if tool_calls_used >= max_tool_calls:
                    budget_exhausted = True
                    messages.append({
                        "role": "tool",
                        "tool_call_id": tc_id,
                        "content": json.dumps({"error": "已达到本轮工具调用预算上限，请立即基于现有证据输出总结。"}, ensure_ascii=False),
                    })
                    continue

                call_sig = f"{fn_name}:{json.dumps(parsed_args, sort_keys=True, ensure_ascii=False)}"
                if call_sig in seen_calls and fn_name != "emit_optimization_plan":
                    dedup_payload = {
                        "deduplicated": True,
                        "message": f"本轮已调用过完全相同的 {fn_name}，请勿重复取证，直接参考取证账本中的既有结果。",
                    }
                    messages.append({
                        "role": "tool",
                        "tool_call_id": tc_id,
                        "content": json.dumps(dedup_payload, ensure_ascii=False),
                    })
                    continue

                tool_calls_used += 1
                yield ("tool_call", {"name": fn_name, "arguments": parsed_args})
                result_obj = await tb.execute(fn_name, parsed_args)
                seen_calls[call_sig] = result_obj
                ledger.record_tool_result(fn_name, parsed_args, result_obj)

                if fn_name == "emit_optimization_plan" and result_obj.get("emitted") and result_obj.get("plan"):
                    yield ("optimization_plan", {"plan": result_obj["plan"]})

                preview_str = json.dumps(result_obj, ensure_ascii=False)
                clipped_preview, _, _ = TraceLogCleaner.truncate_head_tail(preview_str, 260)
                yield (
                    "tool_result",
                    {
                        "name": fn_name,
                        "ok": not bool(result_obj.get("error")),
                        "preview": clipped_preview,
                    },
                )
                messages.append({
                    "role": "tool",
                    "tool_call_id": tc_id,
                    "content": json.dumps(result_obj, ensure_ascii=False),
                })

            if budget_exhausted:
                break

        # If loop ended via max_rounds without hitting tool_calls limit, still mark budget_exhausted if no final answer yet
        if not final_answer_emitted:
            if tool_calls_used >= max_tool_calls or _round >= max_rounds - 1:
                budget_exhausted = True

            messages.append({
                "role": "user",
                "content": (
                    f"{ledger.render_pinned_block()}\n\n"
                    + (
                        "本轮取证步数已达上限，请勿再调用工具。请严格使用简体中文按五段式结构输出当前已掌握的完整诊断结论与调优建议，"
                        "并在末尾简明列出【待续查事项（如有）】，方便用户点击“继续取证”接力分析。"
                        if budget_exhausted
                        else "请立即基于以上所有工具取证结果，严格使用简体中文按五段式结构输出最终完整诊断报告，禁止使用英文过程独白。"
                    )
                ),
            })

            wrap_stream, _, wrap_notice = await _create_stream_with_resilience(
                llm_client=llm_client,
                model=active_model,
                messages=messages,
                compactor=active_compactor,
                ledger=ledger,
                max_tokens=max_tokens,
                with_tools=False,
            )
            if wrap_notice:
                yield ("tool_call", {"name": "context_compaction", "arguments": {"strategy": "tiered"}})
                yield ("tool_result", {"name": "context_compaction", "ok": True, "preview": wrap_notice})

            async for chunk in wrap_stream:
                choices = getattr(chunk, "choices", None) or []
                if not choices:
                    continue
                piece = getattr(choices[0].delta, "content", None)
                if piece:
                    safe_piece, _ = TraceLogCleaner.redact_text(piece)
                    yield ("text_delta", {"content": safe_piece})

        yield ("done", {"tool_calls_used": tool_calls_used, "budget_exhausted": budget_exhausted})
    except Exception as exc:
        safe_err, _ = TraceLogCleaner.redact_text(str(exc))
        yield ("error", {"message": f"诊断推理异常: {safe_err}"})
        yield ("done", {"tool_calls_used": tool_calls_used, "budget_exhausted": budget_exhausted})


def format_sse_event(event_name: str, payload: Dict[str, Any]) -> str:
    """Formats a single SSE frame cleanly."""
    data_json = json.dumps(payload, ensure_ascii=False)
    return f"event: {event_name}\ndata: {data_json}\n\n"
