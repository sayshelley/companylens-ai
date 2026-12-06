# CompanyLens AI

CompanyLens AI 帮助求职者从本地企业资料中检索证据，并生成可回查原文的中文回答。适合个人学习与求职调研。当前采用单用户本地 CLI，专业尽调、投资决策和企业征信用途超出项目范围。

## Phase 1 功能

- 登记多家企业，逐份导入 PDF、TXT、Markdown、HTML，保留原文、来源、日期、状态、PDF 页码或章节标题。
- 用 BGE-M3 生成向量，按企业和已选字段筛选，在 Chroma 中做 cosine 检索。可单独检索、重建索引和确认删除资料。
- 通过用户配置的 OpenAI-compatible 服务生成答复。引用 ID 由程序分配并核对，答复附实际引用的原文摘录。空知识库和筛选无结果时直接返回证据不足。

~~~mermaid
flowchart LR
    A[本地文件] --> B[解析与切分]
    A --> C[原文目录]
    B --> D[(SQLite 状态与片段)]
    B --> E[BGE-M3]
    E --> F[(Chroma 向量)]
    G[问题] --> H[Dense 检索]
    D -->|限定候选| H
    F --> H
    H --> I[证据组装与 LLM 生成]
    I --> J[引用校验与答复]
~~~

## Windows PowerShell 安装

实测环境为 Windows x64、Python 3.13.7、PyTorch 2.8.0 CPU。依赖声明支持 Python 3.11–3.13。

~~~powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -c requirements-win-py313.lock -e ".[test]"
Copy-Item .env.example .env
.\.venv\Scripts\python.exe -m app.cli --help
~~~

Linux/macOS 或其他 Python 版本可用对应解释器建立虚拟环境，再执行 `python -m pip install -e ".[test]"` 按平台解析依赖。Windows 锁定文件记录这次测试使用的运行和测试依赖。

首次导入或检索会加载 `BAAI/bge-m3`，缺少缓存时从 Hugging Face 下载。默认固定到官方模型提交 `5617a9f61b028005a4858fdac845db406aefb181`。单个主权重文件约 2.27 GB，实际缓存可能包含多个格式。运行前可用 `$env:HF_HOME = Join-Path (Get-Location) ".hf-cache"` 将缓存放到项目内。离线环境可预先准备模型，设置 `EMBEDDING_MODEL` 为本地模型目录。

默认 `EMBEDDING_DEVICE=cpu`。有 CUDA 版 PyTorch 和 NVIDIA 驱动时，用 `python -c "import torch; print(torch.cuda.is_available())"` 检查，确认后可设为 `cuda`。CPU 内存紧张时可缩小 `EMBEDDING_BATCH_SIZE`。模型、版本或切分参数变化后，应对受影响的企业运行 `rebuild-index`。本地模型目录里的权重发生变化时，一并更新 `EMBEDDING_REVISION`。

## 配置

环境变量优先于 `.env`。相对路径基于启动 CLI 时的工作目录。

| 变量 | 默认值或用途 |
|---|---|
| `DATA_DIR` | `./data`，原文在 `raw/<company_id>/` |
| `SQLITE_PATH`、`CHROMA_PATH` | 留空时使用 `DATA_DIR` 下的 `companylens.db` 和 `chroma` |
| `EMBEDDING_MODEL`、`EMBEDDING_REVISION`、`EMBEDDING_DEVICE` | 模型、版本、设备 |
| `EMBEDDING_BATCH_SIZE` | `8`，导入与重建的批大小 |
| `CHUNK_SIZE`、`CHUNK_OVERLAP` | `800` 和 `120`，单位为 Unicode 字符 |
| `MAX_FILE_MB`、`TOP_K` | 单文件上限 `50` MiB，默认返回 `5` 个候选 |
| `LLM_BASE_URL`、`LLM_API_KEY`、`LLM_MODEL` | 填写兼容 API 基地址、密钥、模型名。导入和检索可留空 |
| `LLM_TEMPERATURE`、`LLM_TIMEOUT_SECONDS` | `0.1`、`60` 秒 |
| `MAX_CONTEXT_TOKENS` | `6000`，以证据列表 JSON 的 UTF-8 字节数保守估算跨模型预算 |

兼容服务需要支持 Chat Completions。`LLM_BASE_URL` 使用服务商文档给出的基地址，SDK 会拼接 `/chat/completions`。密钥存于本机 `.env` 或环境变量。

## 导入并查询真实资料

将自己取得的真实资料放到 `input/`。命令中的文件名与标题需替换为实际值。正式披露可从巨潮资讯网或深交所获取，公司业务和招聘资料可从合法公开的官网渠道保存。

