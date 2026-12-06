"""延迟加载 SentenceTransformer，问题与文档使用同一个归一化向量空间。"""

from functools import cached_property
from pathlib import Path
from typing import Protocol

from app.config import DEFAULT_EMBEDDING_MODEL, Settings

BGE_FILES = (
    "config.json", "config_sentence_transformers.json", "modules.json",
    "pytorch_model.bin", "sentence_bert_config.json", "sentencepiece.bpe.model",
    "special_tokens_map.json", "tokenizer_config.json", "tokenizer.json", "1_Pooling/config.json",
)


class Embedder(Protocol):
    @property
    def identity(self) -> str: ...

    def embed_texts(self, texts: list[str]) -> list[list[float]]: ...


class SentenceEmbedder:
    def __init__(self, settings: Settings):
        self.settings = settings

    @property
    def identity(self) -> str:
        settings = self.settings
        return f"sentence-transformers-5.1.2:{settings.embedding_model}@{settings.embedding_revision}:unit"

    @cached_property
    def model(self):
        from huggingface_hub import snapshot_download, try_to_load_from_cache
        from sentence_transformers import SentenceTransformer

        model = self.settings.embedding_model
        revision = self.settings.embedding_revision or None
        if model == DEFAULT_EMBEDDING_MODEL:
            # 通过本地快照加载，避免 Transformers 使用已缓存分词器时仍触发模型信息查询。
            weight = try_to_load_from_cache(model, "pytorch_model.bin", revision=revision)
            if isinstance(weight, str) and all((Path(weight).parent / name).is_file() for name in BGE_FILES):
                model = str(Path(weight).parent)
            else:
                model = snapshot_download(model, revision=revision, allow_patterns=BGE_FILES)
            revision = None
        return SentenceTransformer(
            model,
            device=self.settings.embedding_device,
            revision=revision,
            trust_remote_code=False,
        )

    def embed_texts(self, texts: list[str]) -> list[list[float]]:
        return self.model.encode(
            texts, batch_size=self.settings.embedding_batch_size,
            normalize_embeddings=True, show_progress_bar=False,
        ).tolist()
