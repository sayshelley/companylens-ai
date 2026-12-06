"""串联本地文件、SQLite 和 Chroma，管理导入、重试、删除与重建。"""

import logging
import time
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

from chromadb.errors import ChromaError
from filelock import FileLock

from app.config import Settings
from app.ingestion.chunker import CHUNKER_VERSION, chunk_id_for, split_sections
from app.ingestion.parsers import FORMATS, PARSER_VERSION, parse_document
from app.retrieval.embeddings import Embedder
from app.schemas import Chunk, DocumentMetadata, IngestionResult
from app.storage.sqlite_store import SQLiteStore
from app.storage.vector_store import VectorStore

logger = logging.getLogger(__name__)


class IngestionService:
    def __init__(self, settings: Settings, db: SQLiteStore, embedder: Embedder):
        self.settings = settings
        self.db = db
        self.embedder = embedder
        geometry = f"{PARSER_VERSION}:{CHUNKER_VERSION}:{settings.chunk_size}:{settings.chunk_overlap}"
        self.chunk_version = sha256(geometry.encode()).hexdigest()[:12]
        model_version = sha256(f"cosine:{embedder.identity}".encode()).hexdigest()[:16]
        self.version = f"{self.chunk_version}-{model_version}"
        self.vectors = VectorStore(settings.chroma_path, self.version, embedder.identity)
        # 本地 Chroma 以单进程为使用前提，同一索引目录的 CLI 操作排队执行。
        settings.chroma_path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = FileLock(str(settings.chroma_path.resolve()) + ".lock", timeout=60)

    def ingest_document(self, file: Path, metadata: DocumentMetadata) -> IngestionResult:
        self.db.require_company(metadata.company_id)
        if file.suffix.lower() not in FORMATS or not file.is_file():
            raise ValueError("请选择存在的本地 PDF、TXT、Markdown 或 HTML 文件。")
        limit = self.settings.max_file_mb * 1024 * 1024
        with file.open("rb") as source:
            contents = source.read(limit + 1)
        if len(contents) > limit:
            raise ValueError(f"文件超过 {self.settings.max_file_mb} MiB 上限。")
        digest = sha256(contents).hexdigest()
        with self.lock:
            current = self.db.find_document(metadata.company_id, digest)
            if current and current["status"] == "indexed":
                if current["index_version"] != self.version:
                    raise ValueError("已有文档的索引配置不同，请先运行 rebuild-index。")
                document_id = current["document_id"]
                return IngestionResult(
                    document_id, "indexed", len(self.db.get_chunks(document_id)), duplicate=True,
                )
            document_id = current["document_id"] if current else uuid4().hex
            if current and current["status"] == "deleted":
                self._delete(document_id)
            path = (self.settings.data_dir / "raw" / metadata.company_id /
                    f"{document_id}{file.suffix.lower()}").resolve()
            self.db.register_document(metadata, document_id, path, digest, PARSER_VERSION)
            document = self.db.get_document(document_id)
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(contents)
            except OSError:
                return self._failed(document, "保存原始文件失败，请检查数据目录与磁盘权限。")
            return self._index(document)

    def _index(self, document: dict, *, reuse_chunks: bool = False) -> IngestionResult:
        start = time.perf_counter()
        document_id = document["document_id"]
        warnings = ()
        phase = "parse"
        try:
            chunks = self.db.get_chunks(document_id) if reuse_chunks else []
            if chunks and all(chunk.index_version.startswith(self.chunk_version + "-") for chunk in chunks):
                chunks = [
                    replace(chunk, chunk_id=chunk_id_for(document_id, self.version, chunk.chunk_index),
                            index_version=self.version)
                    for chunk in chunks
                ]
            else:
                result = parse_document(Path(document["local_path"]))
                warnings = result.warnings
                chunks = split_sections(
                    result.sections, document_id, self.settings.chunk_size,
                    self.settings.chunk_overlap, self.version,
                )
            if not chunks:
                raise ValueError("文件中没有可索引的正文。")
            self.db.replace_chunks(document_id, chunks, self.version)
            logger.info("stage=parse company=%s document=%s chunks=%s elapsed_ms=%.1f",
                        document["company_id"], document_id, len(chunks), (time.perf_counter() - start) * 1000)
            phase = "embed"
            self._write_vectors(chunks, document)
            phase = "publish"
            self.db.set_status(document_id, "indexed")
        except (OSError, RuntimeError, ValueError, ImportError, ChromaError) as exc:
            safe_message = str(exc) if phase == "parse" and isinstance(exc, ValueError) else None
            return self._failed(document, safe_message or
                                f"{phase} 阶段失败（{type(exc).__name__}）。检查原文、模型缓存或索引目录后重试。")
        logger.info("stage=index company=%s document=%s chunks=%s elapsed_ms=%.1f",
                    document["company_id"], document_id, len(chunks), (time.perf_counter() - start) * 1000)
        return IngestionResult(document_id, "indexed", len(chunks), warnings=warnings)

    def _write_vectors(self, chunks: list[Chunk], document: dict) -> None:
        # 分批计算与写入。中断时 SQLite 状态会隐藏部分写入的向量。
        for offset in range(0, len(chunks), self.settings.embedding_batch_size):
            batch = chunks[offset:offset + self.settings.embedding_batch_size]
            vectors = self.embedder.embed_texts([chunk.text for chunk in batch])
            self.vectors.upsert(batch, vectors, document)

    def _failed(self, document: dict, message: str) -> IngestionResult:
        self.db.set_status(document["document_id"], "failed", message)
        logger.warning("stage=index company=%s document=%s status=failed",
                       document["company_id"], document["document_id"])
        return IngestionResult(document["document_id"], "failed", error_message=message)

    def rebuild_index(self, company_id: str) -> list[IngestionResult]:
        with self.lock:
            return [
                self._index(document, reuse_chunks=True)
                for document in self.db.list_documents(company_id) if document["status"] != "deleted"
            ]

    def delete_document(self, document_id: str, *, confirmed: bool = False) -> None:
        if not confirmed:
            raise ValueError("请使用 --yes 确认删除原始文件、片段和索引。")
        with self.lock:
            self._delete(document_id)

    def _delete(self, document_id: str) -> None:
        document = self.db.get_document(document_id)
        self.db.set_status(document_id, "deleted")
        # 先从检索中撤下，再清理持久化数据。清理中断可重复执行。
        self.vectors.delete_document(document_id)
        Path(document["local_path"]).unlink(missing_ok=True)
        self.db.purge_deleted_chunks(document_id)
