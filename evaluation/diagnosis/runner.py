"""Background async task runner & SSE event replay buffer for RAG evaluation diagnosis."""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, AsyncGenerator, Callable, Dict, List, Optional, Tuple

from evaluation.diagnosis.agent import stream_diagnosis_chat
from evaluation.diagnosis.schemas import DiagnosisChatRequest

logger = logging.getLogger("lightrag.eval_diagnosis.runner")


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass
class DiagnosisRunState:
    session_id: str
    context: Dict[str, Any]
    question: str
    user_message: Dict[str, Any]
    assistant_id: str
    created_at: str
    updated_at: str
    title: str
    prior_message_count: int = 0
    status: str = "running"  # running | completed | error
    events: List[Tuple[str, Dict[str, Any]]] = field(default_factory=list)
    tools_trace: List[Dict[str, Any]] = field(default_factory=list)
    assistant_parts: List[str] = field(default_factory=list)
    latest_plan: Optional[Dict[str, Any]] = None
    last_error: Optional[str] = None
    budget_exhausted: bool = False
    persisted: bool = False
    finished_monotonic: Optional[float] = None
    cond: asyncio.Condition = field(default_factory=asyncio.Condition)
    task: Optional[asyncio.Task[Any]] = None

    def apply_event(self, ev_name: str, ev_data: Dict[str, Any]) -> None:
        """Applies one SSE payload to in-memory state and records it for replay."""
        self.updated_at = _utc_now_iso()
        if ev_name == "tool_call":
            self.tools_trace.append({
                "name": ev_data.get("name"),
                "arguments": ev_data.get("arguments"),
            })
        elif ev_name == "tool_result":
            t_name = ev_data.get("name")
            for idx in range(len(self.tools_trace) - 1, -1, -1):
                if self.tools_trace[idx].get("name") == t_name and "ok" not in self.tools_trace[idx]:
                    self.tools_trace[idx]["ok"] = ev_data.get("ok")
                    self.tools_trace[idx]["preview"] = ev_data.get("preview")
                    break
        elif ev_name == "text_delta":
            self.assistant_parts.append(str(ev_data.get("content") or ""))
        elif ev_name == "optimization_plan":
            self.latest_plan = ev_data.get("plan")
        elif ev_name == "error":
            self.last_error = str(ev_data.get("message") or "")
        elif ev_name == "done":
            self.budget_exhausted = bool(ev_data.get("budget_exhausted"))

        self.events.append((ev_name, ev_data))

    def build_assistant_message(self) -> Dict[str, Any]:
        msg: Dict[str, Any] = {
            "id": self.assistant_id,
            "role": "assistant",
            "content": "".join(self.assistant_parts),
            "tools": [dict(t) for t in self.tools_trace],
            "created_at": self.updated_at,
        }
        if self.latest_plan is not None:
            msg["plan"] = self.latest_plan
        if self.last_error:
            msg["error"] = self.last_error
        if self.budget_exhausted:
            msg["budget_exhausted"] = True
        return msg

    def last_preview(self) -> str:
        text = "".join(self.assistant_parts).strip()
        if text:
            return text[:120]
        if self.tools_trace:
            return f"正在执行工具: {self.tools_trace[-1].get('name') or 'diagnosis'}"[:120]
        return self.question[:120]

    def to_summary(self) -> Dict[str, Any]:
        return {
            "session_id": self.session_id,
            "task_id": str(self.context.get("task_id") or ""),
            "mode": str(self.context.get("mode") or ""),
            "test_number": self.context.get("test_number"),
            "baseline_task_id": str(self.context.get("baseline_task_id") or ""),
            "baseline_mode": str(self.context.get("baseline_mode") or ""),
            "project_id": str(self.context.get("project_id") or ""),
            "dataset_name": str(self.context.get("dataset_name") or ""),
            "title": self.title,
            "message_count": self.prior_message_count + 2,
            "last_preview": self.last_preview(),
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "active_status": self.status,
        }


