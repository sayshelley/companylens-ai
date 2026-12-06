"""按预算选择证据、生成请求内引用 ID，并核对结构化输出。"""

import json
import re

from app.schemas import AnswerDraft

CITATION = re.compile(r"\[(S[0-9]+)\]")
JSON_FENCE = re.compile(r"\A\s*\x60{3}(?:json)?\s*(.*?)\s*\x60{3}\s*\Z", re.I | re.S)
SOURCE_FIELDS = (
    "company_id", "document_id", "chunk_id", "title", "source_type", "source_platform",
    "source_url", "published_at", "reporting_period", "verification_status",
    "page_number", "section_title", "char_start", "char_end", "text",
)
PROMPT_FIELDS = (
    "id", "company_id", "title", "source_type", "published_at", "reporting_period",
    "verification_status", "page_number", "section_title", "text",
)


def prompt_source(source: dict) -> dict:
    return {key: source[key] for key in PROMPT_FIELDS}


def build_sources(hits: list[dict], budget: int) -> list[dict]:
    """按排名装入证据，以 JSON 的 UTF-8 字节数保守估算跨模型预算。"""
    sources = []
    remaining = budget - len("[]")
    for hit in hits:
        source = {key: hit[key] for key in SOURCE_FIELDS}
        source["id"] = f"S{len(sources) + 1}"
        if sources:
            remaining -= len(", ")
        text = source["text"]
        source["text"] = ""
        overhead = len(json.dumps(prompt_source(source), ensure_ascii=False).encode())
        if overhead >= remaining:
            break
        # 对最后一个片段按字符裁剪，将真实送入提示词的摘录保留在 sources。
        lo, hi = 0, len(text)
        while lo < hi:
            mid = (lo + hi + 1) // 2
            quoted = json.dumps(text[:mid], ensure_ascii=False).encode()
            if overhead + len(quoted) - len('""') <= remaining:
                lo = mid
            else:
                hi = mid - 1
        if lo == 0:
            break
        source["text"] = text[:lo]
        source["char_end"] = source["char_start"] + lo
        sources.append(source)
        if lo < len(text):
            break
        remaining -= len(json.dumps(prompt_source(source), ensure_ascii=False).encode())
    return sources


def validate_answer(raw: str, available_ids: set[str]) -> AnswerDraft:
    fence = JSON_FENCE.fullmatch(raw)
    draft = AnswerDraft.model_validate_json(fence.group(1) if fence else raw)
    cited = set(draft.citations)
    inline = set(CITATION.findall("\n".join([
        draft.answer, *draft.information_gaps, *draft.conflicts, *draft.warnings,
    ])))
    if not cited <= available_ids or cited != inline or len(cited) != len(draft.citations):
        raise ValueError("引用必须与正文编号一致，并属于本次证据。")
    if draft.status != "insufficient_evidence" and not CITATION.search(draft.answer):
        raise ValueError("有事实结论的回答需要在正文中标注证据。")
    if draft.status != "answered" and not any(gap.strip() for gap in draft.information_gaps):
        raise ValueError("证据不足时需要说明缺失信息。")
    return draft
