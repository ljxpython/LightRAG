"""Safe loader for progressive-disclosure RAG diagnosis & tuning skill guides."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Dict, List

SKILLS_DIR = Path(__file__).resolve().parent / "skills"
_VALID_TOPIC_RE = re.compile(r"^[a-z0-9-]+$")


def list_diagnosis_skills() -> List[Dict[str, str]]:
    """Lists all available RAG diagnosis & tuning skill topics with first-line summaries."""
    if not SKILLS_DIR.exists():
        return []
    items: List[Dict[str, str]] = []
    for md_file in sorted(SKILLS_DIR.glob("*.md")):
        topic = md_file.stem
        if not _VALID_TOPIC_RE.match(topic):
            continue
        summary = ""
        try:
            for line in md_file.read_text(encoding="utf-8").splitlines():
                stripped = line.strip()
                if stripped and not stripped.startswith("#"):
                    summary = stripped[:160]
                    break
                if stripped.startswith("# "):
                    summary = stripped[2:].strip()[:160]
        except Exception:
            summary = topic
        items.append({"topic": topic, "title_or_summary": summary})
    return items


def read_diagnosis_skill(topic: str, max_chars: int = 8000) -> str:
    """Reads a skill guide safely, blocking path traversal and arbitrary file reads."""
    clean_topic = (topic or "").strip()
    if clean_topic.endswith(".md"):
        clean_topic = clean_topic[:-3]
    if not clean_topic or not _VALID_TOPIC_RE.match(clean_topic):
        raise ValueError(f"非法技能主题标识: {topic!r}（仅允许小写字母、数字与连字符）")

    skills_root = SKILLS_DIR.resolve()
    target = (skills_root / f"{clean_topic}.md").resolve()
    if target.parent != skills_root or not target.is_file():
        available = [s["topic"] for s in list_diagnosis_skills()]
        raise FileNotFoundError(f"未找到诊断技能 {clean_topic!r}，可用列表: {available}")

    text = target.read_text(encoding="utf-8")
    if len(text) > max_chars:
        text = text[:max_chars] + f"\n\n... [技能文档已截断，原始总长 {len(text)} 字符]"
    return text
