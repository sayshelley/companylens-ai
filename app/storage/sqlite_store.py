"""保存企业、文档状态和可重建的片段，向量检索以这里的状态为准。"""

import json
import sqlite3
from contextlib import contextmanager
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Iterator

from app.schemas import Chunk, Company, DocumentMetadata, RetrievalFilters

SCHEMA = """
CREATE TABLE IF NOT EXISTS companies (
    company_id TEXT PRIMARY KEY, legal_name TEXT NOT NULL, aliases_json TEXT NOT NULL,
    ticker TEXT, exchange TEXT, country TEXT, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS documents (
    document_id TEXT PRIMARY KEY, company_id TEXT NOT NULL REFERENCES companies,
    title TEXT NOT NULL, source_type TEXT NOT NULL, source_platform TEXT,
    source_url TEXT, canonical_url TEXT, published_at TEXT, collected_at TEXT NOT NULL,
    reporting_period TEXT, category TEXT, department TEXT, position TEXT, location TEXT,
    verification_status TEXT NOT NULL, local_path TEXT NOT NULL, content_hash TEXT NOT NULL,
    parser_version TEXT NOT NULL, index_version TEXT,
    status TEXT NOT NULL CHECK (status IN ('pending', 'parsed', 'indexed', 'failed', 'deleted')),
    error_message TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
    UNIQUE (company_id, content_hash)
);
CREATE TABLE IF NOT EXISTS chunks (
    chunk_id TEXT PRIMARY KEY, document_id TEXT NOT NULL REFERENCES documents,
    chunk_index INTEGER NOT NULL, text TEXT NOT NULL, char_start INTEGER NOT NULL,
    char_end INTEGER NOT NULL, page_number INTEGER, section_title TEXT,
    text_hash TEXT NOT NULL, index_version TEXT NOT NULL, created_at TEXT NOT NULL,
    UNIQUE (document_id, chunk_index)
);
CREATE INDEX IF NOT EXISTS documents_company_status ON documents (company_id, status);
"""


def now() -> str:
    return datetime.now(UTC).isoformat()


