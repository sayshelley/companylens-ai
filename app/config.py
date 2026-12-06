"""读取 .env 和环境变量，统一校验导入、检索与生成的默认参数。"""

from pathlib import Path
from typing import Annotated, Literal

from pydantic import BeforeValidator, Field, HttpUrl, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

OptionalPath = Annotated[Path | None, BeforeValidator(lambda value: value or None)]
OptionalURL = Annotated[HttpUrl | None, BeforeValidator(lambda value: value or None)]
DEFAULT_EMBEDDING_MODEL = "BAAI/bge-m3"
DEFAULT_EMBEDDING_REVISION = "5617a9f61b028005a4858fdac845db406aefb181"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore", hide_input_in_errors=True
    )

    app_env: str = "development"
    data_dir: Path = Path("data")
    sqlite_path: OptionalPath = None
    chroma_path: OptionalPath = None
    embedding_model: str = Field(default=DEFAULT_EMBEDDING_MODEL, min_length=1)
    embedding_revision: str = ""
    embedding_device: str = "cpu"
    embedding_batch_size: int = Field(default=8, gt=0)
    chunk_size: int = Field(default=800, gt=0)
    chunk_overlap: int = Field(default=120, ge=0)
    max_file_mb: int = Field(default=50, gt=0)
    top_k: int = Field(default=5, gt=0)
    retrieval_mode: Literal["dense"] = "dense"
    llm_base_url: OptionalURL = None
    llm_api_key: SecretStr = SecretStr("")
    llm_model: str = ""
    llm_temperature: float = Field(default=0.1, ge=0, le=2)
    llm_timeout_seconds: float = Field(default=60, gt=0)
    max_context_tokens: int = Field(default=6000, gt=0)

    @model_validator(mode="after")
    def validate_pipeline(self) -> "Settings":
        if self.chunk_overlap >= self.chunk_size:
            raise ValueError("CHUNK_OVERLAP 必须小于 CHUNK_SIZE。")
        if self.embedding_model == DEFAULT_EMBEDDING_MODEL and not self.embedding_revision:
            self.embedding_revision = DEFAULT_EMBEDDING_REVISION
        if self.sqlite_path is None:
            self.sqlite_path = self.data_dir / "companylens.db"
        if self.chroma_path is None:
            self.chroma_path = self.data_dir / "chroma"
        return self
