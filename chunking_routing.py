"""Shared per-document chunking routing & tenant source-file resolution helpers.

Bridges outer gateways (WebUI /ops upload & FastMCP ingest_service) to LightRAG's
native per-document process_options + chunk_options pipeline with 0 intrusion into
the upstream `lightrag/` package and zero `lightrag.api.config.parse_args()` side-effects.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from functools import wraps
from pathlib import Path
from typing import Any, Dict, List, Literal, Mapping, Optional, Sequence

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from lightrag.constants import (
    MAX_R_SEPARATOR_CHARS,
    MAX_R_SEPARATORS,
    PROCESS_OPTION_CHUNK_CHARS,
    PROCESS_OPTION_CHUNK_FIXED,
    PROCESS_OPTION_CHUNK_PARAGRAH,
    PROCESS_OPTION_CHUNK_RECURSIVE,
    PROCESS_OPTION_CHUNK_VECTOR,
)
from lightrag.parser.routing import (
    chunk_strategy_key,
    encode_parse_engine,
    parse_process_options,
    resolve_chunk_options,
    resolve_parser_directives,
    sanitize_process_options,
)

_STRATEGY_CHAR_BY_NAME: Dict[str, str] = {
    "F": PROCESS_OPTION_CHUNK_FIXED,
    "FIXED_TOKEN": PROCESS_OPTION_CHUNK_FIXED,
    "R": PROCESS_OPTION_CHUNK_RECURSIVE,
    "RECURSIVE_CHARACTER": PROCESS_OPTION_CHUNK_RECURSIVE,
    "V": PROCESS_OPTION_CHUNK_VECTOR,
    "SEMANTIC_VECTOR": PROCESS_OPTION_CHUNK_VECTOR,
    "P": PROCESS_OPTION_CHUNK_PARAGRAH,
    "PARAGRAPH_SEMANTIC": PROCESS_OPTION_CHUNK_PARAGRAH,
}


class _BaseChunkParams(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    chunk_token_size: Optional[int] = Field(default=None, ge=1)


class _OverlapChunkParams(_BaseChunkParams):
    chunk_overlap_token_size: Optional[int] = Field(default=None, ge=0)


class _FixedChunkParams(_OverlapChunkParams):
    split_by_character: Optional[str] = None
    split_by_character_only: Optional[bool] = None


class _RecursiveChunkParams(_OverlapChunkParams):
    separators: Optional[List[str]] = Field(default=None, max_length=MAX_R_SEPARATORS)

    @field_validator("separators")
    @classmethod
    def _check_separators(cls, v: Optional[List[str]]) -> Optional[List[str]]:
        if v is not None:
            for item in v:
                if len(item) > MAX_R_SEPARATOR_CHARS:
                    raise ValueError(f"separator exceeds {MAX_R_SEPARATOR_CHARS} characters")
        return v


class _ParagraphChunkParams(_OverlapChunkParams):
    drop_references: Optional[bool] = None


class _VectorChunkParams(_BaseChunkParams):
    breakpoint_threshold_type: Optional[
        Literal["percentile", "standard_deviation", "interquartile", "gradient"]
    ] = None
    breakpoint_threshold_amount: Optional[float] = None
    buffer_size: Optional[int] = Field(default=None, ge=1)

    @field_validator("breakpoint_threshold_amount", mode="before")
    @classmethod
    def _reject_nonfinite(cls, v: Any) -> Any:
        if isinstance(v, float) and not math.isfinite(v):
            raise ValueError("breakpoint_threshold_amount must be finite")
        return v

    @model_validator(mode="after")
    def _check_amount(self) -> "_VectorChunkParams":
        amt = self.breakpoint_threshold_amount
        if amt is not None and amt <= 0:
            raise ValueError("breakpoint_threshold_amount must be > 0")
        if (
            amt is not None
            and self.breakpoint_threshold_type in ("percentile", "gradient")
            and amt > 100
        ):
            raise ValueError("breakpoint_threshold_amount must be within (0, 100] for percentile/gradient")
        return self


_PARAMS_MODEL_BY_KEY: Dict[str, type[_BaseChunkParams]] = {
    "fixed_token": _FixedChunkParams,
    "recursive_character": _RecursiveChunkParams,
    "paragraph_semantic": _ParagraphChunkParams,
    "semantic_vector": _VectorChunkParams,
}


@dataclass(frozen=True)
class ResolvedUploadChunking:
    engine: str
    parse_engine: str
    process_options: str
    strategy_key: str
    chunk_options: Dict[str, Any]


def normalize_chunk_strategy(strategy: Optional[str]) -> Optional[str]:
    """Normalizes 'auto'/None -> None, or 'F'/'R'/'V'/'P' / long names -> selector char."""
    raw = (strategy or "").strip()
    if not raw or raw.lower() == "auto":
        return None
    normalized = _STRATEGY_CHAR_BY_NAME.get(raw.upper())
    if normalized is None:
        raise ValueError(
            f"Unsupported chunk_strategy {strategy!r}; expected one of: auto, F, R, V, P"
        )
    return normalized


def merge_process_options(base_options: str, strategy_char: Optional[str]) -> str:
    """Preserves non-chunking flags (i/t/e/!) from base_options while applying strategy_char."""
    clean_base = sanitize_process_options(base_options)
    if strategy_char is None:
        return clean_base or PROCESS_OPTION_CHUNK_FIXED
    flags = "".join(ch for ch in clean_base if ch not in PROCESS_OPTION_CHUNK_CHARS)
    return f"{flags}{strategy_char}"


def _validate_merged_chunk_options(chunk_options: Mapping[str, Any], strategy_key: str) -> None:
    sub = chunk_options.get(strategy_key) or {}
    if strategy_key == "semantic_vector":
        amt = sub.get("breakpoint_threshold_amount")
        kind = sub.get("breakpoint_threshold_type") or "percentile"
        if amt is not None and kind in ("percentile", "gradient") and amt > 100:
            raise ValueError(
                f"breakpoint_threshold_amount ({amt}) must be within (0, 100] for '{kind}'"
            )
        return

    if (
        strategy_key == "fixed_token"
        and sub.get("split_by_character")
        and sub.get("split_by_character_only")
    ):
        return

    overlap = sub.get("chunk_overlap_token_size")
    size = sub.get("chunk_token_size") or chunk_options.get("chunk_token_size")
    if overlap is not None and size is not None and overlap >= size:
        raise ValueError(
            f"chunk_overlap_token_size ({overlap}) must be < chunk_token_size ({size})"
        )


def resolve_upload_chunking_directives(
    file_name: str,
    *,
    chunk_strategy: Optional[str] = "auto",
    chunk_params: Optional[Mapping[str, Any]] = None,
    addon_params: Optional[Mapping[str, Any]] = None,
    require_external_endpoint: bool = True,
) -> ResolvedUploadChunking:
    """Resolves engine, process_options, and validated chunk_options without losing LIGHTRAG_PARSER flags."""
    directives = resolve_parser_directives(
        file_name,
        require_external_endpoint=require_external_endpoint,
    )
    strategy_char = normalize_chunk_strategy(chunk_strategy)
    effective_options = merge_process_options(directives.process_options, strategy_char)
    active_selector = parse_process_options(effective_options).chunking
    strategy_key = chunk_strategy_key(effective_options)

    chunk_options = resolve_chunk_options(
        addon_params,
        process_options=effective_options,
    )

    hint_params = directives.chunk_params.get(active_selector)
    if hint_params:
        chunk_options[strategy_key].update(hint_params)

    if chunk_params:
        model_cls = _PARAMS_MODEL_BY_KEY.get(strategy_key)
        if model_cls is None:
            raise ValueError(f"Chunk params are not supported for strategy {strategy_key!r}")
        validated = model_cls.model_validate(dict(chunk_params))
        chunk_options[strategy_key].update(
            validated.model_dump(exclude_unset=True, exclude_none=True)
        )

    _validate_merged_chunk_options(chunk_options, strategy_key)

    parse_engine_field = encode_parse_engine(directives.engine, directives.engine_params)
    return ResolvedUploadChunking(
        engine=directives.engine,
        parse_engine=parse_engine_field,
        process_options=effective_options,
        strategy_key=strategy_key,
        chunk_options=chunk_options,
    )


def attach_tenant_source_resolver(rag: Any, extra_dirs: Sequence[Path]) -> None:
    """Wraps `rag._resolve_source_file_for_parser` on the instance to check tenant-isolated dirs first."""
    existing_dirs = list(getattr(rag, "_tenant_source_dirs", []))
    merged_dirs: list[Path] = []
    for d in [*extra_dirs, *existing_dirs]:
        p = Path(d)
        if p not in merged_dirs:
            merged_dirs.append(p)
    rag._tenant_source_dirs = merged_dirs

    if getattr(rag, "_tenant_source_resolver_attached", False):
        return

    orig_resolver = rag._resolve_source_file_for_parser

    @wraps(orig_resolver)
    def _wrapped_resolver(
        file_path: str,
        *,
        source_file: str | None = None,
        parser_engine: str | None = None,
    ) -> str:
        names = []
        if source_file:
            s_name = Path(str(source_file).strip()).name
            if s_name:
                names.append(s_name)
        f_name = Path(str(file_path or "").strip()).name
        if f_name and f_name not in names:
            names.append(f_name)

        for root in getattr(rag, "_tenant_source_dirs", []):
            for name in names:
                cand = root / name
                if cand.is_file():
                    return str(cand)
        return orig_resolver(
            file_path,
            source_file=source_file,
            parser_engine=parser_engine,
        )

    rag._resolve_source_file_for_parser = _wrapped_resolver
    rag._tenant_source_resolver_attached = True
