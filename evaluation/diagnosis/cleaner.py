"""Deterministic trace, retrieval chunk, and runtime evidence cleaner for RAG diagnosis."""

from __future__ import annotations

import hashlib
import re
from typing import Any, Dict, List, Optional, Tuple


SENSITIVE_KEYS = frozenset({
    "api_key",
    "apikey",
    "token",
    "access_token",
    "refresh_token",
    "secret",
    "password",
    "passwd",
    "authorization",
    "auth",
    "x-api-key",
    "mlflow_tracking_password",
})

_SECRET_PATTERNS: List[Tuple[re.Pattern[str], str]] = [
    # OpenAI / DeepSeek / generic sk- tokens
    (re.compile(r"\bsk-[A-Za-z0-9_-]{8,}\b"), "sk-***REDACTED***"),
    # Bearer tokens
    (re.compile(r"\bBearer\s+[A-Za-z0-9._-]{8,}\b", re.IGNORECASE), "Bearer ***REDACTED***"),
    # Key=Value or Key: Value assignments
    (
        re.compile(
            r"(?i)\b(api_key|apikey|secret|password|passwd|access_token|token)\b(\s*[:=]\s*[\"\x27]?)([^\s\"\x27,;]{4,})([\"\x27]?)"
        ),
        r"\1\2***REDACTED***\4",
    ),
    # Basic auth credentials in URL: http://user:pass@host
    (re.compile(r"(https?://)([^:/@\s]+):([^/@\s]+)@"), r"\1***:***@"),
    # Query signature / token params in signed URLs
    (
        re.compile(r"([?&](?:token|key|secret|signature|sig|x-amz-signature)=)([^&\s]+)", re.IGNORECASE),
        r"\1***REDACTED***",
    ),
    # Host absolute path prefixes (Ubuntu / macOS)
    (re.compile(r"/(?:home|Users)/[A-Za-z0-9._-]+(?:/[A-Za-z0-9._-]+)*/LightRAG/"), "<REPO_ROOT>/"),
    (re.compile(r"/(?:home|Users)/[A-Za-z0-9._-]+/"), "<HOST_HOME>/"),
]


