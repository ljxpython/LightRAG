"""Pydantic schemas for LightRAG Evaluation Diagnosis Agent."""

from __future__ import annotations

from typing import Any, Dict, List, Literal, Optional
from pydantic import BaseModel, Field


class DiagnosisTargetContext(BaseModel):
    """Context passed from UI entry points (Run / Case / PK Comparison)."""

    task_id: str = Field(..., description="Target evaluation run task_id")
    mode: Optional[str] = Field(default=None, description="Selected retrieval mode (e.g., mix, hybrid)")
    test_number: Optional[int] = Field(default=None, description="Focused case test_number")
    baseline_task_id: Optional[str] = Field(default=None, description="Baseline task_id for PK comparison")
    baseline_mode: Optional[str] = Field(default=None, description="Baseline mode for PK comparison")
    project_id: Optional[str] = Field(default=None, description="Current workspace project_id")
    dataset_name: Optional[str] = Field(default=None, description="Dataset filename")


class DiagnosisMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str
    tools: Optional[List[Dict[str, Any]]] = None


class DiagnosisChatRequest(BaseModel):
    session_id: Optional[str] = Field(default=None, description="Optional diagnosis session ID for history persistence")
    context: DiagnosisTargetContext
    messages: List[DiagnosisMessage] = Field(default_factory=list)
    question: str = Field(..., min_length=1, max_length=6000)


class RecommendedParams(BaseModel):
    mode: Optional[str] = None
    top_k: Optional[int] = None
    chunk_top_k: Optional[int] = None
    enable_rerank: Optional[bool] = None
    max_total_tokens: Optional[int] = None
    user_prompt: Optional[str] = None


class OptimizationActionItem(BaseModel):
    title: str
    target: str = Field(..., description="Target area: retrieval_params / prompt / rerank / ingestion / eval_case")
    before: str = ""
    after: str = ""
    rationale: str = ""


class OptimizationPlanPayload(BaseModel):
    title: str
    root_cause_layer: str
    summary: str
    recommended_params: RecommendedParams = Field(default_factory=RecommendedParams)
    action_items: List[OptimizationActionItem] = Field(default_factory=list)
    tradeoffs: List[str] = Field(default_factory=list)
    verification_steps: List[str] = Field(default_factory=list)
