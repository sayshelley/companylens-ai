from pathlib import Path

import pytest
from pydantic import ValidationError

from app.config import Settings


def test_default_paths_follow_data_dir():
    settings = Settings(_env_file=None, data_dir=Path("synthetic-test-store"))
    assert settings.sqlite_path == settings.data_dir / "companylens.db"
    assert settings.chroma_path == settings.data_dir / "chroma"
    assert settings.embedding_model == "BAAI/bge-m3"


def test_environment_overrides_dotenv(tmp_path, monkeypatch):
    dotenv = tmp_path / ".env"
    dotenv.write_text("TOP_K=7\nLLM_BASE_URL=\nSQLITE_PATH=\n", encoding="utf-8")
    monkeypatch.setenv("TOP_K", "3")
    settings = Settings(_env_file=dotenv)
    assert settings.top_k == 3
    assert settings.llm_base_url is None
    assert settings.sqlite_path == settings.data_dir / "companylens.db"


def test_overlap_must_be_smaller_than_chunk():
    with pytest.raises(ValidationError, match="CHUNK_OVERLAP"):
        Settings(_env_file=None, chunk_size=100, chunk_overlap=100)