~~~powershell
$python = ".\.venv\Scripts\python.exe"
& $python -m app.cli company add --id ruijie_301165 --name "锐捷网络股份有限公司" --ticker 301165 --exchange SZSE
& $python -m app.cli company list
& $python -m app.cli ingest --company ruijie_301165 --file ".\input\<实际文件名>.pdf" --source-type official_disclosure --title "<实际标题>"
& $python -m app.cli documents --company ruijie_301165
& $python -m app.cli retrieve --company ruijie_301165 --question "主要业务有哪些？" --source-type official_disclosure --top-k 5
& $python -m app.cli ask --company ruijie_301165 --question "主要业务有哪些？" --debug
~~~

每份资料执行一次 `ingest`。可用 `--source-url`、`--source-platform`、`--published-at YYYY-MM-DD`、`--reporting-period`、`--position`、`--location` 提供已知元数据。`retrieve` 和 `ask` 都能按来源类型、日期区间、岗位和地点筛选。启用日期、岗位或地点过滤时会排除相应字段缺失的资料。去重以企业和文件 SHA-256 为依据，重复导入已索引文件时沿用原登记信息。查看 `python -m app.cli ingest --help` 可了解完整参数。`examples/manifest.example.jsonl` 展示后续清单格式，当前导入使用逐文件命令。

命令结果为 JSON，运行日志写到 stderr。`retrieve` 返回候选原文、排名、cosine 距离与 `similarity = 1 - distance`。`ask --debug` 额外返回候选、入选证据编号和用时，答复的 `sources` 含实际引用的原文摘录。

### 重试、删除与故障排查

- 查看 `documents` 的 `status` 和 `error_message`。修正模型、依赖或数据目录后，用同一文件再次执行 `ingest`。
- `python -m app.cli rebuild-index --company ruijie_301165` 逐份重建。切分配置相同时可复用 SQLite 片段，切分配置变化时重新解析原文。索引按版本分集合，换模型后的旧向量可能继续占用磁盘。
- `python -m app.cli delete-document --document <文档ID> --yes` 确认移除原文、SQLite 片段和各版本向量。保留 `deleted` 状态记录。清理中断后可重复执行。
- 扫描 PDF 需要先添加可搜索的文字层。混合 PDF 会提示缺少文本的页码。文本文件请保存为 UTF-8，PDF 复杂表格请对照原页核实。
- 检索结果为 `no_match` 时检查筛选条件，`empty_knowledge_base` 时检查文档索引状态。模型或索引目录异常时 CLI 返回错误，`rebuild-index` 可修复丢失的向量。
- 密钥缺失时仍可运行 `retrieve`。接口超时可检查服务连通性或调整 `LLM_TIMEOUT_SECONDS`。连续两次输出校验失败时，可直接核对检索证据。

## 测试与评估

~~~powershell
.\.venv\Scripts\python.exe -m pytest
# 可选，首次运行可能下载模型。已缓存时可设置 HF_HUB_OFFLINE=1。
$env:HF_HOME = Join-Path (Get-Location) ".hf-cache"
.\.venv\Scripts\python.exe -m pytest -m live
~~~

默认测试使用临时目录、合成文档、确定性 embedding 和本地假 LLM，验证解析、持久化、企业隔离、重试和引用规则。可选测试通过独立 CLI 进程用真实 BGE 导入、重启检索并检查缺密钥提示。实测记录见 [开发日志](docs/DEVELOPMENT_LOG.md)。

真实回答质量需在导入真实资料后单独验收。可人工记录 10–20 个问题的证据页码和可回答性，用 `retrieve` 检查 Recall@5，再检查答复引用是否支持结论，以及资料不足时是否拒答。代码校验引用结构和归属，语义支撑度需要核对原文。

真实问答会把问题和入选证据发给你配置的外部服务。含私密资料时请只做本地检索。勿提交 `.env`、数据库、私有文件或未授权原文，公开展示使用可合法分享的资料或短摘录。

## 代码与路线

| 路径 | 职责 |
|---|---|
| `app/cli.py`、`app/config.py`、`app/schemas.py` | CLI、环境配置、元数据模型 |
| `app/ingestion/` | 导入状态、原文保存、解析、切分、删除和重建 |
| `app/storage/`、`app/retrieval/` | SQLite、Chroma、BGE 编码与 dense 检索 |
| `app/generation/`、`app/services/rag_service.py` | 证据预算、提示词、兼容服务与引用校验 |
| `tests/`、`docs/` | 测试、需求基线、实施计划及开发日志 |

当前路线截至 Phase 1。后续依次是混合检索与评估、API 和 Web 界面、受控联网采集、尽调报告与比较、可选的多步 RAG。参阅 [实施计划](docs/IMPLEMENTATION_PLAN.md) 与 [项目设计基线](docs/PROJECT_SPEC.md)。
