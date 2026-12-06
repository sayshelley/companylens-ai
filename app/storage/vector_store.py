"""Chroma 持久化索引，接收显式向量并在排序前限定文档范围。"""

from functools import cached_property
from pathlib import Path

import chromadb
from chromadb.config import Settings as ChromaSettings
from chromadb.errors import NotFoundError

from app.schemas import Chunk

COLLECTION_PREFIX = "companylens-"


class VectorStore:
    def __init__(self, path: Path, version: str, embedding_identity: str):
        self.path = path
        self.name = COLLECTION_PREFIX + version
        self.metadata = {"index_version": version, "embedding_identity": embedding_identity}

    @cached_property
    def client(self):
        return chromadb.PersistentClient(
            path=str(self.path.resolve()), settings=ChromaSettings(anonymized_telemetry=False)
        )

    @cached_property
    def collection(self):
        return self.client.get_or_create_collection(
            name=self.name,
            embedding_function=None,
            configuration={"hnsw": {"space": "cosine"}},
            metadata=self.metadata,
        )

    def upsert(self, chunks: list[Chunk], vectors: list[list[float]], document: dict) -> None:
        # Chroma 只存筛选必需的标量。原文和完整引用信息从 SQLite 读取。
        metadata = {
            "document_id": document["document_id"], "company_id": document["company_id"],
            "source_type": document["source_type"], "index_version": chunks[0].index_version,
        }
        for key in ("position", "location"):
            if document[key] is not None:
                metadata[key] = document[key]
        if document["published_at"]:
            metadata["published_year"] = int(document["published_at"][:4])
        self.collection.upsert(
            ids=[chunk.chunk_id for chunk in chunks],
            embeddings=vectors,
            metadatas=[metadata] * len(chunks),
        )

    def query(self, vector: list[float], document_ids: list[str], top_k: int) -> list[tuple[str, float]]:
        try:
            collection = self.client.get_collection(self.name, embedding_function=None)
        except NotFoundError:
            raise ValueError("向量集合缺失，请运行 rebuild-index。") from None
        results = collection.query(
            query_embeddings=[vector], n_results=top_k,
            where={"document_id": {"$in": document_ids}}, include=["distances"],
        )
        return list(zip(results["ids"][0], results["distances"][0], strict=True))

    def delete_document(self, document_id: str) -> None:
        # 删除时也清除其他模型版本中的旧向量。
        for item in self.client.list_collections():
            if item.name.startswith(COLLECTION_PREFIX):
                collection = self.client.get_collection(item.name, embedding_function=None)
                collection.delete(where={"document_id": document_id})