class SQLiteStore:
    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.executescript(SCHEMA)

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        db = sqlite3.connect(self.path)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA foreign_keys = ON")
            with db:
                yield db
        finally:
            db.close()

    def add_company(self, company: Company) -> None:
        with self.connect() as db:
            db.execute(
                "INSERT INTO companies VALUES (?, ?, ?, ?, ?, ?, ?)",
                (company.company_id, company.legal_name, json.dumps(company.aliases, ensure_ascii=False),
                 company.ticker, company.exchange, company.country, now()),
            )

    def list_companies(self) -> list[dict]:
        with self.connect() as db:
            rows = [dict(row) for row in db.execute("SELECT * FROM companies ORDER BY company_id")]
        for row in rows:
            row["aliases"] = json.loads(row.pop("aliases_json"))
        return rows

    def require_company(self, company_id: str) -> None:
        with self.connect() as db:
            if db.execute("SELECT 1 FROM companies WHERE company_id = ?", (company_id,)).fetchone() is None:
                raise ValueError(f"企业尚未登记：{company_id}")

    def list_documents(self, company_id: str) -> list[dict]:
        self.require_company(company_id)
        with self.connect() as db:
            rows = db.execute(
                "SELECT * FROM documents WHERE company_id = ? ORDER BY created_at, document_id",
                (company_id,),
            )
            return [dict(row) for row in rows]

    def get_document(self, document_id: str) -> dict:
        with self.connect() as db:
            row = db.execute("SELECT * FROM documents WHERE document_id = ?", (document_id,)).fetchone()
        if row is None:
            raise ValueError("找不到该文档 ID。")
        return dict(row)

    def find_document(self, company_id: str, content_hash: str) -> dict | None:
        with self.connect() as db:
            row = db.execute(
                "SELECT * FROM documents WHERE company_id = ? AND content_hash = ?",
                (company_id, content_hash),
            ).fetchone()
        return dict(row) if row is not None else None

    def register_document(
        self, metadata: DocumentMetadata, document_id: str, path: Path,
        content_hash: str, parser_version: str,
    ) -> None:
        timestamp = now()
        params = metadata.model_dump(mode="json") | {
            "document_id": document_id, "local_path": str(path), "content_hash": content_hash,
            "parser_version": parser_version, "collected_at": timestamp,
            "created_at": timestamp, "updated_at": timestamp, "status": "pending",
        }
        columns = ", ".join(params)
        placeholders = ", ".join(f":{key}" for key in params)
        with self.connect() as db:
            # 字段名来自固定 schema，用户输入全部作为绑定参数。
            updates = ", ".join(f"{key} = excluded.{key}" for key in params
                                if key not in {"document_id", "created_at"})
            db.execute(
                f"INSERT INTO documents ({columns}) VALUES ({placeholders}) "
                f"ON CONFLICT(document_id) DO UPDATE SET {updates}, error_message = NULL",
                params,
            )

    def replace_chunks(self, document_id: str, chunks: list[Chunk], index_version: str) -> None:
        """同一事务写入全部片段和 parsed 状态，解析成功的片段可用于恢复。"""
        with self.connect() as db:
            db.execute("DELETE FROM chunks WHERE document_id = ?", (document_id,))
            db.executemany(
                """INSERT INTO chunks VALUES (
                    :chunk_id, :document_id, :chunk_index, :text, :char_start, :char_end,
                    :page_number, :section_title, :text_hash, :index_version, :created_at
                )""",
                (asdict(chunk) | {"created_at": now()} for chunk in chunks),
            )
            db.execute(
                "UPDATE documents SET status = 'parsed', index_version = ?, updated_at = ? "
                "WHERE document_id = ?", (index_version, now(), document_id),
            )

    def get_chunks(self, document_id: str) -> list[Chunk]:
        with self.connect() as db:
            rows = db.execute(
                "SELECT * FROM chunks WHERE document_id = ? ORDER BY chunk_index", (document_id,),
            ).fetchall()
        return [Chunk(**{key: row[key] for key in Chunk.__dataclass_fields__}) for row in rows]

    def set_status(self, document_id: str, status: str, error_message: str | None = None) -> None:
        with self.connect() as db:
            db.execute(
                "UPDATE documents SET status = ?, error_message = ?, updated_at = ? WHERE document_id = ?",
                (status, error_message, now(), document_id),
            )

    def purge_deleted_chunks(self, document_id: str) -> None:
        with self.connect() as db:
            db.execute("DELETE FROM chunks WHERE document_id = ?", (document_id,))

    def indexed_documents(self, company_id: str, filters: RetrievalFilters) -> list[dict]:
        conditions = ["company_id = ?", "status = 'indexed'"]
        values = [company_id]
        for condition, value in (
            ("published_at >= ?", filters.published_from),
            ("published_at <= ?", filters.published_to),
            ("position = ?", filters.position),
            ("location = ?", filters.location),
        ):
            if value is not None:
                conditions.append(condition)
                values.append(str(value))
        if filters.source_types:
            conditions.append("source_type IN (" + ", ".join("?" for _ in filters.source_types) + ")")
            values.extend(filters.source_types)
        with self.connect() as db:
            rows = db.execute(
                "SELECT * FROM documents WHERE " + " AND ".join(conditions), values
            )
            return [dict(row) for row in rows]

    def chunk_evidence(self, chunk_ids: list[str]) -> dict[str, dict]:
        if not chunk_ids:
            return {}
        placeholders = ", ".join("?" for _ in chunk_ids)
        with self.connect() as db:
            rows = db.execute(
                "SELECT c.*, d.company_id, d.title, d.source_type, d.source_platform, "
                "d.source_url, d.published_at, d.reporting_period, d.verification_status "
                "FROM chunks c JOIN documents d USING(document_id) "
                f"WHERE d.status = 'indexed' AND c.chunk_id IN ({placeholders})",
                chunk_ids,
            )
            return {row["chunk_id"]: dict(row) for row in rows}
