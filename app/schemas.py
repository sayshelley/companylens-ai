"""企业、导入元数据和问答的输入输出类型。"""

from dataclasses import dataclass
from datetime import date
from typing import Annotated, Literal

from pydantic import AnyHttpUrl, BaseModel, ConfigDict, Field, StringConstraints

CompanyID = Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9_-]{0,63}$")]
NonBlank = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
SourceType = Literal[
    "official_disclosure", "company_official", "third_party_report",
    "news", "job_posting", "employee_review", "unknown",
]
SOURCE_TYPES = (
    "official_disclosure", "company_official", "third_party_report",
    "news", "job_posting", "employee_review", "unknown",
)


class Company(BaseModel):
    company_id: CompanyID
    legal_name: NonBlank
    aliases: list[NonBlank] = Field(default_factory=list)
    ticker: NonBlank | None = None
    exchange: NonBlank | None = None
    country: NonBlank | None = None


class DocumentMetadata(BaseModel):
    company_id: CompanyID
    title: NonBlank
    source_type: SourceType
    source_platform: NonBlank | None = None
    source_url: AnyHttpUrl | None = None
    canonical_url: AnyHttpUrl | None = None
    published_at: date | None = None
    reporting_period: NonBlank | None = None
    category: NonBlank | None = None
    department: NonBlank | None = None
    position: NonBlank | None = None
    location: NonBlank | None = None
    verification_status: Literal["unverified", "verified"] = "unverified"


class RetrievalFilters(BaseModel):
    source_types: list[SourceType] = Field(default_factory=list)
    published_from: date | None = None
    published_to: date | None = None
    position: NonBlank | None = None
    location: NonBlank | None = None


@dataclass(frozen=True)
class ParsedSection:
    text: str
    page_number: int | None = None
    section_title: str | None = None


@dataclass(frozen=True)
class Chunk:
    chunk_id: str
    document_id: str
    chunk_index: int
    text: str
    char_start: int
    char_end: int
    page_number: int | None
    section_title: str | None
    text_hash: str
    index_version: str


@dataclass(frozen=True)
class IngestionResult:
    document_id: str
    status: Literal["indexed", "failed"]
    chunk_count: int = 0
    duplicate: bool = False
    warnings: tuple[str, ...] = ()
    error_message: str | None = None


class AnswerDraft(BaseModel):
    """LLM 只能返回答案与引用编号，来源详情由程序根据检索结果填充。"""

    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    answer: NonBlank
    status: Literal["answered", "partial", "insufficient_evidence"]
    citations: list[str]
    information_gaps: list[str]
    conflicts: list[str]
    warnings: list[str]
