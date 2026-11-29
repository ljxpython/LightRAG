"""Industrial-grade context compaction and pinned evidence ledger for LightRAG Diagnosis Agent."""

from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional, Tuple

from openai import AsyncOpenAI


_CONTEXT_OVERFLOW_MARKERS = (
    "context_length_exceeded",
    "maximum context length",
    "context length",
    "too many tokens",
    "token limit",
    "prompt is too long",
    "request too large",
)


def is_context_overflow_error(exc: Exception) -> bool:
    """Detects whether an LLM gateway exception is caused by context window overflow."""
    msg = str(exc).lower()
    return any(marker in msg for marker in _CONTEXT_OVERFLOW_MARKERS)


def estimate_messages_chars(messages: List[Dict[str, Any]]) -> int:
    """Fast deterministic proxy for context size across messages and tool calls."""
    total = 0
    for m in messages:
        total += len(str(m.get("content") or ""))
        if m.get("tool_calls"):
            total += len(json.dumps(m["tool_calls"], ensure_ascii=False))
    return total


class EvidenceLedger:
    """Maintains a deterministic, compaction-proof working memory of key facts and executed tools."""

    def __init__(self, context_banner: str):
        self.context_banner = context_banner
        self.executed_tools: List[str] = []
        self.key_facts: List[str] = []
        self.latest_plan_summary: Optional[str] = None
        self._seen_fact_keys: set[str] = set()

    def _add_fact(self, key: str, fact: str) -> None:
        if key in self._seen_fact_keys:
            # Replace older fact with same key so latest values win
            self.key_facts = [f for f in self.key_facts if not f.startswith(f"[{key}] ")]
        self._seen_fact_keys.add(key)
        self.key_facts.append(f"[{key}] {fact}")

    def record_tool_result(self, name: str, args: Dict[str, Any], result: Dict[str, Any]) -> None:
        arg_brief = ", ".join(f"{k}={v}" for k, v in sorted(args.items())) if args else ""
        sig = f"{name}({arg_brief})"
        if sig not in self.executed_tools:
            self.executed_tools.append(sig)

        if result.get("error"):
            self._add_fact(f"err:{sig}", f"{sig} -> ERROR: {str(result['error'])[:120]}")
            return

        if name == "read_run_overview":
            self._add_fact(
                f"overview:{result.get('task_id')}:{result.get('current_mode')}",
                (
                    f"task={result.get('task_id')} mode={result.get('current_mode')} "
                    f"overall={result.get('overall_score')} pass_rate={result.get('pass_rate')} "
                    f"cases={result.get('cases_count')} metrics={json.dumps(result.get('metrics', {}), ensure_ascii=False)}"
                ),
            )
        elif name == "analyze_run_failures":
            worst = [
                f"#{c.get('test_number')}(score={c.get('overall_score')}, fail={c.get('failed_metrics')})"
                for c in (result.get("worst_failed_cases") or [])[:5]
            ]
            self._add_fact(
                f"cluster:{result.get('task_id')}:{result.get('mode')}",
                (
                    f"failed={result.get('failed_cases')}/{result.get('total_cases')} "
                    f"worst=[{'; '.join(worst)}]"
                ),
            )
        elif name == "inspect_case_evidence" and not args.get("chunk_index"):
            tn = result.get("test_number")
            self._add_fact(
                f"case:{result.get('mode')}:#{tn}",
                (
                    f"用例#{tn} overall={result.get('overall_score')} passed={result.get('all_passed')} "
                    f"scores={json.dumps(result.get('scores', {}), ensure_ascii=False)} "
                    f"chunks={((result.get('cleaned_contexts') or {}).get('total_raw_chunks'))}"
                ),
            )
        elif name == "compare_eval_runs":
            b = result.get("baseline") or {}
            c = result.get("comparison") or {}
            wtl = result.get("win_tie_loss") or {}
            self._add_fact(
                f"pk:{b.get('task_id')}:{b.get('mode')}_vs_{c.get('task_id')}:{c.get('mode')}",
                (
                    f"base={b.get('mode')}({b.get('overall_score')}) vs comp={c.get('mode')}({c.get('overall_score')}) "
                    f"regressed={wtl.get('regressed_count')} improved={wtl.get('improved_count')} "
                    f"jaccard={result.get('avg_context_jaccard')}"
                ),
            )
        elif name == "inspect_workspace_corpus_and_graph":
            docs = result.get("corpus_docs") or {}
            gp = result.get("graph_probe") or {}
            self._add_fact(
                f"corpus:{result.get('project_id')}",
                f"docs={docs.get('total_docs')} unknown_source={docs.get('unknown_source_count')} graph={gp.get('status')}",
            )
        elif name == "calculate":
            self._add_fact(
                f"calc:{result.get('expression')}",
                f"{result.get('expression')} = {result.get('result')}",
            )
        elif name == "emit_optimization_plan" and result.get("emitted"):
            plan = result.get("plan") or {}
            self.latest_plan_summary = (
                f"{plan.get('title')} (layer={plan.get('root_cause_layer')}, "
                f"params={json.dumps(plan.get('recommended_params', {}), ensure_ascii=False)})"
            )

    def render_pinned_block(self) -> str:
        lines = [
            "[不可丢失的取证工作账本 - Pinned Evidence Ledger]",
            f"- 诊断锚点: {self.context_banner}",
        ]
        if self.executed_tools:
            lines.append(f"- 本轮已执行工具（禁止无故重复同参调用）: {', '.join(self.executed_tools[-20:])}")
        if self.key_facts:
            lines.append("- 已核实硬事实与数值:")
            for fact in self.key_facts[-18:]:
                lines.append(f"  * {fact}")
        if self.latest_plan_summary:
            lines.append(f"- 已生成处方卡: {self.latest_plan_summary}")
        return "\n".join(lines)


