#!/usr/bin/env python3
"""
Lightweight Catalog & Metadata Lineage Manager for LightRAG.
Uses local SQLite3 (sandbox_storage/catalog.sqlite) in WAL mode to provide
zero-dependency relational metadata querying for projects, datasets, and eval runs.
Completely decoupled from official LightRAG core.
"""

import json
import logging
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger("catalog_manager")


class CatalogManager:
    """Manages local relational metadata catalog using SQLite in WAL mode."""

    def __init__(self, db_path: Optional[Path] = None):
        if db_path is None:
            db_path = Path(__file__).resolve().parent / "sandbox_storage" / "catalog.sqlite"
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _get_conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode = WAL;")
        conn.execute("PRAGMA synchronous = NORMAL;")
        return conn

    def _init_db(self):
        with self._get_conn() as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS projects (
                    tenant_id TEXT NOT NULL,
                    project_id TEXT NOT NULL,
                    name TEXT,
                    code TEXT,
                    description TEXT,
                    active_version TEXT DEFAULT 'rev_1',
                    docs_count INTEGER DEFAULT 0,
                    updated_at TEXT,
                    PRIMARY KEY (tenant_id, project_id)
                );
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS datasets (
                    name TEXT PRIMARY KEY,
                    project_id TEXT,
                    revision_id TEXT DEFAULT 'rev_1',
                    cases_count INTEGER DEFAULT 0,
                    source_docs_json TEXT,
                    is_benchmark INTEGER DEFAULT 0,
                    is_archived INTEGER DEFAULT 0,
                    created_at TEXT,
                    updated_at TEXT
                );
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS eval_runs (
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
                    overall_score REAL,
                    pass_rate REAL,
                    metrics_summary_json TEXT,
                    report_file TEXT,
                    chunk_top_k INTEGER,
                    enable_rerank INTEGER,
                    user_prompt TEXT,
                    max_total_tokens INTEGER,
                    params_json TEXT,
                    created_at TEXT,
                    completed_at TEXT
                );
            """)
            # Auto-migrate existing eval_runs columns
            cursor = conn.execute("PRAGMA table_info(eval_runs)")
            existing_cols = {row[1] for row in cursor.fetchall()}
            for col, col_type in [
                ("overall_score", "REAL"),
                ("pass_rate", "REAL"),
                ("metrics_summary_json", "TEXT"),
                ("report_file", "TEXT"),
                ("chunk_top_k", "INTEGER"),
                ("enable_rerank", "INTEGER"),
                ("user_prompt", "TEXT"),
                ("max_total_tokens", "INTEGER"),
                ("params_json", "TEXT"),
            ]:
                if col not in existing_cols:
                    try:
                        conn.execute(f"ALTER TABLE eval_runs ADD COLUMN {col} {col_type};")
                    except Exception:
                        pass
            conn.execute("""
                CREATE TABLE IF NOT EXISTS eval_diagnosis_sessions (
                    session_id TEXT PRIMARY KEY,
                    task_id TEXT NOT NULL,
                    mode TEXT DEFAULT '',
                    test_number INTEGER,
                    baseline_task_id TEXT DEFAULT '',
                    baseline_mode TEXT DEFAULT '',
                    project_id TEXT DEFAULT '',
                    dataset_name TEXT DEFAULT '',
                    title TEXT NOT NULL,
                    messages_json TEXT NOT NULL DEFAULT '[]',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
            """)
            conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_diag_sessions_task
                ON eval_diagnosis_sessions(task_id, updated_at DESC);
            """)
            conn.commit()

    def upsert_project(
        self,
        tenant_id: str,
        project_id: str,
        name: Optional[str] = None,
        code: Optional[str] = None,
        description: str = "",
        active_version: str = "rev_1",
        docs_count: int = 0,
    ):
        now = datetime.now(timezone.utc).isoformat()
        with self._get_conn() as conn:
            conn.execute("""
                INSERT INTO projects (tenant_id, project_id, name, code, description, active_version, docs_count, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(tenant_id, project_id) DO UPDATE SET
                    name = COALESCE(excluded.name, projects.name),
                    code = COALESCE(excluded.code, projects.code),
                    description = excluded.description,
                    active_version = excluded.active_version,
                    docs_count = excluded.docs_count,
                    updated_at = excluded.updated_at;
            """, (tenant_id, project_id, name, code, description, active_version, docs_count, now))
            conn.commit()

    def list_projects(self) -> List[Dict[str, Any]]:
        with self._get_conn() as conn:
            rows = conn.execute("SELECT * FROM projects ORDER BY updated_at DESC").fetchall()
            return [dict(r) for r in rows]

    def remove_project(self, tenant_id: str, project_id: str):
        with self._get_conn() as conn:
            conn.execute("DELETE FROM projects WHERE tenant_id = ? AND project_id = ?;", (tenant_id, project_id))
            conn.commit()

    def upsert_dataset(
        self,
        name: str,
        project_id: Optional[str],
        revision_id: str = "rev_1",
        cases_count: int = 0,
        source_docs: Optional[List[str]] = None,
        is_benchmark: bool = False,
    ):
        now = datetime.now(timezone.utc).isoformat()
        docs_json = json.dumps(source_docs or [])
        with self._get_conn() as conn:
            conn.execute("""
                INSERT INTO datasets (name, project_id, revision_id, cases_count, source_docs_json, is_benchmark, is_archived, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, 0, ?, ?)
                ON CONFLICT(name) DO UPDATE SET
                    project_id = excluded.project_id,
                    revision_id = excluded.revision_id,
                    cases_count = excluded.cases_count,
                    source_docs_json = excluded.source_docs_json,
                    is_benchmark = excluded.is_benchmark,
                    is_archived = 0,
                    updated_at = excluded.updated_at;
            """, (name, project_id, revision_id, cases_count, docs_json, 1 if is_benchmark else 0, now, now))
            conn.commit()

    def archive_dataset(self, name: str):
        now = datetime.now(timezone.utc).isoformat()
        with self._get_conn() as conn:
            conn.execute("UPDATE datasets SET is_archived = 1, updated_at = ? WHERE name = ?;", (now, name))
            conn.commit()

    def list_datasets(self, include_archived: bool = False) -> List[Dict[str, Any]]:
        with self._get_conn() as conn:
            query = "SELECT * FROM datasets WHERE is_archived = 0 ORDER BY updated_at DESC;" if not include_archived else "SELECT * FROM datasets ORDER BY updated_at DESC;"
            rows = conn.execute(query).fetchall()
            results = []
            for r in rows:
                item = dict(r)
                item["source_docs"] = json.loads(item.get("source_docs_json") or "[]")
                item["is_benchmark"] = bool(item.get("is_benchmark"))
                results.append(item)
            return results

    def record_eval_run(
        self,
        task_id: str,
        project_id: str,
        dataset_name: str,
        modes: List[str],
        top_k: int = 40,
        limit_count: Optional[int] = None,
        status: str = "running",
        chunk_top_k: Optional[int] = None,
        enable_rerank: Optional[bool] = None,
        user_prompt: Optional[str] = None,
        max_total_tokens: Optional[int] = None,
        params: Optional[Dict[str, Any]] = None,
    ):
        now = datetime.now(timezone.utc).isoformat()
        rerank_int = None if enable_rerank is None else (1 if enable_rerank else 0)
        params_json = json.dumps(params, ensure_ascii=False) if params is not None else None
        with self._get_conn() as conn:
            conn.execute("""
                INSERT INTO eval_runs (
                    task_id, project_id, dataset_name, modes_json, top_k, limit_count,
                    status, progress, chunk_top_k, enable_rerank, user_prompt, max_total_tokens,
                    params_json, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, 10, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(task_id) DO UPDATE SET
                    status = excluded.status,
                    progress = excluded.progress,
                    chunk_top_k = COALESCE(excluded.chunk_top_k, eval_runs.chunk_top_k),
                    enable_rerank = COALESCE(excluded.enable_rerank, eval_runs.enable_rerank),
                    user_prompt = COALESCE(excluded.user_prompt, eval_runs.user_prompt),
                    max_total_tokens = COALESCE(excluded.max_total_tokens, eval_runs.max_total_tokens),
                    params_json = COALESCE(excluded.params_json, eval_runs.params_json);
            """, (
                task_id, project_id, dataset_name, json.dumps(modes), top_k, limit_count,
                status, chunk_top_k, rerank_int, user_prompt, max_total_tokens, params_json, now
            ))
            conn.commit()

    @staticmethod
    def _row_to_eval_run(r) -> Dict[str, Any]:
        rerank_val = None if r[16] is None else bool(r[16])
        return {
            "task_id": r[0],
            "project_id": r[1],
            "dataset_name": r[2],
            "modes": json.loads(r[3]) if r[3] else [],
            "top_k": r[4],
            "limit_count": r[5],
            "status": r[6],
            "progress": r[7],
            "runs": json.loads(r[8]) if r[8] else [],
            "result_url": r[9],
            "overall_score": r[10],
            "pass_rate": r[11],
            "metrics_summary": json.loads(r[12]) if r[12] else {},
            "report_file": r[13],
            "created_at": r[14],
            "completed_at": r[15],
            "enable_rerank": rerank_val,
            "chunk_top_k": r[17],
            "user_prompt": r[18],
            "max_total_tokens": r[19],
            "params": json.loads(r[20]) if r[20] else {},
        }

    def update_eval_run(
        self,
        task_id: str,
        status: str,
        progress: int,
        runs: Optional[List[str]] = None,
        result_url: Optional[str] = None,
        overall_score: Optional[float] = None,
        pass_rate: Optional[float] = None,
        metrics_summary: Optional[Dict[str, Any]] = None,
        report_file: Optional[str] = None,
    ):
        now = datetime.now(timezone.utc).isoformat() if status in ("completed", "failed") else None
        runs_json = json.dumps(runs) if runs else None
        metrics_json = json.dumps(metrics_summary) if metrics_summary is not None else None
        with self._get_conn() as conn:
            conn.execute("""
                UPDATE eval_runs SET
                    status = ?,
                    progress = ?,
                    runs_json = COALESCE(?, runs_json),
                    result_url = COALESCE(?, result_url),
                    overall_score = COALESCE(?, overall_score),
                    pass_rate = COALESCE(?, pass_rate),
                    metrics_summary_json = COALESCE(?, metrics_summary_json),
                    report_file = COALESCE(?, report_file),
                    completed_at = COALESCE(?, completed_at)
                WHERE task_id = ?;
            """, (status, progress, runs_json, result_url, overall_score, pass_rate, metrics_json, report_file, now, task_id))
            conn.commit()

    _EVAL_RUN_COLS = """task_id, project_id, dataset_name, modes_json, top_k, limit_count,
                           status, progress, runs_json, result_url, overall_score, pass_rate,
                           metrics_summary_json, report_file, created_at, completed_at,
                           enable_rerank, chunk_top_k, user_prompt, max_total_tokens, params_json"""

    def list_eval_runs(self, project_id: Optional[str] = None, limit: int = 50) -> List[Dict[str, Any]]:
        with self._get_conn() as conn:
            if project_id and project_id != "all":
                cursor = conn.execute(f"""
                    SELECT {self._EVAL_RUN_COLS}
                    FROM eval_runs
                    WHERE project_id = ?
                    ORDER BY created_at DESC
                    LIMIT ?;
                """, (project_id, limit))
            else:
                cursor = conn.execute(f"""
                    SELECT {self._EVAL_RUN_COLS}
                    FROM eval_runs
                    ORDER BY created_at DESC
                    LIMIT ?;
                """, (limit,))
            return [self._row_to_eval_run(r) for r in cursor.fetchall()]

    def get_eval_run(self, task_id: str) -> Optional[Dict[str, Any]]:
        with self._get_conn() as conn:
            cursor = conn.execute(f"""
                SELECT {self._EVAL_RUN_COLS}
                FROM eval_runs
                WHERE task_id = ?;
            """, (task_id,))
            r = cursor.fetchone()
            return self._row_to_eval_run(r) if r else None

    def delete_eval_run(self, task_id: str) -> bool:
        """Deletes an evaluation run record and cleans up associated report file."""
        run_item = self.get_eval_run(task_id)
        if not run_item:
            return False

        report_file = run_item.get("report_file")
        if report_file:
            try:
                rf_path = Path(report_file)
                if rf_path.is_file() and rf_path.exists():
                    rf_path.unlink(missing_ok=True)
            except Exception:
                pass

        with self._get_conn() as conn:
            cursor = conn.execute("DELETE FROM eval_runs WHERE task_id = ?;", (task_id,))
            conn.commit()
            return cursor.rowcount > 0

    def sync_from_filesystem(self, storage_root: Path, datasets_dir: Path):
        """Self-healing scan: populates catalog.sqlite from existing physical files."""
        try:
            # 1. Sync projects
            if storage_root.exists():
                for tenant in storage_root.iterdir():
                    if not tenant.is_dir() or tenant.name.startswith("."):
                        continue
                    if tenant.name == "eval_benchmark":
                        rev = tenant / "rev_1"
                        docs_f = rev / "kv_store_full_docs.json"
                        cnt = len(json.loads(docs_f.read_text())) if docs_f.exists() else 0
                        self.upsert_project(
                            tenant_id="__default",
                            project_id="eval_benchmark",
                            name="评测基准 (eval_benchmark)",
                            code="eval_benchmark",
                            active_version="rev_1",
                            docs_count=cnt,
                        )
                        continue
                    for p in tenant.iterdir():
                        if not p.is_dir() or p.name.startswith("."):
                            continue
                        meta_f = p / "meta.json"
                        meta = json.loads(meta_f.read_text()) if meta_f.exists() else {}
                        active = p / "active"
                        docs_f = active / "kv_store_full_docs.json"
                        cnt = len(json.loads(docs_f.read_text())) if docs_f.exists() else 0
                        self.upsert_project(
                            tenant_id=tenant.name,
                            project_id=p.name,
                            name=meta.get("name") or p.name,
                            code=meta.get("code") or p.name[:8],
                            active_version=meta.get("active_version", "rev_1"),
                            docs_count=cnt,
                        )

            # 2. Sync datasets
            if datasets_dir.exists():
                for f in datasets_dir.glob("*.json"):
                    if f.name.startswith("."):
                        continue
                    try:
                        data = json.loads(f.read_text(encoding="utf-8"))
                        manifest = data.get("corpus_manifest", {})
                        cases = data.get("cases") or data.get("test_cases") or []
                        p_id = manifest.get("project_id", data.get("project_id", "unknown"))
                        is_bench = (
                            f.name == "business_qa.json"
                            or "benchmark" in f.name.lower()
                            or p_id == "eval_benchmark"
                        )
                        docs = manifest.get("source_docs", [])
                        if not docs:
                            # Extract unique source_docs from cases
                            docs_set = set()
                            for c in cases:
                                for d in c.get("source_docs", []):
                                    docs_set.add(d)
                            docs = list(docs_set)
                        self.upsert_dataset(
                            name=f.name,
                            project_id=p_id,
                            revision_id=manifest.get("revision_id", "rev_1"),
                            cases_count=len(cases),
                            source_docs=docs,
                            is_benchmark=is_bench,
                        )
                    except Exception as ex:
                        logger.warning(f"Failed to index dataset {f.name}: {ex}")

            # 3. Clean up orphaned running eval runs from prior crashes/restarts
            with self._get_conn() as conn:
                conn.execute("UPDATE eval_runs SET status = 'aborted', progress = 0 WHERE status = 'running';")
                conn.commit()
        except Exception as e:
            logger.error(f"Catalog sync from filesystem encountered error: {e}", exc_info=True)



    # ------------------------------------------------------------------
    # Evaluation Diagnosis Session History
    # ------------------------------------------------------------------
    def get_diagnosis_session(self, session_id: str) -> Optional[Dict[str, Any]]:
        with self._get_conn() as conn:
            row = conn.execute(
                """
                SELECT session_id, task_id, mode, test_number, baseline_task_id, baseline_mode,
                       project_id, dataset_name, title, messages_json, created_at, updated_at
                FROM eval_diagnosis_sessions
                WHERE session_id = ?;
                """,
                (session_id,),
            ).fetchone()
            if not row:
                return None
            return {
                "session_id": row[0],
                "task_id": row[1],
                "mode": row[2] or "",
                "test_number": row[3],
                "baseline_task_id": row[4] or "",
                "baseline_mode": row[5] or "",
                "project_id": row[6] or "",
                "dataset_name": row[7] or "",
                "title": row[8],
                "messages": json.loads(row[9] or "[]"),
                "created_at": row[10],
                "updated_at": row[11],
            }

    def append_diagnosis_turn(
        self,
        session_id: str,
        context: Dict[str, Any],
        user_message: Dict[str, Any],
        assistant_message: Dict[str, Any],
        title: Optional[str] = None,
    ) -> Dict[str, Any]:
        now = datetime.now(timezone.utc).isoformat()
        existing = self.get_diagnosis_session(session_id)
        if existing:
            msgs = list(existing.get("messages") or [])
            msgs.extend([user_message, assistant_message])
            final_title = existing.get("title") or title or "AI 诊断会话"
            created_at = existing.get("created_at") or now
        else:
            msgs = [user_message, assistant_message]
            raw_q = str(user_message.get("content") or "").strip().splitlines()[0] if user_message.get("content") else "AI 诊断会话"
            final_title = (title or raw_q)[:60] or "AI 诊断会话"
            created_at = now

        with self._get_conn() as conn:
            conn.execute(
                """
                INSERT INTO eval_diagnosis_sessions (
                    session_id, task_id, mode, test_number, baseline_task_id, baseline_mode,
                    project_id, dataset_name, title, messages_json, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(session_id) DO UPDATE SET
                    title = excluded.title,
                    messages_json = excluded.messages_json,
                    updated_at = excluded.updated_at;
                """,
                (
                    session_id,
                    str(context.get("task_id") or ""),
                    str(context.get("mode") or ""),
                    context.get("test_number"),
                    str(context.get("baseline_task_id") or ""),
                    str(context.get("baseline_mode") or ""),
                    str(context.get("project_id") or ""),
                    str(context.get("dataset_name") or ""),
                    final_title,
                    json.dumps(msgs, ensure_ascii=False),
                    created_at,
                    now,
                ),
            )
            conn.commit()
        return {
            "session_id": session_id,
            "title": final_title,
            "message_count": len(msgs),
            "updated_at": now,
        }

    def list_diagnosis_sessions(
        self, task_id: Optional[str] = None, limit: int = 30
    ) -> List[Dict[str, Any]]:
        safe_limit = max(1, min(int(limit or 30), 100))
        with self._get_conn() as conn:
            if task_id:
                rows = conn.execute(
                    """
                    SELECT session_id, task_id, mode, test_number, baseline_task_id, baseline_mode,
                           project_id, dataset_name, title, messages_json, created_at, updated_at
                    FROM eval_diagnosis_sessions
                    WHERE task_id = ?
                    ORDER BY updated_at DESC
                    LIMIT ?;
                    """,
                    (task_id, safe_limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT session_id, task_id, mode, test_number, baseline_task_id, baseline_mode,
                           project_id, dataset_name, title, messages_json, created_at, updated_at
                    FROM eval_diagnosis_sessions
                    ORDER BY updated_at DESC
                    LIMIT ?;
                    """,
                    (safe_limit,),
                ).fetchall()

        items: List[Dict[str, Any]] = []
        for r in rows:
            msgs = json.loads(r[9] or "[]")
            last_preview = ""
            if msgs:
                last_preview = str(msgs[-1].get("content") or "")[:120]
            items.append({
                "session_id": r[0],
                "task_id": r[1],
                "mode": r[2] or "",
                "test_number": r[3],
                "baseline_task_id": r[4] or "",
                "baseline_mode": r[5] or "",
                "project_id": r[6] or "",
                "dataset_name": r[7] or "",
                "title": r[8],
                "message_count": len(msgs),
                "last_preview": last_preview,
                "created_at": r[10],
                "updated_at": r[11],
            })
        return items

    def delete_diagnosis_session(self, session_id: str) -> bool:
        with self._get_conn() as conn:
            cursor = conn.execute(
                "DELETE FROM eval_diagnosis_sessions WHERE session_id = ?;",
                (session_id,),
            )
            conn.commit()
            return cursor.rowcount > 0


catalog_mgr = CatalogManager()
