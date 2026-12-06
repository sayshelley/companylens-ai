# CompanyLens AI 开发日志

## Phase 0 · 2026-11-30

- 交付 Git 初始化、环境变量读取、请求 ID 日志、依赖声明、配置测试和项目文档。`docs/PROJECT_SPEC.md` 与用户提供的 PRD SHA-256 一致。
- 初始工作区为空。机器默认 Python 3.14.0，另有 Python 3.13.7 与 Conda 环境。实测使用 Python 3.13.7 x64，虚拟环境在 `.venv`。Git 仓库主分支为 `main`。
- 改动 `.gitignore`、`.env.example`、`pyproject.toml`、`app/config.py`、`app/logging_config.py`、`tests/unit/test_config.py`、`README.md` 和 `docs/`。
- `Settings()` 读取进程环境和 `.env`，校验 overlap、文件大小等配置，并由数据目录推导数据库路径。CLI 通过 `configure_logging()` 将业务日志写入 stderr。
- 运行 `python -m pytest --basetemp .test-tmp/phase0-verified`，3 个配置测试通过。最初默认 PyPI 访问受限，Windows 私有临时目录也触发沙箱权限错误。依赖安装和测试经授权在沙箱外执行。
- Phase 0 的基础测试通过后开始 Phase 1。

## Phase 1 · 2026-11-30

### 实现及调用关系

| 模块 | 关键函数与数据流 | 需要关注的情况 |
|---|---|---|
| 企业与文档 | `SQLiteStore.add_company()` 登记企业。`register_document()` 建立导入记录，`replace_chunks()` 在同一 SQLite 事务写入片段及解析状态 | 缺失元数据保存 NULL，按企业与原始文件 SHA-256 去重 |
| 解析与切分 | `parse_document()` 输入文件路径，输出文本页或章节和警告。`split_sections()` 优先选择段落边界，输出稳定 ID、片段原文、页码或标题和 Unicode 偏移 | 偏移基于清洗后的单页或章节，可对照原文件验证语义。扫描 PDF 需要 OCR |
| 向量与状态 | `ingest_document()` 保存原文，调用解析和切分，再由 `_write_vectors()` 批量编码并写 Chroma。写完才把 SQLite 状态发布为 `indexed` | 部分写入时仍保留失败状态和已解析片段。相同输入重试复用稳定 ID |
| Dense 检索 | `DenseRetriever.retrieve()` 先根据企业、已索引状态和过滤条件得到候选文档。问题使用同一个模型编码，Chroma 在候选范围内排序，最后查回 SQLite 证据 | 距离越小越接近。无知识库、无过滤结果和检索异常分别处理 |
| 问答 | `RAGService.ask()` 编排检索、`build_sources()` 证据分配、`complete()` 生成与 `validate_answer()` 校验。空证据直接拒答，结构或引用不合规时重试一次 | 资料和系统规则以不同消息传递。引用归属与结构可自动校验，事实是否受到证据支持需要独立评估 |
| 维护 | `rebuild_index()` 从 SQLite 片段或原文重建。`delete_document()` 先撤下文档再清理向量和文件。CLI 通过本地文件锁协调同一索引目录的操作 | 切分配置变化时需要原文。旧版本向量可能占用额外空间 |

### 改动文件

- `app/schemas.py`、`app/cli.py`、`app/ingestion/`、`app/retrieval/`、`app/storage/`、`app/generation/`、`app/services/`。
- `tests/unit/`、`tests/integration/`、`tests/fixtures/embedding.py`、`examples/manifest.example.jsonl`、`requirements-win-py313.lock`。
- `.env.example`、`pyproject.toml`、`README.md`、实施计划及本日志。

### 验证步骤

~~~powershell
.\.venv\Scripts\python.exe -m pip check
.\.venv\Scripts\python.exe -m pytest
$env:HF_HOME = Join-Path (Get-Location) ".hf-cache"
$env:HF_HUB_OFFLINE = "1"
.\.venv\Scripts\python.exe -m pytest -o "addopts="
~~~

首轮 17 个测试通过，覆盖实际 PDF 解析、跨进程持久化、跨公司隔离、重复导入、错引用、空证据、失败重试、删除和重建。官方 BGE-M3 在 CPU 上实测输出 1024 维。加入真实模型 CLI 测试后发现 Transformers 在离线模式下仍尝试为分词器查询模型信息，随后改为从固定版本的本地快照加载。

修复后完整测试 22 项全部通过（31.99 秒）。其中真实 BGE-M3 测试在离线模式下跨进程运行 CLI，完成企业登记、Markdown 导入、重启检索，并验证缺少 LLM 配置时的提示。默认测试 21 项通过（4.75 秒），按配置跳过真实模型测试。锁定依赖的安装预检和 `pip check` 通过。

OpenAI SDK 请求格式与超时由本地 `httpx.MockTransport` 验证。工作环境未设置真实 LLM 凭据，仓库未导入锐捷网络真实文件，真实远程生成、真实企业资料的检索与问答质量均待验收。CUDA 环境也未验证。

模型编码、向量查询和聊天接口的官方资料见 [BGE-M3 固定版本](https://huggingface.co/BAAI/bge-m3/tree/5617a9f61b028005a4858fdac845db406aefb181)、[SentenceTransformer 编码](https://sbert.net/docs/package_reference/sentence_transformer/model.html)、[Chroma 查询与筛选](https://docs.trychroma.com/docs/querying-collections/query-and-get) 和 [OpenAI Python SDK](https://github.com/openai/openai-python/tree/v2.15.0)。

### 已知限制与下一阶段

PDF 使用文本层抽取，复杂表格需要人工对照。证据预算用 UTF-8 字节保守估计，可能留有较多上下文余量。实际相关性、引用支撑度及无关证据条件下的拒答率需要人工标注的数据集。

后续 Phase 2 计划实现 BM25、RRF、Reranker 和离线检索评估。本次开发止于 Phase 1。