def _fold_tool_payload_semantically(tool_name: str, raw_content: str) -> str:
    """Tier-1 semantic folding: preserves anchors, scores, and reasons while shedding bulky raw chunks/skill prose."""
    if len(raw_content) <= 450:
        return raw_content
    try:
        data = json.loads(raw_content)
    except Exception:
        return raw_content[:360] + f"\n... [旧工具输出已折叠，原始长度 {len(raw_content)} 字符]"

    if not isinstance(data, dict):
        return raw_content[:360] + f"\n... [已折叠]"

    if tool_name == "read_diagnosis_skill":
        return json.dumps({
            "topic": data.get("topic"),
            "folded": True,
            "note": "该调优指南正文已读入并掌握核心规则，为节省上下文窗口已折叠正文。",
        }, ensure_ascii=False)

    if tool_name == "inspect_case_evidence" and "cleaned_contexts" in data:
        cc = data.get("cleaned_contexts") or {}
        anchors = [it.get("anchor") for it in (cc.get("items") or []) if isinstance(it, dict)]
        compact = {
            "test_number": data.get("test_number"),
            "mode": data.get("mode"),
            "overall_score": data.get("overall_score"),
            "all_passed": data.get("all_passed"),
            "scores": data.get("scores"),
            "passed": data.get("passed"),
            "reasons": data.get("reasons"),
            "cleaned_contexts_summary": {
                "total_raw_chunks": cc.get("total_raw_chunks"),
                "unique_chunks": cc.get("unique_chunks"),
                "anchors": anchors[:15],
                "folded_note": "切片正文已折叠以节省上下文；如需复核某一切片请传 chunk_index 精读。",
            },
        }
        return json.dumps(compact, ensure_ascii=False)

    if tool_name == "fetch_cleaned_mlflow_trace":
        compact = {
            "available": data.get("available"),
            "trace_id": data.get("trace_id"),
            "total_duration_ms": data.get("total_duration_ms"),
            "top_slowest_spans": data.get("top_slowest_spans"),
            "error_spans_count": len(data.get("error_spans") or []),
            "message": data.get("message", "Trace 瀑布明细已折叠，保留最慢 Span 与错误统计"),
        }
        return json.dumps(compact, ensure_ascii=False)

    # Generic dict compaction: keep short scalar/dict fields, truncate long strings/lists
    compact_generic: Dict[str, Any] = {}
    for k, v in data.items():
        if isinstance(v, str) and len(v) > 200:
            compact_generic[k] = v[:180] + "...[folded]"
        elif isinstance(v, list) and len(v) > 5:
            compact_generic[k] = v[:4] + [f"...({len(v)-4} more folded)"]
        else:
            compact_generic[k] = v
    return json.dumps(compact_generic, ensure_ascii=False)


