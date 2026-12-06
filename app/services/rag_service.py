"""编排检索、证据装配、生成与引用校验，供 CLI 调用。"""

import logging
import time
from dataclasses import asdict

from app.generation.answer import build_sources, prompt_source, validate_answer
from app.generation.llm import GenerationError, LLM
from app.generation.prompts import SYSTEM_PROMPT, user_message
from app.retrieval.dense import DenseRetriever
from app.schemas import AnswerDraft, RetrievalFilters

logger = logging.getLogger(__name__)


class RAGService:
    def __init__(self, retriever: DenseRetriever, llm: LLM, context_budget: int):
        self.retriever = retriever
        self.llm = llm
        self.context_budget = context_budget

    def ask(
        self, company_id: str, question: str, top_k: int | None = None,
        filters: RetrievalFilters | None = None, *, debug: bool = False,
    ) -> dict:
        retrieval = self.retriever.retrieve(company_id, question, top_k, filters)
        sources = build_sources(retrieval.hits, self.context_budget)
        generation_ms = 0.0
        if sources:
            start = time.perf_counter()
            draft = self._generate(company_id, question, sources)
            generation_ms = round((time.perf_counter() - start) * 1000, 2)
            logger.info("stage=generate company=%s status=%s elapsed_ms=%.1f",
                        company_id, draft.status, generation_ms)
        else:
            reason = {
                "empty_knowledge_base": "该企业尚无已索引资料。",
                "no_match": "没有满足筛选条件的资料。",
                "ok": "证据上下文预算不足以容纳片段。",
            }[retrieval.status]
            draft = AnswerDraft(
                status="insufficient_evidence", answer="现有资料不足以回答该问题。",
                citations=[], information_gaps=[reason], conflicts=[], warnings=[],
            )
        response = draft.model_dump() | {
            "sources": [source for source in sources if source["id"] in draft.citations],
        }
        if debug:
            response["debug"] = asdict(retrieval) | {
                "sent_source_ids": [source["id"] for source in sources],
                "generation_ms": generation_ms,
            }
        return response

    def _generate(self, company_id: str, question: str, sources: list[dict]) -> AnswerDraft:
        available = {source["id"] for source in sources}
        evidence = [prompt_source(source) for source in sources]
        for attempt in range(2):
            reply = self.llm.complete(SYSTEM_PROMPT, user_message(question, evidence, retry=attempt == 1))
            try:
                return validate_answer(reply, available)
            except ValueError as exc:
                logger.warning("stage=generate company=%s attempt=%s validation_error=%s",
                               company_id, attempt + 1, type(exc).__name__)
        raise GenerationError("LLM 输出两次未通过结构或引用校验。可用 retrieve 查看原始证据。")