class TraceLogCleaner:
    """Deterministic cleaner for RAG retrieval chunks, evaluation logs, and MLflow traces."""

    @staticmethod
    def redact_text(text: str) -> Tuple[str, int]:
        """Masks secrets, credentials, and host absolute paths in text."""
        if not text:
            return "", 0
        cleaned = text
        count = 0
        for pattern, replacement in _SECRET_PATTERNS:
            cleaned, n = pattern.subn(replacement, cleaned)
            count += n
        return cleaned, count

    @classmethod
    def redact_obj(cls, obj: Any) -> Tuple[Any, int]:
        """Recursively redacts dict/list/str structures."""
        if isinstance(obj, str):
            return cls.redact_text(obj)
        if isinstance(obj, list):
            total = 0
            out = []
            for item in obj:
                c_item, n = cls.redact_obj(item)
                out.append(c_item)
                total += n
            return out, total
        if isinstance(obj, dict):
            total = 0
            out: Dict[str, Any] = {}
            for k, v in obj.items():
                k_str = str(k)
                if k_str.lower() in SENSITIVE_KEYS and v not in (None, "", []):
                    out[k_str] = "***REDACTED***"
                    total += 1
                else:
                    c_val, n = cls.redact_obj(v)
                    out[k_str] = c_val
                    total += n
            return out, total
        return obj, 0

    @staticmethod
    def truncate_head_tail(text: str, max_chars: int = 1200) -> Tuple[str, bool, int]:
        """Preserves head (65%) and tail (30%) when text exceeds max_chars."""
        if not text:
            return "", False, 0
        raw_len = len(text)
        if max_chars <= 0 or raw_len <= max_chars:
            return text, False, raw_len
        if max_chars < 80:
            return text[:max_chars], True, raw_len
        head_len = int(max_chars * 0.65)
        tail_len = max(20, int(max_chars * 0.25))
        omitted = raw_len - head_len - tail_len
        truncated = (
            f"{text[:head_len]}\n"
            f"... [已截断 {omitted} 字符，原始总长 {raw_len} 字符] ...\n"
            f"{text[-tail_len:]}"
        )
        return truncated, True, raw_len

    @staticmethod
    def _extract_chunk_text_and_doc(item: Any, idx: int) -> Tuple[str, str]:
        if isinstance(item, dict):
            text = str(item.get("content") or item.get("text") or item.get("preview") or "")
            doc_hint = str(
                item.get("file_path")
                or item.get("title")
                or item.get("source")
                or item.get("chunk_id")
                or f"chunk-{idx}"
            )
            return text, doc_hint
        text = str(item or "")
        doc_hint = f"chunk-{idx}"
        # Heuristic: LightRAG chunks often include Reference/file metadata or markdown heading
        first_line = text.strip().splitlines()[0].strip() if text.strip() else ""
        if first_line.startswith("#"):
            doc_hint = first_line.lstrip("# ").strip()[:48]
        return text, doc_hint

    @classmethod
    def clean_contexts(
        cls,
        contexts: List[Any],
        max_chars_per_chunk: int = 1200,
        max_chunks: int = 20,
    ) -> Dict[str, Any]:
        """Deduplicates, redacts, and truncates retrieval contexts with [Chunk #i] anchors."""
        raw_list = contexts or []
        seen_hashes: Dict[str, int] = {}
        items: List[Dict[str, Any]] = []
        redacted_total = 0
        duplicate_count = 0

        for idx, raw_item in enumerate(raw_list, start=1):
            raw_text, doc_hint = cls._extract_chunk_text_and_doc(raw_item, idx)
            doc_hint_clean, n_doc = cls.redact_text(doc_hint)
            text_redacted, n_txt = cls.redact_text(raw_text)
            redacted_total += n_doc + n_txt

            norm_key = hashlib.sha1(" ".join(text_redacted.split()).encode("utf-8")).hexdigest()[:12]
            if norm_key in seen_hashes:
                duplicate_count += 1
                first_idx = seen_hashes[norm_key]
                if len(items) < max_chunks:
                    items.append({
                        "chunk_index": idx,
                        "anchor": f"[Chunk #{idx} | {doc_hint_clean}]",
                        "duplicate_of": first_idx,
                        "raw_length": len(raw_text),
                        "truncated": False,
                        "content": f"[重复切片，内容与 Chunk #{first_idx} 完全一致，已折叠]",
                    })
                continue

            seen_hashes[norm_key] = idx
            if len(items) >= max_chunks:
                continue

            clipped, is_trunc, raw_len = cls.truncate_head_tail(text_redacted, max_chars=max_chars_per_chunk)
            items.append({
                "chunk_index": idx,
                "anchor": f"[Chunk #{idx} | {doc_hint_clean}]",
                "duplicate_of": None,
                "raw_length": raw_len,
                "truncated": is_trunc,
                "content": clipped,
            })

        return {
            "total_raw_chunks": len(raw_list),
            "unique_chunks": len(seen_hashes),
            "duplicate_count": duplicate_count,
            "redacted_count": redacted_total,
            "shown_chunks": len(items),
            "items": items,
        }

    @classmethod
    def clean_mlflow_trace(
        cls,
        trace_data: Dict[str, Any],
        max_attr_chars: int = 900,
    ) -> Dict[str, Any]:
        """Normalizes MLflow trace spans into a compact waterfall with redacted IO."""
        spans_raw = trace_data.get("spans") or []
        redacted_total = 0

        # Determine trace baseline start timestamp (ns or ms)
        starts = [s.get("start_time_ns") for s in spans_raw if s.get("start_time_ns") is not None]
        min_start_ns = min(starts) if starts else None

        waterfall: List[Dict[str, Any]] = []
        error_spans: List[Dict[str, Any]] = []

        total_duration_ms = float(trace_data.get("execution_time_ms") or 0.0)
        if total_duration_ms <= 0 and spans_raw:
            durs = []
            for s in spans_raw:
                st = s.get("start_time_ns")
                ed = s.get("end_time_ns")
                if st is not None and ed is not None and ed >= st:
                    durs.append((ed - st) / 1_000_000.0)
            if durs:
                total_duration_ms = max(durs)

        for idx, sp in enumerate(spans_raw, start=1):
            st_ns = sp.get("start_time_ns")
            ed_ns = sp.get("end_time_ns")
            dur_ms = round((ed_ns - st_ns) / 1_000_000.0, 2) if (st_ns is not None and ed_ns is not None and ed_ns >= st_ns) else float(sp.get("duration_ms") or 0.0)
            offset_ms = round((st_ns - min_start_ns) / 1_000_000.0, 2) if (st_ns is not None and min_start_ns is not None) else 0.0
            pct = round((dur_ms / total_duration_ms) * 100.0, 1) if total_duration_ms > 0 else 0.0

            inputs_clean, n_in = cls.redact_obj(sp.get("inputs"))
            outputs_clean, n_out = cls.redact_obj(sp.get("outputs"))
            redacted_total += n_in + n_out

            in_str, _, _ = cls.truncate_head_tail(str(inputs_clean) if inputs_clean is not None else "", max_attr_chars)
            out_str, _, _ = cls.truncate_head_tail(str(outputs_clean) if outputs_clean is not None else "", max_attr_chars)

            status = str(sp.get("status") or "OK")
            entry = {
                "seq": idx,
                "span_id": str(sp.get("span_id") or f"sp-{idx}"),
                "parent_id": sp.get("parent_id"),
                "name": str(sp.get("name") or "unknown"),
                "span_type": str(sp.get("span_type") or "CHAIN"),
                "status": status,
                "start_offset_ms": offset_ms,
                "duration_ms": dur_ms,
                "pct_of_total": pct,
                "inputs_preview": in_str,
                "outputs_preview": out_str,
            }
            waterfall.append(entry)
            if status.upper() not in ("OK", "UNSET", "STATUS_CODE_OK"):
                error_spans.append(entry)

        waterfall_sorted = sorted(waterfall, key=lambda x: x["start_offset_ms"])
        top_slowest = sorted(
            [{"name": w["name"], "span_id": w["span_id"], "duration_ms": w["duration_ms"], "pct_of_total": w["pct_of_total"]} for w in waterfall],
            key=lambda x: x["duration_ms"],
            reverse=True,
        )[:5]

        return {
            "trace_id": trace_data.get("trace_id"),
            "status": trace_data.get("status", "OK"),
            "total_duration_ms": round(total_duration_ms, 2),
            "span_count": len(waterfall),
            "redacted_count": redacted_total,
            "top_slowest_spans": top_slowest,
            "error_spans": error_spans,
            "waterfall": waterfall_sorted,
        }
