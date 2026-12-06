"""本地命令行入口。输出 JSON 到 stdout，日志与错误输出到 stderr。"""

import argparse
import json
import logging
import sqlite3
import sys
from dataclasses import asdict
from pathlib import Path
from uuid import uuid4

from chromadb.errors import ChromaError
from filelock import Timeout
from pydantic import ValidationError

from app.config import Settings
from app.generation.llm import GenerationError, OpenAICompatibleLLM
from app.ingestion.service import IngestionService
from app.logging_config import configure_logging, request_id
from app.retrieval.dense import DenseRetriever
from app.retrieval.embeddings import SentenceEmbedder
from app.schemas import SOURCE_TYPES, Company, DocumentMetadata, RetrievalFilters
from app.services.rag_service import RAGService
from app.storage.sqlite_store import SQLiteStore

logger = logging.getLogger(__name__)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="CompanyLens AI 本地企业资料问答")
    commands = parser.add_subparsers(dest="command", required=True)
    company = commands.add_parser("company", help="企业登记")
    actions = company.add_subparsers(dest="action", required=True)
    add = actions.add_parser("add", help="添加企业")
    add.add_argument("--id", dest="company_id", required=True)
    add.add_argument("--name", dest="legal_name", required=True)
    add.add_argument("--alias", dest="aliases", action="append", default=[])
    add.add_argument("--ticker")
    add.add_argument("--exchange")
    add.add_argument("--country")
    actions.add_parser("list", help="列出企业")

    ingest = commands.add_parser("ingest", help="导入一份本地资料，可重复执行以导入多份")
    ingest.add_argument("--company", dest="company_id", required=True)
    ingest.add_argument("--file", type=Path, required=True)
    ingest.add_argument("--title", required=True)
    ingest.add_argument("--source-type", choices=SOURCE_TYPES, required=True)
    for field in (
        "source-platform", "source-url", "canonical-url", "published-at", "reporting-period",
        "category", "department", "position", "location",
    ):
        ingest.add_argument(f"--{field}")
    ingest.add_argument("--verification-status", choices=("verified", "unverified"), default="unverified")

    commands.add_parser("documents", help="查看企业文档和状态").add_argument(
        "--company", dest="company_id", required=True,
    )
    commands.add_parser("rebuild-index", help="重建企业的可用文档索引").add_argument(
        "--company", dest="company_id", required=True,
    )
    delete = commands.add_parser("delete-document", help="删除原文、片段与向量")
    delete.add_argument("--document", dest="document_id", required=True)
    delete.add_argument("--yes", action="store_true", help="确认删除")

    for name, help_text in (("retrieve", "仅检索，展示候选证据"), ("ask", "生成有引用的回答")):
        query = commands.add_parser(name, help=help_text)
        query.add_argument("--company", dest="company_id", required=True)
        query.add_argument("--question", required=True)
        query.add_argument("--top-k", type=int)
        query.add_argument("--source-type", dest="source_types", action="append", choices=SOURCE_TYPES, default=[])
        query.add_argument("--published-from", help="起始发布日期 YYYY-MM-DD")
        query.add_argument("--published-to", help="结束发布日期 YYYY-MM-DD")
        query.add_argument("--position")
        query.add_argument("--location")
        if name == "ask":
            query.add_argument("--debug", action="store_true")
    return parser


def dispatch(args: argparse.Namespace, settings: Settings) -> tuple[object, int]:
    db = SQLiteStore(settings.sqlite_path)
    if args.command == "company":
        if args.action == "list":
            return db.list_companies(), 0
        company = Company.model_validate(vars(args))
        try:
            db.add_company(company)
        except sqlite3.IntegrityError:
            raise ValueError("该企业 ID 已存在，请使用 company list 核对。") from None
        return company.model_dump(), 0
    if args.command == "documents":
        return db.list_documents(args.company_id), 0

    ingestion = IngestionService(settings, db, SentenceEmbedder(settings))
    if args.command == "ingest":
        result = ingestion.ingest_document(args.file, DocumentMetadata.model_validate(vars(args)))
        return asdict(result), int(result.status == "failed")
    if args.command == "delete-document":
        ingestion.delete_document(args.document_id, confirmed=args.yes)
        return {"status": "deleted", "document_id": args.document_id}, 0
    if args.command == "rebuild-index":
        results = ingestion.rebuild_index(args.company_id)
        return [asdict(result) for result in results], int(any(result.status == "failed" for result in results))

    retriever = DenseRetriever(ingestion)
    filters = RetrievalFilters.model_validate(vars(args))
    if args.command == "retrieve":
        return asdict(retriever.retrieve(args.company_id, args.question, args.top_k, filters)), 0
    rag = RAGService(retriever, OpenAICompatibleLLM(settings), settings.max_context_tokens)
    return rag.ask(args.company_id, args.question, args.top_k, filters, debug=args.debug), 0


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    configure_logging()
    request_id.set(uuid4().hex[:12])
    try:
        result, code = dispatch(args, Settings())
    except ValidationError as exc:
        error = "；".join(
            f"{'.'.join(map(str, issue['loc'])) or '配置'} {issue['msg']}"
            for issue in exc.errors(include_input=False, include_url=False)
        )
    except (GenerationError, ValueError) as exc:
        error = str(exc)
    except Timeout:
        error = "该索引正在处理其他请求，请稍后重试。"
    except (ChromaError, OSError, RuntimeError, ImportError, sqlite3.Error) as exc:
        error = f"操作失败（{type(exc).__name__}）。请检查数据库目录、模型缓存及依赖。"
    else:
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return code
    logger.error("command=%s status=failed", args.command)
    print(f"错误：{error}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
