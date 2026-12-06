import json

import httpx
import pytest
from openai import OpenAI

from app.config import Settings
from app.generation.answer import SOURCE_FIELDS, build_sources, prompt_source, validate_answer
from app.generation.llm import GenerationError, OpenAICompatibleLLM


def test_context_clipping_records_only_the_sent_excerpt():
    hit = dict.fromkeys(SOURCE_FIELDS) | {
        "title": "SYNTHETIC", "char_start": 8, "char_end": 108,
        "text": '例"\\文\n' * 20,
    }
    sources = build_sources([hit, hit], 380)
    assert len(sources) == 1
    source = sources[0]
    sent = json.dumps([prompt_source(source)], ensure_ascii=False).encode()
    assert 0 < len(source["text"]) < len(hit["text"])
    assert len(sent) <= 380 and hit["text"].startswith(source["text"])
    assert source["char_end"] == 8 + len(source["text"])


def test_inline_reference_must_match_returned_ids():
    raw = json.dumps({
        "answer": "SYNTHETIC [S1] [S3]", "citations": ["S1"],
        "status": "answered", "information_gaps": [], "conflicts": [], "warnings": [],
    })
    with pytest.raises(ValueError, match="引用"):
        validate_answer(raw, {"S1"})


def _client(handler):
    # 全部请求经过本地 MockTransport，不产生网络流量。
    return OpenAI(
        base_url="https://example.test/v1", api_key="synthetic-test-only", max_retries=0,
        http_client=httpx.Client(transport=httpx.MockTransport(handler)),
    )


def test_chat_completions_request_with_real_sdk():
    def handler(request):
        assert request.url.path == "/v1/chat/completions"
        payload = json.loads(request.content)
        assert payload["model"] == "synthetic-model"
        assert [item["role"] for item in payload["messages"]] == ["system", "user"]
        return httpx.Response(200, json={
            "id": "synthetic-completion", "object": "chat.completion", "created": 0,
            "model": "synthetic-model", "choices": [
                {"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": "{}"}},
            ],
        })

    with _client(handler) as client:
        llm = OpenAICompatibleLLM(Settings(_env_file=None, llm_model="synthetic-model"), client)
        assert llm.complete("系统规则", "合成样本") == "{}"


def test_timeout_has_a_safe_actionable_message():
    def handler(request):
        raise httpx.ReadTimeout("synthetic private transport text", request=request)

    with _client(handler) as client:
        llm = OpenAICompatibleLLM(Settings(_env_file=None, llm_model="synthetic-model"), client)
        with pytest.raises(GenerationError, match="LLM_TIMEOUT_SECONDS") as exc:
            llm.complete("系统规则", "合成样本")
        assert "synthetic private transport text" not in str(exc.value)