class DiagnosisRunManager:
    """Manages detached asyncio diagnosis tasks so client disconnects do not abort reasoning."""

    def __init__(self, ttl_seconds: float = 600.0) -> None:
        self._runs: Dict[str, DiagnosisRunState] = {}
        self._ttl_seconds = ttl_seconds

    def _prune_expired(self) -> None:
        now = time.monotonic()
        expired = [
            sid
            for sid, run in self._runs.items()
            if run.status != "running"
            and run.finished_monotonic is not None
            and (now - run.finished_monotonic) > self._ttl_seconds
        ]
        for sid in expired:
            self._runs.pop(sid, None)

    def get_run(self, session_id: str) -> Optional[DiagnosisRunState]:
        self._prune_expired()
        return self._runs.get(session_id)

    def start_run(
        self,
        req: DiagnosisChatRequest,
        catalog_mgr: Any,
        stream_fn: Callable[[DiagnosisChatRequest], AsyncGenerator[Tuple[str, Dict[str, Any]], None]] = stream_diagnosis_chat,
    ) -> DiagnosisRunState:
        self._prune_expired()
        session_id = (req.session_id or "").strip() or f"diag_{uuid.uuid4().hex[:12]}"

        existing_run = self._runs.get(session_id)
        if existing_run and existing_run.status == "running":
            return existing_run

        existing_db = catalog_mgr.get_diagnosis_session(session_id)
        prior_count = len(existing_db.get("messages") or []) if existing_db else 0
        now_iso = _utc_now_iso()
        raw_q = req.question.strip().splitlines()[0] if req.question.strip() else "AI 诊断会话"
        title = (existing_db.get("title") if existing_db else None) or raw_q[:60] or "AI 诊断会话"
        created_at = (existing_db.get("created_at") if existing_db else None) or now_iso

        user_msg = {
            "id": f"u-{uuid.uuid4().hex[:8]}",
            "role": "user",
            "content": req.question,
            "created_at": now_iso,
        }
        run = DiagnosisRunState(
            session_id=session_id,
            context=req.context.model_dump(),
            question=req.question,
            user_message=user_msg,
            assistant_id=f"a-{uuid.uuid4().hex[:8]}",
            created_at=created_at,
            updated_at=now_iso,
            title=title,
            prior_message_count=prior_count,
        )
        run.events.append(("session", {"session_id": session_id}))
        self._runs[session_id] = run
        run.task = asyncio.create_task(self._execute_run(run, req, catalog_mgr, stream_fn))
        return run

    async def _execute_run(
        self,
        run: DiagnosisRunState,
        req: DiagnosisChatRequest,
        catalog_mgr: Any,
        stream_fn: Callable[[DiagnosisChatRequest], AsyncGenerator[Tuple[str, Dict[str, Any]], None]],
    ) -> None:
        saw_done = False
        try:
            async for ev_name, ev_data in stream_fn(req):
                if ev_name == "done":
                    saw_done = True
                async with run.cond:
                    run.apply_event(ev_name, ev_data)
                    run.cond.notify_all()
            if not saw_done:
                async with run.cond:
                    run.apply_event("done", {"tool_calls_used": len(run.tools_trace), "budget_exhausted": run.budget_exhausted})
                    run.cond.notify_all()
        except asyncio.CancelledError:
            async with run.cond:
                run.apply_event("error", {"message": "诊断任务已被取消"})
                run.apply_event("done", {"tool_calls_used": len(run.tools_trace), "budget_exhausted": run.budget_exhausted})
                run.cond.notify_all()
        except Exception as exc:
            logger.warning(f"Diagnosis background run {run.session_id} failed: {exc}")
            async with run.cond:
                run.apply_event("error", {"message": f"诊断推理异常: {exc}"})
                run.apply_event("done", {"tool_calls_used": len(run.tools_trace), "budget_exhausted": run.budget_exhausted})
                run.cond.notify_all()
        finally:
            assistant_msg = run.build_assistant_message()
            has_payload = bool(
                assistant_msg.get("content")
                or assistant_msg.get("tools")
                or assistant_msg.get("plan")
                or assistant_msg.get("error")
            )
            if has_payload:
                try:
                    catalog_mgr.append_diagnosis_turn(
                        session_id=run.session_id,
                        context=run.context,
                        user_message=run.user_message,
                        assistant_message=assistant_msg,
                    )
                    run.persisted = True
                except Exception as save_ex:
                    logger.warning(f"Failed to persist diagnosis session {run.session_id}: {save_ex}")

            async with run.cond:
                run.status = "error" if (run.last_error and not assistant_msg.get("content")) else "completed"
                run.finished_monotonic = time.monotonic()
                run.cond.notify_all()

    async def subscribe(
        self,
        session_id: str,
        offset: int = 0,
    ) -> AsyncGenerator[Tuple[str, Dict[str, Any]], None]:
        run = self._runs.get(session_id)
        if not run:
            return
        idx = max(0, int(offset))
        while True:
            async with run.cond:
                while idx >= len(run.events) and run.status == "running":
                    await run.cond.wait()
                batch = run.events[idx:]
                done = run.status != "running" and (idx + len(batch)) >= len(run.events)
            for item in batch:
                idx += 1
                yield item
            if done:
                return

    async def cancel_run(self, session_id: str) -> None:
        run = self._runs.pop(session_id, None)
        if run and run.task and not run.task.done():
            run.task.cancel()
            try:
                await run.task
            except BaseException:
                pass

    def merge_session_list(
        self,
        db_sessions: List[Dict[str, Any]],
        task_id: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        self._prune_expired()
        merged = [dict(s) for s in db_sessions]
        by_id = {s["session_id"]: s for s in merged}

        for sid, run in self._runs.items():
            if run.status != "running" or run.persisted:
                continue
            if task_id and str(run.context.get("task_id") or "") != task_id:
                continue
            summary = run.to_summary()
            if sid in by_id:
                by_id[sid].update({
                    "message_count": summary["message_count"],
                    "last_preview": summary["last_preview"],
                    "updated_at": summary["updated_at"],
                    "active_status": "running",
                })
            else:
                merged.insert(0, summary)
                by_id[sid] = summary

        for item in merged:
            if "active_status" not in item:
                run = self._runs.get(item["session_id"])
                item["active_status"] = run.status if run else "completed"
        return merged

    def merge_session_detail(
        self,
        session_id: str,
        db_detail: Optional[Dict[str, Any]],
    ) -> Optional[Dict[str, Any]]:
        self._prune_expired()
        run = self._runs.get(session_id)
        if run and not run.persisted:
            base = dict(db_detail) if db_detail else run.to_summary()
            prior_msgs = list((db_detail or {}).get("messages") or [])
            base["messages"] = prior_msgs + [run.user_message, run.build_assistant_message()]
            base["message_count"] = len(base["messages"])
            base["updated_at"] = run.updated_at
            base["active_status"] = run.status
            return base
        if db_detail is not None:
            res = dict(db_detail)
            res["active_status"] = run.status if run else "completed"
            return res
        return None


diagnosis_run_mgr = DiagnosisRunManager()