class ContextCompactor:
    """Three-tier context compactor (semantic folding + structured LLM summary + emergency shrink)."""

    def __init__(self, soft_chars: int = 48000, hard_chars: int = 88000):
        self.soft_chars = soft_chars
        self.hard_chars = hard_chars

    @staticmethod
    def _build_tool_id_name_map(messages: List[Dict[str, Any]]) -> Dict[str, str]:
        mapping: Dict[str, str] = {}
        for m in messages:
            for tc in (m.get("tool_calls") or []):
                tc_id = tc.get("id")
                fn = (tc.get("function") or {}).get("name")
                if tc_id and fn:
                    mapping[tc_id] = fn
        return mapping

    def fold_older_tool_messages(
        self, messages: List[Dict[str, Any]], keep_recent_msgs: int = 8
    ) -> Tuple[List[Dict[str, Any]], int]:
        """Tier 1: Semantically folds older tool outputs while preserving recent turns untouched."""
        if len(messages) <= keep_recent_msgs + 2:
            return messages, 0

        id_to_name = self._build_tool_id_name_map(messages)
        cutoff = max(1, len(messages) - keep_recent_msgs)
        folded_count = 0
        out: List[Dict[str, Any]] = []

        for idx, m in enumerate(messages):
            if idx < cutoff and m.get("role") == "tool":
                raw = str(m.get("content") or "")
                t_name = id_to_name.get(str(m.get("tool_call_id") or ""), "")
                folded = _fold_tool_payload_semantically(t_name, raw)
                if len(folded) < len(raw):
                    folded_count += 1
                    m = {**m, "content": folded}
            out.append(m)
        return out, folded_count

    async def compact_if_needed(
        self,
        messages: List[Dict[str, Any]],
        ledger: EvidenceLedger,
        client: Optional[AsyncOpenAI] = None,
        model: str = "",
        force_emergency: bool = False,
    ) -> Tuple[List[Dict[str, Any]], Optional[str]]:
        """Applies tiered compaction when char budget is exceeded or emergency overflow recovery is needed."""
        curr_chars = estimate_messages_chars(messages)
        if not force_emergency and curr_chars < self.soft_chars:
            return messages, None

        # Tier 1: Zero-cost semantic folding on older tool outputs
        keep_n = 2 if (force_emergency or curr_chars >= self.hard_chars) else 8
        compacted, folded_n = self.fold_older_tool_messages(messages, keep_recent_msgs=keep_n)
        after_t1 = estimate_messages_chars(compacted)
        if not force_emergency and after_t1 < self.hard_chars:
            if folded_n > 0:
                return compacted, f"Tier-1 语义折叠已释放 {curr_chars - after_t1} 字符（折叠 {folded_n} 条旧工具输出，核心数值已钉入账本）"
            return compacted, None

        # Tier 2 / Tier 3: Preserve system[0], pinned ledger, and recent tail; summarize middle conversation
        system_msg = compacted[0]
        tail_keep = 4 if force_emergency else 6
        if len(compacted) <= tail_keep + 2:
            return compacted, None

        # Ensure tail starts cleanly at a user or assistant (non-tool) boundary to avoid orphan tool responses
        split_idx = max(1, len(compacted) - tail_keep)
        while split_idx < len(compacted) and compacted[split_idx].get("role") == "tool":
            split_idx += 1
        if split_idx >= len(compacted):
            split_idx = max(1, len(compacted) - 1)

        middle = compacted[1:split_idx]
        tail = compacted[split_idx:]

        summary_text = ledger.render_pinned_block()
        if client is not None and model and not force_emergency and len(middle) >= 2:
            try:
                digest_input = "\n".join(
                    f"[{m.get('role')}]: {str(m.get('content') or '')[:500]}"
                    for m in middle[-10:]
                    if m.get("content")
                )
                resp = await client.chat.completions.create(
                    model=model,
                    temperature=0.1,
                    max_tokens=900,
                    messages=[
                        {
                            "role": "system",
                            "content": (
                                "你是对话状态压缩器。请用简体中文把以下诊断过程压缩为结构化摘要，"
                                "严格保留：1.已定性的根因与排除项；2.所有精确指标/题号/Chunk编号；"
                                "3.已达成的用户共识；4.尚未查完的事项。严禁丢失任何数字。"
                            ),
                        },
                        {"role": "user", "content": digest_input[:12000]},
                    ],
                )
                llm_summary = (resp.choices[0].message.content or "").strip()
                if llm_summary:
                    summary_text = f"{summary_text}\n\n[历史对话结构化摘要]\n{llm_summary}"
            except Exception:
                pass

        pinned_msg = {"role": "system", "content": summary_text}
        rebuilt = [system_msg, pinned_msg, *tail]
        after_t2 = estimate_messages_chars(rebuilt)
        mode_tag = "Tier-3 紧急压缩" if force_emergency else "Tier-2 结构化摘要压缩"
        return rebuilt, f"{mode_tag}已将上下文从 {curr_chars} 字符收口至 {after_t2} 字符（保留完整证据账本）"
