"""兼容 Chat Completions 的薄客户端，按需校验配置并限制超时与重试。"""

from functools import cached_property
from typing import Protocol

from openai import APIError, APITimeoutError, OpenAI

from app.config import Settings


class GenerationError(RuntimeError):
    pass


class LLM(Protocol):
    def complete(self, system: str, user: str) -> str: ...


class OpenAICompatibleLLM:
    def __init__(self, settings: Settings, client: OpenAI | None = None):
        self.settings = settings
        self.client_override = client

    @cached_property
    def client(self) -> OpenAI:
        if self.client_override is not None:
            return self.client_override
        settings = self.settings
        if not (settings.llm_base_url and settings.llm_api_key.get_secret_value().strip()
                and settings.llm_model.strip()):
            raise GenerationError("请在 .env 或环境变量填写 LLM_BASE_URL、LLM_API_KEY、LLM_MODEL。")
        return OpenAI(
            base_url=str(settings.llm_base_url),
            api_key=settings.llm_api_key.get_secret_value(),
            timeout=settings.llm_timeout_seconds,
            max_retries=1,
        )

    def complete(self, system: str, user: str) -> str:
        try:
            response = self.client.chat.completions.create(
                model=self.settings.llm_model,
                temperature=self.settings.llm_temperature,
                messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
            )
        except APITimeoutError:
            raise GenerationError("LLM 请求超时，请重试或调整 LLM_TIMEOUT_SECONDS。") from None
        except APIError as exc:
            raise GenerationError(f"LLM 请求失败（{type(exc).__name__}）。请检查服务地址、模型、凭据和额度。") from None
        return (response.choices[0].message.content or "") if response.choices else ""
