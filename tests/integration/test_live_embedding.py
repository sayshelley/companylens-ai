"""可选 CPU/GPU smoke，使用公开 BGE 权重和临时合成资料。"""

import json
import os
import subprocess
import sys

import pytest


@pytest.mark.live
def test_real_embedding_through_cli_in_new_processes(tmp_path):
    path = tmp_path / "synthetic.md"
    path.write_text("# 合成试验\n\nSYNTHETIC FIXTURE。假想产品是实验室光谱传感器。", encoding="utf-8")
    env = os.environ | {
        "DATA_DIR": str(tmp_path / "data"),
        "SQLITE_PATH": "",
        "CHROMA_PATH": "",
        "EMBEDDING_MODEL": "BAAI/bge-m3",
        "EMBEDDING_REVISION": "",
        "LLM_BASE_URL": "",
        "LLM_API_KEY": "",
        "LLM_MODEL": "",
        "PYTHONUTF8": "1",
    }

    def cli(*args, expected_code=0):
        result = subprocess.run(
            [sys.executable, "-m", "app.cli", *args], env=env, capture_output=True,
            encoding="utf-8", timeout=600,
        )
        assert result.returncode == expected_code, result.stderr + result.stdout
        return json.loads(result.stdout) if expected_code == 0 else result.stderr

    cli("company", "add", "--id", "synthetic_sensor", "--name", "合成试验企业")
    company = ("--company", "synthetic_sensor")
    doc = cli("ingest", *company, "--file", str(path), "--source-type", "unknown", "--title", "合成资料")
    question = ("--question", "产品是什么？")
    retrieved = cli("retrieve", *company, *question)
    assert retrieved["status"] == "ok"
    assert retrieved["hits"][0]["document_id"] == doc["document_id"]
    assert "光谱传感器" in retrieved["hits"][0]["text"]
    assert "LLM_API_KEY" in cli("ask", *company, *question, expected_code=1)
