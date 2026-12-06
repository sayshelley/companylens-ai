"""问题向量化、公司隔离与证据读取。"""

import logging
import time
from dataclasses import dataclass
from typing import Literal

from app.ingestion.service import IngestionService
from app.schemas import RetrievalFilters

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class RetrievalResult:
    status: Literal["ok", "empty_knowledge_base", "no_match"]
    hits: list[dict]
    elapsed_ms: float
    mode: str = "dense"


class DenseRetriever:
    def __init__(self, ingestion: IngestionService):
        self.ingestion = ingestion

    def retrieve(
        self, company_id: str, question: str, top_k: int | None = None,
        filters: RetrievalFilters | None = None,
    ) -> RetrievalResult:
        start = time.perf_counter()
        if not question.strip():
            raise ValueError("问题不能为空。")
        filters = filters or RetrievalFilters()
        if filters.published_from and filters.published_to and filters.published_from > filters.published_to:
            raise ValueError("起始发布日期不能晚于结束日期。")
        k = self.ingestion.settings.top_k if top_k is None else top_k
        if k < 1:
            raise ValueError("top_k 必须大于 0。")
        db = self.ingestion.db
        db.require_company(company_id)
        with self.ingestion.lock:
            documents = db.indexed_documents(company_id, filters)
            if not documents:
                status = "no_match" if db.indexed_documents(company_id, RetrievalFilters()) else "empty_knowledge_base"
                return self._result(company_id, status, [], start)
            if any(doc["index_version"] != self.ingestion.version for doc in documents):
                raise ValueError("索引配置与已入库文档不一致，请运行 rebuild-index。")
            # SQL 先限定企业、状态和可选字段，Chroma 在候选集合内计算 top_k。
            vector = self.ingestion.embedder.embed_texts([question.strip()])[0]
            ranked = self.ingestion.vectors.query(vector, [doc["document_id"] for doc in documents], k)
            evidence = db.chunk_evidence([chunk_id for chunk_id, _ in ranked])
            if not ranked or len(evidence) != len(ranked):
                raise ValueError("SQLite 与 Chroma 的索引记录不一致，请运行 rebuild-index。")
            hits = [
                evidence[chunk_id] | {"rank": rank, "distance": distance, "similarity": 1 - distance}
                for rank, (chunk_id, distance) in enumerate(ranked, start=1)
            ]
        return self._result(company_id, "ok", hits, start)

    def _result(self, company_id: str, status, hits: list[dict], start: float) -> RetrievalResult:
        elapsed = (time.perf_counter() - start) * 1000
        logger.info("stage=retrieve company=%s mode=dense status=%s hits=%s elapsed_ms=%.1f",
                    company_id, status, len(hits), elapsed)
        return RetrievalResult(status, hits, round(elapsed, 2))
