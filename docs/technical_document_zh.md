# SurveyScout 完整技术文档与答辩手册

> 代码基线：`milestone2`，提交 `d7ed2d458956e0b0e10ee545dde2c113b047c43f`。编写日期：2026-10-24。本文以该提交的源码、配置、测试和仓库内证据为依据；模型名称是仓库配置值，不代表对供应商当前产品能力的外部核验。
>
> 配套材料：[100 个技术问答](technical_qa_zh.md)、[本次验证日志](evidence/technical_document_verification_20261024.txt)、[原始架构说明](architecture.md)、[部署步骤](../setup.md)。阅读源码链接可定位实现，运行结果须结合数据版本与执行日期理解。

## 阅读导航

| 内容 | 章节 |
|---|---|
| 项目定位、目录、架构、数据结构 | [1](#s1) · [2](#s2) · [3](#s3) · [4](#s4) |
| 采集、处理、分块、向量、图、检索 | [5](#s5) · [6](#s6) · [7](#s7) · [8](#s8) · [9](#s9) |
| MCP 工具、HTTP API | [10](#s10) · [11](#s11) |
| 综述状态机、相关性、预算、记忆、模型 | [12](#s12) · [13](#s13) · [14](#s14) · [15](#s15) · [16](#s16) |
| 前端、Docker、环境变量、运行命令 | [17](#s17) · [18](#s18) · [19](#s19) · [20](#s20) |
| 版本、备份、测试、证据、边界、扩展 | [21](#s21) · [22](#s22) · [23](#s23) · [24](#s24) · [25](#s25) |
| 答辩速记与术语 | [26](#s26) · [问答手册](technical_qa_zh.md) |

<a id="s1"></a>
## 1. 项目是什么

SurveyScout 是基于版本化 arXiv 文献库的文献综述应用。用户输入研究问题，系统拆分子主题，经 MCP 检索论文，逐个判断论文对子主题的支持程度，复用或生成论文卡片，再根据覆盖情况补充搜索，最后生成带 arXiv 引用的分主题报告。

技术重点是 **review harness**：由代码控制工具访问、执行顺序、覆盖统计、上下文、预算、引用 ID 检查和恢复。项目没有训练自己的基础语言模型；MiniLM 用于嵌入，DeepSeek/Gemini/OpenAI 用于结构化生成，Jev 或 LLM 用于相关性判断。默认可在无生成模型 key 的模式下运行。

可用于答辩的简短英文介绍：

> SurveyScout is a coverage-tracked literature-review harness over a versioned arXiv library. It combines semantic, lexical and graph retrieval through MCP, screens paper-topic pairs, reuses structured paper cards, and produces reports with citation-ID checks. The workflow owns budgets, checkpoints and scoped project memory.

必须准确表达的能力边界：

- 当前主要证据是 **标题、摘要、元数据、卡片和引用关系**；`read_paper` 返回完整库条目，不是论文 PDF 全文。
- coverage 是每个子主题纳入的论文数，不是已知全集上的召回率，也不是完成百分比。
- 引用检查保证识别出的引用 ID 属于当前章节允许的论文集合；没有实现逐项主张的事实蕴含验证。
- “offline” 指不调用云端生成模型；首次构建、下载 MiniLM、采集 arXiv/Semantic Scholar 仍需要网络。
- DVC/GCS 已配置；当前 Git 没有提交数据 `.dvc` 指针，不能据此声称云端数据已上传。

<a id="s2"></a>
## 2. 仓库结构与实现状态

```text
AC215_SurveyScout/
├── README.md / setup.md              项目介绍、PowerShell 部署说明
├── docker-compose.yml               7 个默认服务 + 2 个 tools 服务
├── Dockerfile.checks                仓库级检查镜像
├── Makefile                         启动、数据流水线、测试、lint 统一入口
├── pyproject.toml / uv.lock          根项目开发和质量工具
├── .env.example                     环境变量模板，无实际凭据
├── .dvc/ / .dvcignore                DVC 配置
├── tests/test_repository.py          跨服务配置一致性测试
├── scripts/
│   ├── retrieval_example.py          生成检索证据文档
│   └── enable-docker-wsl.ps1         Windows 可选功能辅助脚本
├── src/
│   ├── common/                      共享 Python 包，无独立 Compose 服务
│   ├── data-collector/              采集批处理
│   ├── data-processor/              文献库、索引和图批处理
│   ├── mcp-service/                 文献库 MCP 工具
│   ├── api-service/                 FastAPI、综述状态机、持久化记忆
│   ├── frontend-app/                Next.js / React 前端
│   ├── data-versioning/             DVC 工具容器
│   ├── model-training/              README 占位
│   ├── ml-workflow/                 README 占位
│   ├── model-deploy/                README 占位
│   └── deployment/                  README 占位
├── data/                            本机生成数据，Git 主要只跟踪 README
└── docs/                            设计、环境、图/记忆说明、历史运行证据、图片
```

| 部分 | 当前已实现 | 不能当作已实现的内容 |
|---|---|---|
| 数据工程 | arXiv API、Kaggle 本地快照读取、S2 引用、manifest、缓存 | 自动下载 Kaggle 全量数据、持续采集调度 |
| 检索 | MiniLM 等 embedder、Chroma、BM25、RRF、元数据过滤、图扩展 | 已训练 reranker、生产规模性能验证 |
| 应用 | MCP、HTTP API、综述、记忆、断点恢复、前端导出 | 身份认证、多租户权限、独立任务队列 |
| Docker | 多阶段镜像、Compose 依赖/健康检查、开发脚本 | 已部署的 Kubernetes 集群 |
| 云和 MLOps | DVC GCS remote 配置、可选 Vertex embedding | 已完成的 Vertex Pipeline、W&B 实验、Pulumi、CI/CD |
| 评估 | 自动化测试、检索和真实模型的历史 smoke 证据 | 完成的 gold-set 基准、显著优于 baseline 的结论 |

`model-training/README.md` 描述的 logistic regression、Vertex AI、W&B，以及其他占位目录里的 Cloud Run/GKE/Pulumi 都是计划。目录存在不等于对应代码存在。

<a id="s3"></a>
## 3. 系统架构与端到端数据流

```mermaid
flowchart LR
    AR[arXiv API / Kaggle 文件] --> C[data-collector]
    S2[Semantic Scholar] --> C
    C --> RAW[(data/raw)]
    RAW --> P[data-processor]
    P --> LIB[(Markdown 文献库 / cards)]
    P --> FILES[(chunks / embeddings / manifests)]
    P --> PG[(PostgreSQL 文献与图)]
    P --> CH[(Chroma 向量)]
    LIB --> M[mcp-service]
    PG --> M
    CH --> M
    B[浏览器 Next.js] -->|HTTP| A[api-service]
    A -->|MCP Streamable HTTP| M
    A --> LLM[DeepSeek / Gemini / OpenAI]
    A --> J[Jev 可选]
    A --> MEM[(PostgreSQL 任务 / 记忆 / 证据)]
    X[其他 MCP 客户端 / baseline] --> M
```

两条链路：

1. **离线准备链路**：采集 → 原始快照 → Markdown 和卡片 → SQL 文献索引 → chunks → embeddings → Chroma → 概念图。这里“离线”是批处理形态，采集和部分模型仍可能联网。
2. **在线综述链路**：前端 → API → MCP 工具 → 检索和筛选 → 卡片 → 覆盖驱动补搜 → 分主题综合 → 引用 ID 检查 → 报告。

API 对文献库的检索和读取统一经过 MCP，不直接查询文献表或 Chroma；API 自己用 SQLAlchemy 管理任务和记忆。两类表在 Compose 中使用同一个 PostgreSQL 实例，但属于独立 schema 定义和生命周期。

“两个 agent system”是逻辑设计：processor 准备可复用文献库，review harness 执行问题驱动研究。实际主流程是确定状态机加可替换模型，并不存在多个自主代理进程互相自由对话的实现。

<a id="s4"></a>
## 4. 共享数据契约与数据库

源码：[records.py](../src/common/surveyscout_common/records.py)、[manifest.py](../src/common/surveyscout_common/manifest.py)、[library_schema.py](../src/common/surveyscout_common/library_schema.py)。

### 4.1 Python 数据对象

| 对象 | 主要字段 | 用途 |
|---|---|---|
| `PaperRecord` | arxiv_id、title、abstract、authors、categories、primary_category、published、updated、doi、journal_ref、comment、source | 两种论文来源统一记录 |
| `CitationEdge` | citing_arxiv_id、cited_arxiv_id、cited_s2_id、cited_title | 从库内论文指向外部或库内论文 |
| `PaperCard` | arxiv_id、contribution、method、setting、key_result、limitation、generated_by | 预处理阶段固定结构摘要 |
| `Manifest` | kind、version_id、created_at、inputs、params、counts、files | 数据血缘和阶段复用 |
| `Paper` | 检索片段、similarity、found_by、subtopic_id、图 provenance | 综述阶段候选 |
| `Card` | 论文卡片字段、subtopic_ids、relevance、evidence_refs、source_kind、verification_status | 综述纳入论文账本 |
| `RunState` | config、phase、pending、decisions、cards、sections、budget、events、completed_steps 等 | 可恢复执行状态 |

`normalize_arxiv_id()` 去掉 arXiv 前缀、abs/pdf URL、`.pdf` 和 `v2` 等版本后缀。例如 `arXiv:2401.01234v2` → `2401.01234`。旧式 `hep-th/9901001` 的文件名变为 `hep-th_9901001.md`。标题和摘要压缩连续空白。

`year` 来自 **首次发表日期 `published`**，不是 arXiv ID 前四位，也不是最新更新日期。`text_for_embedding()` 仅返回 `title + "\n\n" + abstract`，不会把生成的卡片混进向量输入。

### 4.2 文献和图：11 张 SQL 表

| 表 | 主键/核心关系 | 保存内容 |
|---|---|---|
| `papers` | arxiv_id | 标题、摘要、年份、主分类、文件名、source_version |
| `authors` | author_id；name 唯一 | 按名字建立作者节点，不做真实身份消歧 |
| `paper_authors` | arxiv_id + author_id | 作者顺序 position |
| `paper_categories` | arxiv_id + category | 所有分类，不只有主分类 |
| `citations` | citation_id | 有方向的原始引用，cited 可不在库内 |
| `cards` | arxiv_id | 卡片 JSON、生成者 |
| `concepts` | concept_id；name 唯一 | 概念、document_frequency、idf |
| `paper_concepts` | arxiv_id + concept_id | 该论文有多少个 chunk 提及概念 |
| `paper_edges` | source + target + relation | concepts/citation 图边、权重和共享概念 |
| `communities` | community_id | 社区大小、标签、典型概念 |
| `paper_communities` | arxiv_id | 所属社区；单篇孤立点可能无社区 |

上表为 6 张文献表加 5 张图表。年份、分类、引用端点、concept link、社区关联等设有相应索引。

`citations.cited_arxiv_id` 没有指向 `papers` 的外键，因为引用目标可以在库外；`paper_edges` 两端则都要求库内论文。SQLAlchemy Core 使同一表定义可用于 PostgreSQL 和 SQLite 测试。

### 4.3 研究任务和记忆：4 张独立表

源码：[storage.py](../src/api-service/api/storage.py)。

| 表 | 内容 |
|---|---|
| `review_runs` | id、完整 state JSON、owner、lease、created |
| `review_artifacts` | 已完成操作结果、工具返回、上下文 bundle |
| `project_memories` | project 索引和 Memory JSON |
| `review_sources` | 证据 ID、论文 ID、原始文本与 provenance |

processor 的 `ALL_TABLES` 只包含文献/图表，因此重建文献索引不会删除这四张研究状态表。**但 PostgreSQL named volume 被删除仍会丢失研究任务和记忆。**

<a id="s5"></a>
## 5. 数据采集

源码：[collector/cli.py](../src/data-collector/collector/cli.py)、[arxiv_api.py](../src/data-collector/collector/arxiv_api.py)、[semantic_scholar.py](../src/data-collector/collector/semantic_scholar.py)、[kaggle_snapshot.py](../src/data-collector/collector/kaggle_snapshot.py)、[snapshots.py](../src/data-collector/collector/snapshots.py)。

### 5.1 arXiv API

- endpoint：代码固定为 `https://export.arxiv.org/api/query`；返回 Atom XML，以 `defusedxml` 解析。
- 默认条件：分类 `cs.CL OR cs.LG`，首次提交日 2024-01-01 至 2024-12-31，上限 500 篇。
- 查询日期拼成 `submittedDate:[YYYYMMDD0000 TO YYYYMMDD2359]`；默认按 submittedDate 降序，取最新匹配记录，不是随机样本。
- 每页默认 200 条，页间默认暂停 3 秒；每页最多 3 次网络/HTTP 尝试，失败暂停为 `max(delay,1) * 2 * attempt`，这是线性增长式公式。
- 中间空页最多重问两次；达到 max_results 或总数后停止。
- 不下载 PDF，不执行全文解析。

### 5.2 Kaggle 本地快照

`kaggle --input <path>` 逐行读取已下载的 `arxiv-metadata-oai-snapshot.json`，按分类、首版日期和数量过滤。优先 `authors_parsed`，没有时使用原始作者字符串。读取是流式的，但后续去重/排序会在内存保存选出的记录。

缓存参数只记录输入文件 **文件名**，没有自动将输入文件全文 hash 纳入 reusable 判断。替换同名 Kaggle 文件后若需重新采集，应使用 `--force`。

### 5.3 Semantic Scholar 引用

- 使用 `paper/batch`，请求 `ARXIV:<id>` 和 references 的 externalIds/title。
- 默认一批 100 篇、间隔 1.1 秒、最多 6 次尝试；针对 429、500、502、503、504 重试。
- 暂停按 `max(delay,1) * 2**attempt` 增长，考虑整数秒 `Retry-After`，最长 60 秒。
- 仍失败的批次放进 `failed_ids`；写入 `missing.txt` 和 manifest 的 `papers_failed`。下一次仅补失败论文并保留原引用。
- S2 返回 `null` 的“找不到论文”与 HTTP 失败不同；前者跳过，不一定进入 missing 列表。
- `all` 中 S2 总体失败只记录异常，保留 arXiv 快照，流水线可继续。arXiv 核心采集失败则不能凭空构建语料。
- 参考文献总边数、带 arXiv ID 边数、库内引用边数是不同指标。

### 5.4 快照和命令

```text
data/raw/arxiv/<version>/papers.jsonl
data/raw/arxiv/<version>/manifest.json
data/raw/arxiv/LATEST
data/raw/s2/<version>/citations.jsonl
data/raw/s2/<version>/missing.txt      # 存在失败项时
data/raw/s2/<version>/manifest.json
data/raw/s2/LATEST
```

论文按规范化 arxiv_id 去重、排序；重复 ID 保留首先遇到的记录。快照先写 `_incoming`，再移动到带版本名的目录。

CLI 子命令：`arxiv`、`kaggle`、`references`、`all`、`help`。`--data-dir` 属于根 parser 参数，放在子命令前；`--force` 属于采集子命令。相同参数默认复用 **LATEST**，不主动检查上游网站是否有新内容；定期更新需要显式刷新或调度。

<a id="s6"></a>
## 6. 文献库、卡片与 SQL 加载

源码：[processor/cli.py](../src/data-processor/processor/cli.py)、[library.py](../src/data-processor/processor/library.py)、[cards.py](../src/data-processor/processor/cards.py)、[database.py](../src/data-processor/processor/database.py)。

`processor all` 按顺序执行：

```text
build-library → cards → index-db → chunk → embed → load → graph
```

1. `build-library` 解析 arXiv 快照，只使用与该快照匹配的最新 S2 快照；不混用其他语料版本的引用。
2. 保留仍在当前语料内的已生成卡片，输出每篇论文一个 Markdown：元数据、Abstract、Card、库内 cites/cited-by。
3. `cards` 给缺卡片论文补卡，再重新渲染 library 和 manifest。
4. `index-db` 一次事务替换文献表内容；先删依赖表再删主表，插入顺序相反，每批默认 1000 行。
5. SQL 文献重载会清空引用这些论文的图表，末尾 graph 阶段补回。

卡片 provider：

| provider | 行为 | 成本/局限 |
|---|---|---|
| `heuristic` 默认 | 按句子和 cue words 选择 contribution/method/setting/result/limitation | 无生成调用，可能选到不理想的句子 |
| `openai` | Responses API + Pydantic `CardDraft` | 可发生付费请求，仍只依据标题摘要 |
| `none` | 跳过新增卡片 | 综述时可能需要生成或摘取 |

无法从摘要获得的信息填 `Not stated in the abstract.`。`CARD_LIMIT` 限制本次新增/替换数量；模型 writer 可替换 heuristic 卡片，但不会自动刷新所有既有模型卡片。单篇失败被捕获，其余卡片继续。

注意缓存粒度：library 版本基于输入快照及渲染内容；chunk 基于原始 arXiv 快照和分块参数。仅补充引用或改卡片可更新 library，却不需要重算标题摘要的向量。`index-db` 本身仍会重载 SQL；不能把“复用缓存”说成所有步骤完全不执行。

<a id="s7"></a>
## 7. Chunking、Embedding 与 Chroma

源码：[chunking.py](../src/data-processor/processor/chunking.py)、[indexing.py](../src/data-processor/processor/indexing.py)、[embeddings.py](../src/common/surveyscout_common/embeddings.py)。

### 7.1 三种分块

| 方法 | 算法 | 默认/关键参数 |
|---|---|---|
| `char` | 固定字符滑窗，步长 size-overlap | size=1000、overlap=100 |
| `recursive` 默认 | 依次尝试段落、换行、`. `、空格；过长时递归或切字符 | 同上；重叠为近似片段级保留 |
| `semantic` | 相邻句子窗口 embedding 的 cosine distance，高于第 95 百分位处分组 | 每句左右 buffer=1；组过长再 recursive |

`CHUNK_SIZE` 单位是 **字符，不是 token**；必须 `0 <= overlap < size`。semantic 分块本身额外调用 embedding，分界依赖 embedder，因此 embedder 名也进入 chunk 参数。短文本不足三句时回到 recursive。

chunk JSONL 结构：

```json
{
  "id": "2412.20993#0",
  "text": "title followed by abstract text",
  "metadata": {
    "arxiv_id": "2412.20993",
    "title": "...",
    "year": 2024,
    "primary_category": "cs.LG",
    "categories": "cs.LG,cs.CL",
    "chunk_index": 0
  }
}
```

metadata 标题最多 300 字符；未知 year 用 -1、未知主分类用 `unknown`。一篇论文可能多个 chunk；检索时还原成论文级结果。

### 7.2 可替换 embedder

| 配置 | 模型/方法 | 维度 | batch | 依赖 |
|---|---|---:|---:|---|
| `minilm` 默认 | all-MiniLM-L6-v2，Chroma ONNX 实现 | 384 | 64 | 首次下载模型，CPU 可运行 |
| `openai` | text-embedding-3-small | 1536 | 256 | OPENAI_API_KEY |
| `vertex` | gemini-embedding-001 | 256 | 100 | GCP project、服务账号 |
| `hashing` | lower-case 单词的带符号 BLAKE2b feature hashing | 256 默认 | 本地 | 测试/无模型演示，只有词面相似 |

文档与 query 都从同一共享 factory 构建模型。MCP 读取 index manifest 的 embedder，而不是随意沿用 shell 的 `EMBEDDER`；打开 collection 时检查其 embedder metadata，不匹配则拒绝。

### 7.3 向量文件与索引

```text
processed/chunks-<method>.jsonl
processed/chunks-<method>.json                       # stage manifest
processed/embeddings-<method>-<embedder>.jsonl
processed/embeddings-<method>-<embedder>.json          # stage manifest
processed/index.json
```

collection 名形如 `papers-recursive-minilm`，cosine 空间，metadata 记录 embedder、dimension、chunk_method、library_version。load 每批最多 500 个 chunks。

复用检查包括 embedding 版本、collection 是否存在、chunk 数是否符合预期。引用/卡片变化但向量没变时只更新必要的 library metadata 与 index 关联。需要真正重建时删除旧同名 collection 再创建；collection UUID 进入 index 身份，所以重新加载可能改变 index_version。

Compose 用 `HttpClient` 访问独立 Chroma；代码也支持 `CHROMA_HOST` 为空时以 `PersistentClient` 写 `data/chromadb-local`。缓存判断主要是 manifest 参数、文件存在和计数，不是每次启动都重新 hash 全部文件或全部向量。

<a id="s8"></a>
## 8. 概念图与社区发现

源码：[concepts.py](../src/common/surveyscout_common/concepts.py)、[graph.py](../src/data-processor/processor/graph.py)、[graph_integration.md](graph_integration.md)。

图存在 PostgreSQL 的普通关系表中，没有 Neo4j，也没有单独训练 graph embedding。它给检索增加可解释的概念匹配与论文关系。

### 8.1 概念提取

默认 heuristic 类似 RAKE：在标点、停用词和常见抽象动词处切开，抽取 2–4 词短语；单词通常只保留 RAG、LLMs、LoRA 等名称形式。统一小写、简单单数化、连字符/空格一致处理。概念最大 80 字符，提取器版本当前为 `3`。

query 同样规范化，但允许普通单个内容词，以匹配模型提取的单词概念。`GRAPH_EXTRACTOR=openai` 用结构化输出，单 chunk 最多 15 个概念；失败 chunk 回退 heuristic。`none` 跳过图构建。

### 8.2 建图

设语料论文数为 N，概念出现于 df 篇论文：

```text
max_df = max(2, floor(GRAPH_MAX_DF_RATIO * N))
idf(concept) = ln(N / df)
```

仅保留 df 不超过 max_df 的概念；df=1 可保留为节点，但只有 df>=2 能连接不同论文。两篇论文共享一个多词概念，或至少两个概念，才形成概念边。边权是共享概念的 IDF 之和。

每篇论文取最强 `GRAPH_NEIGHBORS=10` 个概念邻居，最终取两端 top lists 的并集，所以最终度数可能超过 10。边保存最强 5 个共享概念供解释。

库内引用为图增加关系 `citation`，权重 `ln(N)`。**原始 citations 表有方向；用于图检索的 citation 关系两向写入。**同一对论文可以同时有概念边和引用边。

### 8.3 Louvain 社区

实现固定节点顺序的 Louvain：移动节点提升 modularity → 合并社区图 → 重复；每层最多 50 次 node passes，默认 resolution=1。只输出至少两篇论文的社区。标签由成员支持度乘 IDF 排序的典型概念构成，前三个拼 label、最多五个保留 concepts。

社区是 **语料级静态分组**；综述 subtopic 是 **针对用户问题生成的动态维度**。两者不是同一对象。`graph_available()` 仅检查五张图表是否存在，表存在并不保证图非空或版本最新；graph review 还检查 graph_version。

### 8.4 缓存与产物

概念 JSONL 缓存按 chunks version、提取器名称和提取器版本复用。`processed/graph.json` 记录 graph 版本、输入、参数、计数；图重建依据概念版本、S2 版本、df 阈值、邻居数和 SQL 图表计数。graph.json 是 manifest，不是包含所有节点边的完整图导出。

<a id="s9"></a>
## 9. 四种检索与评分解释

源码：[mcp_server/library.py](../src/mcp-service/mcp_server/library.py)、[keyword.py](../src/mcp-service/mcp_server/keyword.py)。

| 模式 | 执行过程 | 评分 |
|---|---|---|
| `semantic` | query embedding → Chroma 最近 chunk → 按论文去重 | similarity=1-cosine distance |
| `keyword` | 标题+摘要的内存倒排索引 BM25 | bm25，无校准概率含义 |
| `hybrid` 默认 | semantic 与 keyword 候选 → RRF | score 与 ranks |
| `graph` | semantic、keyword、concept → 初步 RRF seeds → 一跳图 → 再 RRF | score、signals、concepts、related_to |

`vector` 是输入兼容别名，会规范化为 `semantic`。

### 9.1 BM25 和 RRF

BM25 使用正则 `[a-z0-9]+` 分词、去停用词和单字符，默认 k1=1.5、b=0.75。每个 query token 只计算一次：

```text
IDF(t) = ln(1 + (N-df(t)+0.5)/(df(t)+0.5))
BM25 = Σ IDF(t) * tf(t,d)*(k1+1)
               / (tf(t,d) + k1*(1-b+b*len(d)/avglen))
RRF(d) = Σ 1/(60 + rank_i(d))
```

RRF 使用名次，避免直接相加 BM25 和 cosine 这两种不同量纲。两个分支都排名第一时约为 `2/61 = 0.03279`，分数很小是正常现象。

### 9.2 候选深度、去重与扩展

- semantic 为得到 k 篇论文会取至少 3k 个 chunk 再去重；chunk 高度集中时结果可能少于 k。
- hybrid 每个分支取 `max(2*k,20)` 篇候选。keyword 独有候选也补算 semantic 相似度。
- hybrid 的 `expand_citations=true` 从前 3 个种子沿 cites 和 cited_by 各取最多 10 条，符合条件的邻居追加到结果后；因此返回数可能 **超过 k**。
- graph 候选池为 `max(3*k,20)`；初步融合的前 5 篇作为 seeds。图邻居分数为边权除以 `(1+seed 的零起始名次)` 后求和，再作为独立 ranking 参与 RRF。
- graph 的 `expand_graph=false` 只融合 semantic、BM25、concept，不走一跳图。
- graph 对向量候选外的论文读取已存 chunks/vectors 补算最佳片段，保留 provenance。

### 9.3 过滤语义与易混点

search 的 categories 筛选 **primary_category**；`filter_papers(category=...)` 查询 `paper_categories`，可匹配副分类。年份边界 inclusive。图匹配和扩展同样执行过滤，避免通过图绕过 year_max。

BM25 检索标题摘要；grep 搜索完整 Markdown 条目，因此 grep 可命中作者、卡片、引用行。BM25 首次使用从 SQL 建立进程内缓存，MCP 检测 index.json 版本变化后重开 Library，可更新该缓存。

similarity、BM25、RRF score、相关性模型 probability 是四种不同概念。检索高分不能代替是否支持某个子主题的判断。当前没有训练后的 cross-encoder reranker。

<a id="s10"></a>
## 10. MCP 服务与全部工具

源码：[server.py](../src/mcp-service/mcp_server/server.py)、[library_client.py](../src/api-service/api/library_client.py)。服务名 `SurveyScout Library`，FastMCP，Streamable HTTP endpoint `/mcp`，容器监听 `0.0.0.0:8080`。

| 工具 | 参数与默认值 | 返回/用途 |
|---|---|---|
| `search_papers` | query；k=10，1–100；year_min/year_max；categories；mode=hybrid；expand_citations=false；expand_graph=true | 四种检索入口 |
| `graph_search` | query；k=10；年份、分类；expand=true | graph 检索兼容别名 |
| `list_communities` | k=20，1–200 | 最大社区优先，标签、size、concepts |
| `grep_papers` | pattern；k=20，1–100；ignore_case=true | 匹配次数和至多三条匹配行 |
| `read_paper` | arxiv_id | Markdown 完整库条目 |
| `filter_papers` | category/author/year_min/year_max/community；k=50，1–500 | SQL 元数据筛选，年份降序 |
| `get_neighbors` | arxiv_id；relation=cites；k=50，1–500 | cites/cited_by/coauthors/related |
| `library_stats` | 无 | 版本、embedder、collection、各类计数 |

共 **8 个 MCP 工具**。旧文档出现“six tools”是历史口径。`/health` 是普通 HTTP route，不计为 MCP 工具。

`get_neighbors(cites)` 可返回库外目标，`in_library` 告知能否读库条目；coauthors 只基于作者名相同的 SQL 关系。`related` 按概念边权排序。grep pattern 最多 200 字符；无效 regex 回退 literal；长度限制不等同完整的正则复杂度防护。

`get_library()` 每次检查 `processed/index.json` 的版本，变化时重连集合。`/health` 尝试打开库并读 stats：未准备好返回 503。API 每个普通请求或每个 review 建一条 MCP session，结束后关闭；工具错误转换为 `LibraryError`。

MCP 将访问协议与存储细节隔离，使 SurveyScout 和外部 baseline 可使用相同工具和语料。本文仅描述仓库内的 baseline 接入设计，不把未执行的对照实验说成已完成结果。

<a id="s11"></a>
## 11. HTTP API 完整契约

源码：[routers/](../src/api-service/api/routers)、[contracts.py](../src/api-service/api/harness/contracts.py)。FastAPI 元信息版本 `0.1.0`，交互文档 `/docs`，ReDoc `/redoc`，OpenAPI `/openapi.json`。下面为 13 条业务路由，不把自动文档路由计入。API 启动 lifespan 创建 provider、RunStore 和 library factory；退出时取消任务并保存中断状态。

### 11.1 全部业务路由

| 方法 | URL | 行为/状态码 |
|---|---|---|
| GET | `/health` | API 存活、provider、memory_schema；不访问文献库或云模型 |
| GET | `/api/v1/status` | provider 与 MCP `library_stats` |
| POST | `/api/v1/search` | 返回 query、results、prompt-ready context；MCP tool error 映射 503 |
| GET | `/api/v1/papers/{arxiv_id:path}` | 返回 arxiv_id、markdown；工具读取失败映射 404 |
| POST | `/api/v1/reviews` | 创建后台任务，202，返回 run_id/status |
| GET | `/api/v1/reviews` | 所有持久化任务摘要，创建时间倒序 |
| GET | `/api/v1/reviews/{run_id}` | 完整 RunState；无任务 404 |
| POST | `/api/v1/reviews/{run_id}/resume` | 同一任务继续，202；不存在 404、不允许恢复 409 |
| GET | `/api/v1/reviews/{run_id}/contexts` | 每个已记录模型上下文 bundle；无任务 404 |
| GET | `/api/v1/projects/{project_id}/memories` | 项目的全部记忆版本，包括 stale/superseded |
| POST | `/api/v1/projects/{project_id}/memories` | 校验并写 Memory，201；不匹配或 provenance 无效 422 |
| PATCH | `/api/v1/projects/{project_id}/memories/{memory_id}` | 内容修订或 revoked/stale；找不到 404、非法 422 |
| GET | `/api/v1/evidence/{evidence_id}` | 原始证据文本和 ref；无证据 404 |

路由无登录/授权层。project_id 提供数据选择边界，不是访问者身份隔离。输入 Pydantic 不符合约束通常返回 422；未显式捕获的下游异常仍可能成为 500，不能保证所有错误都有统一 envelope。

### 11.2 SearchRequest

| 字段 | 默认值 | 约束 |
|---|---|---|
| query | 必填 | 2–500 字符 |
| k | 8 | 1–50 |
| mode | hybrid | hybrid/semantic/keyword/graph；vector 兼容 |
| year_min/year_max | null | inclusive 年份 |
| categories | null | 主分类列表 |
| expand_citations | false | hybrid 可追加引用邻居 |
| expand_graph | true | graph 是否扩展一跳 |

返回 context 为每篇 `[id] title (year), score, found by ...` 加 snippet 的文本。**此接口只检索和格式化，不调用生成模型写答案。**

### 11.3 RunConfig

| 字段 | 默认值 | 允许范围/含义 |
|---|---|---|
| question | 必填 | 10–1000 字符 |
| project_id | null | 给定时 1–128 字符；不填则项目为 `run:<id>` |
| constraints | `{}` | 字符串 key/value 字典；当前显式值覆盖继承值 |
| retrieval | hybrid | 四种模式；vector 兼容 |
| input_token_budget | 24000 | 256–100000；每次上下文的保守估计上限 |
| max_api_attempts | 120 | 1–1200；当前精确覆盖 DeepSeek observer 路径 |
| max_rounds | 4 | 1–8 |
| k_per_query | 12 | 3–50 |
| accept_threshold | 0.7 | 0–1 |
| reject_threshold | 0.3 | 0–1 |
| novelty_stop | 0.1 | 0–1；连续两轮低于此值则停止 |
| max_llm_calls | 80 | 5–400 |
| max_cards | 60 | 1–300；唯一论文上限 |
| year_max | null | 不纳入晚于该年的论文 |
| categories | null | 主分类过滤 |
| screen_batch | 6 | 1–20；LLM 批筛论文数 |

当前没有校验 `reject_threshold < accept_threshold` 的跨字段 validator；自定义阈值需保持合理顺序。`year_max` 是发布时间限制，不代表历史版本摘要重建。

### 11.4 恢复请求

可选字段为 `input_token_budget`、`max_llm_calls`、`max_api_attempts`，上限分别为 100000、400、1200。只能持平或增加，花掉的预算不会归零。不能通过 resume 换问题、改变原始模型或相关性 provider。

`POST /reviews` 的 202 表示已接受，不表示生成成功；应继续查看状态、error、report.partial 和预算。

<a id="s12"></a>
## 12. Review harness 状态机

核心：[workflow.py](../src/api-service/api/harness/workflow.py)、[runs.py](../src/api-service/api/runs.py)。`harness/loop.py` 只是兼容导出，实际逻辑在 workflow.py。

```mermaid
flowchart TD
    A[prepare_memory / 版本检查] --> B[plan]
    B --> C[search / 持久候选队列]
    C --> D[batch 或单篇筛选]
    D --> E[不确定 pair 仲裁]
    E --> F[纳入 / 复用卡片 / 更新 membership]
    F --> C
    C --> G[一轮结束 / novelty]
    G --> H{轮数 / 低新颖度 / 预算余量}
    H -->|继续| I[replan / 新 query 或 lead]
    I --> C
    H -->|停止| J[synthesis / 分主题与整篇分批]
    J --> K[引用 ID 检查 / 至多一次重写]
    K --> L[done]
```

### 12.1 执行阶段

1. `prepare_memory` 检查 library_stats，冻结 source_version；graph 模式另冻结 graph_version。检查可复用 finding 的源是否仍有效。
2. `plan`：LLM 按 schema 返回 2–6 个子主题，每个 1–3 query；prompt 建议 3–6 个，schema 实际允许 2 个。offline 按问题子句生成 Overview 和少量子题。
3. `search`：优先处理 accepted 较少的主题；query 结果先写入 `pending`，再逐个筛选。每个主题单独维护已见论文集合。
4. `screen`：Jev/LLM 可同时判断论文对多个主题的支持度。相关性判断以 `(topic_id,paper_id)` 为单位；论文可以归属多个主题。
5. `card`：论文只保留一张 review Card；新增 subtopic_ids，不重复存同一论文卡片。优先复用 library card，缺失时才调 LLM，offline 用 snippet 首句。
6. `replan`：只看 coverage table、每主题最近 5 条 query、最好三篇论文的 ID/title，不看摘要正文。可提出新 query、grep、cites、cited_by lead。
7. `synthesis`：对有卡片的每个主题写一个 section；无卡片主题仍在 coverage 中为 0，但不强制生成空章节。
8. `done`：完成当前配置和停止规则下的报告，不等于找到整个研究领域全部论文。

### 12.2 Re-plan 的动作边界

模型不能自由执行命令。lead 只允许 grep/cites/cited_by，必须指向已有且未 sparse 的主题；grep term 长度 2–80；引用 lead 的 ID 必须在已纳入卡片中。重复 query/lead 会被过滤。grep lead 用 `re.escape` 作 literal 搜索。

lead 获取的候选会读库条目提取年份与主分类，再执行与普通搜索相同的过滤。库外引用不能直接纳入；没有摘要或向量相似度的 lead 由相关性步骤判断，默认 similarity 为 0。

### 12.3 Coverage 和 novelty

```text
coverage(topic) = 归属该 topic 的唯一 Card.arxiv_id 数
novelty(topic, round) = 本轮新增 accepted membership / max(1, 本轮新增候选数)
global novelty = 本轮各主题新增 accepted 之和 / max(1, 各主题新增候选之和)
```

按 **membership** 计数，所以所有主题 coverage 求和可能大于唯一卡片数量。`max_cards` 限制唯一论文，不阻止已纳入论文获得其他主题归属。多主题 screening 也会把论文记作对应主题候选，不是仅归于首次检索来源。

一轮没有新候选且已尝试 query 时主题可标 sparse；全局 novelty 连续两轮低于阈值、达到轮数、replanner 停止或预留报告调用触发综合。这里 novelty 是新增接受率，不是语义创新度模型。

### 12.4 全部 RunState.status

| 状态 | 含义 | 能否 resume |
|---|---|---|
| queued | 已建任务、尚未正式推进 | 否 |
| running | worker 持有任务执行 | 否 |
| interrupted | 优雅关闭或 lease 到期发现 worker 丢失 | 是 |
| needs_split | 必需上下文不能容纳 | 是 |
| partial | 逻辑调用或实际尝试预算用完，保留部分报告 | 是 |
| failed | provider、工具、存储、版本等失败 | 是，但前提需修复 |
| done | 已按当前流程完成 | 否；新需求创建新 run |

`phase` 与 `status` 不同，例如 status=partial、phase=search 表示停在搜索阶段，恢复后继续该阶段。新任务 `coverage_version=2`；历史缺省为 1，前端会提示旧版首次检索归属不能代表其他主题没有相关文献。

<a id="s13"></a>
## 13. 相关性、仲裁与引用校验

源码：[relevance.py](../src/api-service/api/harness/relevance.py)、[carder.py](../src/api-service/api/harness/carder.py)、[synthesizer.py](../src/api-service/api/harness/synthesizer.py)。

### 13.1 三种 decider

| decider | 决策基础 | 关键边界 |
|---|---|---|
| Jev | TypeSafe `/v1/systemone` 的 noul 问题概率 | 一篇论文请求可问所有主题；默认 semaphore=8；源码无相同的引文约束 |
| LLM | 模型给每个 paper-topic pair 的概率、reason、evidence | 结构化输出和代码 quote 检查，概率没有通过本项目标注集校准 |
| offline | similarity clamp 到 [0,1] | 无 multi_topic 能力，是演示启发式；keyword-only 的 similarity 默认 0，效果可能差 |

默认概率 `>=0.7` accept、`<=0.3` reject、中间 adjudicate。无 LLM 时不确定区按阈值中点（默认 0.5）做决定。

LLM 批筛默认 6 篇，并且每次最多 40 个 paper-topic pairs；每篇 snippet 最多 900 字符。缺失的主题判断记 `screen_gap` 并按不支持处理。批筛后，不确定 pairs 可集中用一次仲裁调用。

### 13.2 Quote grounding 的真实约束

prompt 要求从标题或 snippet 连续复制 **5–25 词**。代码 `quotes()` 当前实际强制的是：

1. 用 `[a-z0-9]+` 分词，忽略大小写和标点；
2. 至少 **4 个词**；
3. 归一化 quote 必须作为连续词串存在于 `title + snippet`。

代码没有强制 25 词上限，也没有检查 quote 是否逻辑上支持对应主题。不能把 prompt 的 5–25 当作代码完全执行的硬约束。

LLM 给出达到 accept_threshold 的概率但 quote 不合格时，概率降到两阈值中点，进入仲裁；仲裁 include 也须通过 quotes。Jev/offline 的直接概率路径不应用这条 LLM-specific grounding。

### 13.3 三层“校验”必须分开

| 校验 | 实现 | 能保证什么 |
|---|---|---|
| 结构校验 | Pydantic schema | 字段、类型、部分范围符合契约 |
| 字面证据检查 | quotes | 引用词串出现在当前标题/snippet |
| 引用 ID 白名单 | synthesizer.verify | 被 regex 识别的 `[arxiv_id]` 属于本节 cards |
| 主张事实/语义蕴含 | 未实现 | 不能保证报告结论由原文支持 |

综合时检测到非法引用先请求一次重写；仍有非法 ID 则移除并记录 `removed_citations`。移除引用不会自动删除相关主张，也不保证所有引用格式都被 regex 捕获。卡片和 finding 默认保持 unverified，不能宣传为“自动证明无幻觉”。

<a id="s14"></a>
## 14. 上下文工程、预算与成本

源码：[context.py](../src/api-service/api/harness/context.py)、[workflow.py](../src/api-service/api/harness/workflow.py)。

### 14.1 ContextBuilder

每次 workflow 的 LLM 调用统一得到两个 messages：system 是应用边界、角色指令及必要 schema；user 是 JSON 材料，含 question、constraints、step_goal、task_material、evidence、historical_memories。

| 角色 | 必需材料 | 记忆筛选重点 |
|---|---|---|
| planner/replanner | 问题、coverage、允许的标题/ID | 排除 finding，避免旧摘要牵引规划 |
| relevance | 当前论文和目标主题，或批量候选 | 同 project/question/source；排除其他 run/topic 的 decision |
| carder | 当前论文条目 | 仅相关论文证据/decision |
| synthesizer | 当前主题 cards 与对应原始摘要 | 符合项目、问题、源版本的历史材料 |

system 明确把论文和记忆视为不可信参考数据、当前用户约束优先；这属于 prompt 和上下文策略，不是形式化 prompt injection 防护。

Builder 保留必需材料完整，之后按稳定顺序装入可选记忆；超预算的可选项不加入，并记录 omitted reason。必需材料超预算返回 needs_split，不静默截断。源文本已在 task_material 时 evidence 只保留 ref/占位，避免重复发送。

每条 message 的估算为 `UTF-8 字节数 + 32`；这是刻意保守的估算，**不是 tokenizer 的精确 token 数**。effective budget 是用户上限和模型 context_window-output_tokens-1024 中较小值。

### 14.2 各预算计数含义

| 计数 | 含义 |
|---|---|
| llm_calls | 新执行的逻辑 LLM 调用；缓存命中不再调用 |
| api_attempts | DeepSeek 每次 HTTP 尝试，包括重试、超时、不合法输出 |
| input_tokens/output_tokens | DeepSeek response usage 返回的实际值累计 |
| relevance_calls | 记录的 paper-topic 决策数，不等于 HTTP 请求数 |
| tool_calls | 工具访问计数；prepare_memory 还会直接获取 stats |
| rounds | 当前搜索轮数 |

Gemini、OpenAI、Jev 没有同样完整接入 attempt observer；不能将 api_attempts/tokens 解释成所有供应商完整账单。SDK 内部重试也不能直接从逻辑调用计数推断。预处理的 OpenAI 卡片/概念/embedding 成本不属于某个 review 的 budget。

### 14.3 预留与分拆

有卡片主题数为 S，剩余 LLM 调用 `<= S+1` 时停止继续搜索，为综合预留调用。这是经验策略；如果综合必须多次分批或重写，仍可能耗尽预算。

综合上下文太大时按 **整篇论文** 把 cards 二分，保存分区，递归生成后直接拼接；不截断证据，不暗中提高预算。即使恢复时加大预算，也复用既有分区和已完成部分。跨分批没有额外全局比较生成步骤；单篇完整材料仍过大则 needs_split。

真正耗尽预算时 status=partial，保留已完成模型章节，其余可显示 extractive 卡片列表。written_by 可为 `extractive_budget_stop` 或 `partial:model+extractive`，不能将这种报告说成完整模型综合。恢复时从原阶段继续，预算累计保留。

<a id="s15"></a>
## 15. 记忆、证据、持久化和恢复

源码：[memory.py](../src/api-service/api/memory.py)、[storage.py](../src/api-service/api/storage.py)、[runs.py](../src/api-service/api/runs.py)，设计补充：[memory.md](memory.md)。

### 15.1 四种 Memory

| memory_type | 内容和必需条件 |
|---|---|
| constraint | 用户明确提供的约束，source_kind=user，scope.key 必填 |
| finding | 卡片中的贡献/方法/结果/局限；必须有 evidence_refs |
| decision | paper-topic 纳入判断；scope.question_hash 必填 |
| procedure | 观察到的执行事件；scope.event_id 必须指向 origin run 的真实 event |

Memory 还记录 project_id、origin_run_id、scope、source_kind、source_version、时间、status、verification_status、supersedes。写入必须匹配已保存 evidence_ref；origin run 必须属于该项目。

状态：active/superseded/revoked/stale；verification：unverified/unresolved/unsupported/verified，但 validator **禁止写入 verified**，因为语义验证尚未实现。active 只表示当前有效候选，不表示事实正确。

同项目同 scope 的 constraint 新版本覆盖旧版本；finding 内容冲突时保留双方并标 unresolved，不自动“选真”。同内容、scope、evidence、source 的自动重复写入返回原记录，避免恢复时制造重复，也不自动复活 revoked 项。

### 15.2 项目隔离与约束冻结

不传 project_id 时每次任务独立，project_id=`run:<12位run_id>`。显式传同一 project_id 才共享历史记忆。

创建 run 时先读 active constraints，再合并本次显式 constraints，后者优先并冻结进 RunConfig。后续用户改项目约束不会悄悄修改已经创建的 run。

上下文筛选检查 project、status、question_hash、source_version、角色和论文范围。这是代码级数据隔离，不是远程用户访问控制；HTTP API 目前没有认证。

### 15.3 EvidenceRef

`evidence()` 优先抽取真正的 `## Abstract`，否则标 library_entry/mixed。记录 paper_id、source_type、SHA-256 content_hash、字符 locator 和 source_kind；证据 ID 由论文 ID、类型和内容 hash 产生。

原始 abstract、包含生成卡片的 mixed library_entry、query-dependent snippet 分开保存。snippet 不作为原文修订：不同 query 命中同论文不同 chunk，不能据此把其他项目有效记忆标 stale。原始 abstract/library_entry 真正变化时，相关 active finding 可被置 stale。

locator 是当前存储文本的字符位置，不是 PDF 页码。哈希证明文本身份，不能证明文本中的科学主张正确。

### 15.4 数据版本冻结

source_version 是经筛选的 library_stats JSON 的 hash；剔除 graph_version、图可用性和图计数，以免仅新增图索引使旧 hybrid finding 失效。它仍包含库/向量索引版本等，因此重新装载 collection 后也可能改变。

graph review 另外记录 retrieval_version=graph_version；恢复时若图版本或源版本变化则失败，提示新建 run，避免跨快照混合。该检查发生于 run 准备/恢复，不是跨所有外部存储的数据库快照事务。

### 15.5 原子检查点与操作缓存

每个操作 ID 为 `step:<run_id>:SHA256(operation)`。执行前持久化 active_step；成功后把 completed_steps 标记和操作结果在同一 SQL 事务提交。恢复遇到已完成步骤直接读 artifact；结果事务失败时不能留下“完成但无结果”的标记。

外部 API 与 SQL 没有分布式事务：若供应商已完成/计费，但成功结果还未提交时进程死掉，恢复可能重发。系统保留 uncertain_request 提示，**不是 exactly-once 外部执行**。

### 15.6 Lease 和 worker

- atomic acquire 检查 owner 为空或 lease 过期，并可比对 state_version。
- lease 为 90 秒，后台 heartbeat 每 15 秒续租。
- save 验证 owner 和 lease，拒绝旧 worker 覆盖新状态。
- 发现过期 running/queued 任务时恢复为 interrupted；硬杀进程后可能需等待 lease 过期。
- 优雅关闭取消 asyncio task、保存 interrupted、释放 lease。

任务执行在 API 进程内的 `asyncio.create_task`，并非 Celery/Redis 队列。lease 解决同 run 并发恢复的一部分一致性问题，不等于已有水平扩展调度平台。没有自动恢复所有中断任务的调度器，需要显式 resume。

文献索引可从文件重建，**review_runs、project_memories、review_sources、review_artifacts 是研究状态**，备份 PostgreSQL 时必须覆盖它们。

<a id="s16"></a>
## 16. 模型供应商与失败处理

源码：[settings.py](../src/api-service/api/settings.py)、[llm.py](../src/api-service/api/harness/llm.py)。

`LLM_PROVIDER=auto` 顺序：有 DEEPSEEK_API_KEY → deepseek；否则 GEMINI_API_KEY → gemini；否则 OPENAI_API_KEY → openai；否则 offline。`RELEVANCE_PROVIDER=auto` 优先 Jev key，其次已有云 LLM，否则 offline。

| provider | 请求方式 | 当前实现细节 |
|---|---|---|
| DeepSeek | httpx AsyncClient，Chat Completions JSON mode | system/user 两条消息、schema 指令、本地 Pydantic、最多三次尝试 |
| Gemini | generateContent，responseMimeType/responseJsonSchema | key 在 header；单并发 semaphore；默认最小间隔 12 秒；临时错误重试 |
| OpenAI | AsyncOpenAI Responses `parse` | Pydantic text_format；SDK 行为不等于 DeepSeek observer |
| offline | 无 LLM 实例 | 规则规划、similarity 筛选、卡片列表综合 |

DeepSeek endpoint allowlist：`https://api.deepseek.com`、其 `/v1` 形式和 `https://openrouter.ai/api/v1`。其他 URL 拒绝，以免把 key 发到任意主机。官方 API 使用 thinking disabled，OpenRouter 使用 reasoning disabled；不记录 chain-of-thought。

DeepSeek 错误类别包括 authentication、insufficient_balance、invalid_parameters、rate_limit、temporary_service、timeout_uncertain、transport_uncertain、invalid_output、output_limit。429/选定 5xx、网络不确定及无效结构等在最多三次边界内重试；401/402/403 等不按临时错误盲目重试。每次请求超时配置为 90 秒、连接 15 秒，退避上限 8 秒。

`DEEPSEEK_MAX_OUTPUT_TOKENS` 应用允许 256–8192，默认 2048；context_window 默认 1048576，且至少比 output 多 1024。**这是配置，不是对远端具体模型窗口的能力证明**。provider、模型、base URL、key 必须对应同一账户配置。

显式选择 cloud provider 后失败不会自动换成 offline 或其他云模型。`make_llm` 对未知生成 provider 抛错；`make_decider` 对没有可用 LLM 的 llm 配置或未匹配分支会落到 OfflineDecider，不能把所有相关性错误配置都描述成 fail-fast。

<a id="s17"></a>
## 17. 前端

源码：[page.jsx](../src/frontend-app/src/app/page.jsx)、[runs/[id]/page.jsx](../src/frontend-app/src/app/runs/[id]/page.jsx)、[api.js](../src/frontend-app/src/lib/api.js)、[globals.css](../src/frontend-app/src/app/globals.css)。

- Next.js 14 / React 18，App Router，JavaScript/JSX，客户端 hooks 管理状态；当前没有 TypeScript、Redux 或专用 UI 框架。
- `/`：新建 review、选择检索和轮数/年份/主分类；独立 library search 和 RAG context 展示；库状态及历史任务。
- `/runs/<id>`：状态、阶段、预算、topic-match bars、已纳入论文、事件、报告和恢复操作。
- 任务 running/queued 时每 1500 ms 轮询；没有 SSE 或 WebSocket。初次首页 status/history 获取是普通 effect。
- 新综述 UI 默认 **graph、3 轮**；HTTP RunConfig 默认 **hybrid、4 轮**。不能混淆界面和服务端默认。
- 首页没有 project_id/constraints 管理界面；同项目记忆实验主要通过 API。记忆与 contexts 的完整审计入口也主要在 API。
- 导出 Markdown 和 BibTeX 在浏览器里用 Blob 生成；BibTeX 是 title/year/eprint/archivePrefix 的简化 `@misc`，不是完整书目信息。
- 引用文本转换为 arXiv 超链接；section 以文本和空白保留呈现，没有完整 Markdown renderer。
- CSS 支持明暗色和 900px 断点的网格；coverage bar 宽度相对于当前最多 accepted 的主题，不是百分比进度。

浏览器直接调用 API，`NEXT_PUBLIC_API_URL` 在 **前端镜像构建时**内联。Docker 服务名 `api-service` 只适用于容器网络，不能作为普通浏览器解析地址。改公网/隧道入口时通常需要重建前端，并配置匹配的 CORS origins。

<a id="s18"></a>
## 18. Docker 与 Compose 详解

配置：[docker-compose.yml](../docker-compose.yml)、[Dockerfile.checks](../Dockerfile.checks)。

### 18.1 服务、镜像、上下文、入口

| 服务 | build context / 镜像 | 入口和用途 | 主机端口 |
|---|---|---|---|
| postgres | `postgres:16-alpine` | 文献、图、研究状态数据库 | 不发布 |
| chromadb | `chromadb/chroma:1.5.9` | 向量数据库 | 127.0.0.1:8001 → 8000 |
| data-collector | `./src`，`data-collector/Dockerfile` | ENTRYPOINT `python -m collector.cli` + Compose command `all` | 无 |
| data-processor | `./src`，`data-processor/Dockerfile` | ENTRYPOINT `python -m processor.cli` + `all` | 无 |
| mcp-service | `./src`，`mcp-service/Dockerfile` | ENTRYPOINT `python -m mcp_server.server` | 127.0.0.1:8080 → 8080 |
| api-service | `./src/api-service` | CMD `uvicorn api.service:app --host 0.0.0.0 --port 9000` | 127.0.0.1:9000 → 9000 |
| frontend-app | `./src/frontend-app` | CMD `node server.js` | 127.0.0.1:3000 → 3000 |
| retrieval-example | `./src/api-service`，tools profile | 替换 CMD 为证据脚本 | 无 |
| data-versioning | `./src/data-versioning`，tools profile | `/bin/bash`，/repo 下操作 DVC | 无 |

默认 up 启动 7 个服务，其中 collector/processor 为一次性 job；tools profile 的两个工具服务通常通过 `docker compose run --rm <service>` 显式运行。

`common` 是被打包依赖，无独立运行服务、端口或 Dockerfile。collector/processor/MCP 的上下文为 src，目的是让 Docker `COPY` 能访问兄弟目录 common。API 没依赖 common，因此可用自己的小上下文。`COPY` 不能越过 build context；在 collector 自己的目录直接以 `.` 构建会找不到 common。

### 18.2 Python 多阶段构建

四个 Python 应用镜像的实际命名阶段为 **uv → base → build → dev → run**。常说“三阶段”是指核心 build/dev/run，不是文件只有三条 FROM。

```text
ghcr.io/astral-sh/uv:0.13.0  ──提供 uv 二进制
python:3.12-slim-bookworm base ──LANG / PATH / app(uid=1000)
                              ├─ build: 锁定安装第三方，再 COPY 代码并完成安装
                              │    └─ dev: 增加测试依赖、editable 开发、pytest CMD
                              └─ run: 只从 build 复制 /opt/venv 和业务代码
```

- `uv sync --locked` 不允许悄悄重写锁文件；所有 Python 项目限定 `>=3.12,<3.13`。
- 先 COPY pyproject/uv.lock 并安装依赖，代码后 COPY；只改代码可复用依赖层。
- shared 项目先 `--no-install-project --no-install-package surveyscout-common`，待 common 代码到位后再安装；生产 shared 包用 `--no-editable`。
- `/opt/venv` 在 `/app` 之外，开发 bind mount 覆盖源码目录时不会遮住环境。
- build 的 uv 参数含 `UV_LINK_MODE=copy`、`UV_COMPILE_BYTECODE=1`、`UV_PYTHON_DOWNLOADS=never`。
- run 是最后阶段、默认目标；不复制 uv、不安装测试依赖，避免运行时联网同步。
- 运行用户为 `1000:1000`；但依赖构建时可用 root。非 root 不能替代数据库授权或 API 鉴权。
- collector/processor Dockerfile 单独运行默认 CMD 为 help；Compose 的 command all 替换 CMD，ENTRYPOINT 保留。

对应文件：[collector](../src/data-collector/Dockerfile)、[processor](../src/data-processor/Dockerfile)、[MCP](../src/mcp-service/Dockerfile)、[API](../src/api-service/Dockerfile)。

### 18.3 前端多阶段与开发镜像

[frontend Dockerfile](../src/frontend-app/Dockerfile)：deps 用 node:20-alpine + npm ci；build 用同基镜像执行 next build 并接收 NEXT_PUBLIC_API_URL；run 只复制 `.next/standalone`、`.next/static`、public，node 用户运行 server.js。

`next.config.js` 的 output=standalone 是精简运行镜像的前提。`ARG` 仅用于构建；这里再设为 build 阶段 ENV，使 Next 编译读取。运行容器时随意 `-e NEXT_PUBLIC_API_URL=...` 不会改掉已内联的浏览器代码。

[Dockerfile.dev](../src/frontend-app/Dockerfile.dev) 安装 bash，不构建生产包；开发脚本挂载代码后在容器中安装依赖、运行 dev。Node 20 是当前仓库选择，不等于“已跟随最新 Node 版本”。

### 18.4 DVC 与检查镜像

- [data-versioning/Dockerfile](../src/data-versioning/Dockerfile)：uv/build/run，安装锁定 DVC，run 额外装 git，非 root，/repo，bash。它是工具箱，不是常驻版本服务。
- `Dockerfile.checks` 安装根 test/lint groups，复制整个受 `.dockerignore` 约束的仓库，默认运行根 pytest；它不会自动执行所有服务测试，也不会默认跑完整 lint。
- Python 和 Node 基础镜像按 tag 固定，没有用 digest；uv 与 Chroma 有明确版本但镜像 tag 仍不等于不可变内容身份。

### 18.5 依赖与健康检查

```mermaid
flowchart LR
    C[collector 成功退出] --> P[processor]
    PG[postgres healthy] --> P
    CH[chromadb healthy] --> P
    P -->|成功退出| M[MCP healthy]
    M --> A[API healthy]
    PG --> A
    A --> F[frontend]
```

collector 没有依赖数据库，可以和 PG/Chroma 并行开始；processor 等 collector 成功和两个数据库 healthy；MCP 等 processor 成功；API 等 MCP 和 PG healthy；frontend 等 API healthy。

| 服务 | 探针 | 间隔/timeout/retries |
|---|---|---|
| PostgreSQL | pg_isready | 5s / 5s / 20 |
| Chroma | bash `/dev/tcp/127.0.0.1/8000` | 5s / 5s / 20 |
| MCP | urllib `/health`，含库准备检查 | 5s / 10s / 30；start_period=20s |
| API | urllib `/health`，仅 API 存活 | 5s / 5s / 20 |
| 前端 | busybox wget 首页 | 5s / 5s / 20 |

Chroma TCP 通只是粗略可达性；API healthy 不证明 MCP、数据库查询和真实云请求都成功。`depends_on` 解决启动排序，不是依赖后续宕机后的自动编排恢复；Compose 没有为常驻服务配置完整 restart policy。

### 18.6 网络、端口、localhost

默认 project name=surveyscout，网络通常为 `surveyscout_default`。容器内 postgres:5432、chromadb:8000、mcp-service:8080、api-service:9000 由服务名解析。

`localhost` 在容器内指该容器本身；浏览器的 localhost 指用户机器。`EXPOSE` 是镜像元信息，只有 ports 映射才发布主机端口。主机访问 Chroma 是 8001，容器互访仍为 8000。PostgreSQL 没有主机 5432 映射。

### 18.7 持久化与秘密

| 挂载 | 类型 | 作用 |
|---|---|---|
| `./data:/data` | bind mount，可写 | collector/processor 原始快照、库、处理产物 |
| `./data:/data:ro` | bind mount，只读 | MCP 文件读取；不表示数据库账户也是只读 |
| `postgres_data:/var/lib/postgresql/data` | named volume | SQL，包括研究状态与记忆 |
| `chroma_data:/data` | named volume | Chroma 索引 |
| `model_cache:/home/app/.cache` | named volume | processor/MCP 共用模型缓存 |
| `../secrets:/secrets:ro` 默认 | bind mount，只读 | 可选 Vertex/GCS 服务账号；processor、MCP、DVC |
| `./docs:/evidence` | bind mount，可写，仅工具 | 检索示例输出 |
| `.:/repo` | bind mount，可写，仅 DVC | DVC/git 操作真实仓库 |

`.env` 是 Compose 插值来源，不自动复制到镜像或挂进容器；只有 environment 显式列出的值才传入。shell 环境可能覆盖 `.env`。共享 YAML anchor `x-python-env` 用 `<<` merge 给 processor/MCP 的通用数据和 provider 参数，不是一个额外服务。

普通 `docker compose down` 保留 named volumes 和 ./data。`down -v` 会删除 Compose named volumes，包含不可仅靠文献文件恢复的研究记忆；本文的日常停止步骤不使用它。改变 project name 会换 named volumes，但不会隔离同一个 `./data` 或相同主机端口。

### 18.8 .dockerignore 与开发脚本

根 `.dockerignore` 排除 git、凭据、data、本机 venv、Node/Next 产物和历史图片/证据等；src/.dockerignore 用于 src build context，并排除 frontend-app；API/frontend 各有独立 ignore。**Docker 使用 context 根目录的 ignore，不能假设根 ignore 对所有 context 生效。**

`docker-shell.sh` 构建 dev 目标，bind mount 源码；processor/MCP/API 脚本加入固定 `surveyscout_default` 网络，因此改 Compose project name 后需同步脚本。MCP dev 用 8081 可与生产 8080 并存；API dev 用 9000，需要避免与当前 API 冲突。

开发脚本只转发其列出的 shell 变量，不自动读取全部 `.env`，也不覆盖所有 provider 选项。Bash 脚本需在 Bash/WSL/Git Bash 使用，PowerShell 可直接用 Compose 操作。

<a id="s19"></a>
## 19. 环境变量与配置字典

来源：[.env.example](../.env.example)、[processor/settings.py](../src/data-processor/processor/settings.py)、[mcp/settings.py](../src/mcp-service/mcp_server/settings.py)、[api/settings.py](../src/api-service/api/settings.py)。

下表为仓库默认值；密码/key 不应从私有 `.env` 抄入文档。

| 变量 | 默认 | 使用方与含义 |
|---|---|---|
| COLLECT_CATEGORIES | cs.CL,cs.LG | collector，OR 分类 |
| COLLECT_DATE_FROM / TO | 2024-01-01 / 2024-12-31 | 首次提交日期范围 |
| COLLECT_MAX_RESULTS | 500 | 最大采集数量 |
| COLLECT_REFERENCES | true | all 是否继续 S2；代码按 lower()==true 判断 |
| S2_API_KEY | 空 | S2 可选凭据 |
| EMBEDDER | minilm | processor 生成向量模型；MCP 根据 index 选模型 |
| CHUNK_METHOD / SIZE / OVERLAP | recursive / 1000 / 100 | 分块方法及字符参数 |
| CARD_PROVIDER / LIMIT | heuristic / 空 | 预处理卡片 provider 和数量限制 |
| GRAPH_EXTRACTOR | heuristic | heuristic/openai/none |
| GRAPH_MAX_DF_RATIO | 0.1 | 图概念 df 比例上界 |
| GRAPH_NEIGHBORS | 10 | 每节点 top 概念邻居，再取并集 |
| LLM_PROVIDER | auto | auto/deepseek/gemini/openai/offline |
| RELEVANCE_PROVIDER | auto | auto/jev/llm/offline |
| DEEPSEEK_API_KEY | 空 | generation key |
| DEEPSEEK_MODEL | deepseek-flash | 配置模型 ID |
| DEEPSEEK_BASE_URL | https://api.deepseek.com | allowlist endpoint |
| DEEPSEEK_MAX_OUTPUT_TOKENS | 2048 | 单次输出应用限制 |
| DEEPSEEK_CONTEXT_WINDOW | 1048576 | 上下文容量配置 |
| GEMINI_API_KEY | 空 | generation key |
| GEMINI_MODEL | gemini-3.5-flash | generation 模型 ID |
| GEMINI_MIN_INTERVAL_SECONDS | 12 | 请求最小间隔 |
| OPENAI_API_KEY | 空 | generation、可选卡片/概念/embedding |
| OPENAI_MODEL | gpt-5.6-luna | generation/卡片/概念；不是 embedding model |
| TYPESAFE_API_KEY | 空 | Jev key |
| JEV_MODEL | jev-latest | Jev 模型配置 |
| GCP_PROJECT | 空 | Vertex project |
| SECRETS_DIR | ../secrets | Compose 服务账号目录 |
| POSTGRES_PASSWORD | surveyscout | 本地默认 PG 密码，部署需妥善配置 |
| PUBLIC_API_URL | http://localhost:9000 | Compose 传给前端 build ARG |

其他 runtime/code 参数：

| 变量 | Compose/代码默认 | 说明 |
|---|---|---|
| DATA_DIR | Compose `/data`；collector/processor/MCP 本地 `../../data` | 路径相对于进程工作目录 |
| DATABASE_URL | PG psycopg DSN | 文献/图 SQL，processor/MCP |
| MEMORY_DATABASE_URL | Compose 同一 PG | API 研究状态；优先于 DATABASE_URL |
| API 本地 memory fallback | sqlite:///surveyscout-memory.sqlite | 相对文件；并非所有入口都默认 /data/library.sqlite |
| CHROMA_HOST / PORT | chromadb / 8000 | 空 host 选择本地 PersistentClient |
| MCP_PORT | 8080 | MCP bind port |
| MCP_URL | http://mcp-service:8080/mcp | API 的 MCP session |
| ALLOWED_ORIGINS | localhost:3000 和 127.0.0.1:3000 的 HTTP URL | API CORS；Compose 固定列出，未提供通用插值 |
| GOOGLE_APPLICATION_CREDENTIALS | /secrets/surveyscout-service-account.json | Vertex/DVC 可选 |
| GCP_LOCATION | 代码默认 us-central1 | Vertex 支持，但 Compose 未显式透传此变量 |
| ANONYMIZED_TELEMETRY | False/FALSE | 同时代码显式关闭 Chroma telemetry |
| NEXT_PUBLIC_API_URL | http://localhost:9000 | frontend build-time/browser URL |
| API_BASE_URL / OUTPUT_DIR / SURVEYSCOUT_CONTAINER | 工具中为内部 API / /evidence / 1 | retrieval_example.py |

单改 `.env` 里未被 Compose 引用的变量不会自动传入容器。API 本地 SQLite 的具体默认以 Settings.from_env 为准；测试可显式用 sqlite:// 内存库。

<a id="s20"></a>
## 20. 运行、开发与故障排查

### 20.1 Windows PowerShell 最短运行路径

在已有仓库根目录运行，不覆盖已有私有 `.env`：

```powershell
if (-not (Test-Path -LiteralPath .env)) {
    Copy-Item -LiteralPath .env.example -Destination .env
}
docker version
docker compose version
docker info --format '{{.OSType}}'
docker compose config --quiet
docker compose up --build --detach --wait --wait-timeout 1800
docker compose ps --all
```

Docker 需 Linux containers。无 key 时保持 LLM_PROVIDER=auto、RELEVANCE_PROVIDER=auto，默认 MiniLM/heuristic。正式外部模型调用需配有效 provider/key；本次文档核验不发送付费模型请求。

浏览器：[前端](http://localhost:3000)、[API 文档](http://localhost:9000/docs)。首次等待时间取决于下载、构建、外部限流，不承诺固定三分钟。collector/processor 显示 Exited(0) 正常，服务须 healthy。

### 20.2 验证检索与 review

```powershell
Invoke-RestMethod 'http://localhost:9000/api/v1/status' |
    ConvertTo-Json -Depth 6

$searchBody = @{query='long context retrieval evaluation'; k=5; mode='graph'} |
    ConvertTo-Json
Invoke-RestMethod -Method Post -Uri 'http://localhost:9000/api/v1/search' `
    -ContentType 'application/json' -Body $searchBody |
    ConvertTo-Json -Depth 10
```

下面会创建 review；配置为 cloud 时会使用相应 API 额度：

```powershell
$reviewBody = @{
    question='How is long-context retrieval in large language models evaluated?'
    project_id='technical-demo'
    retrieval='graph'
    constraints=@{evidence_scope='Use abstracts and label missing evidence.'}
    max_rounds=1
    k_per_query=3
    max_cards=2
    max_llm_calls=10
    max_api_attempts=16
} | ConvertTo-Json -Depth 5
$review = Invoke-RestMethod -Method Post `
    -Uri 'http://localhost:9000/api/v1/reviews' `
    -ContentType 'application/json' -Body $reviewBody
Invoke-RestMethod "http://localhost:9000/api/v1/reviews/$($review.run_id)" |
    ConvertTo-Json -Depth 20
```

轮询查看终态后，可访问 `/api/v1/reviews/<id>/contexts` 和 `/api/v1/projects/technical-demo/memories` 查审计信息。恢复例：

```powershell
$resumeBody = @{max_llm_calls=40; max_api_attempts=60} | ConvertTo-Json
Invoke-RestMethod -Method Post `
    -Uri "http://localhost:9000/api/v1/reviews/$($review.run_id)/resume" `
    -ContentType 'application/json' -Body $resumeBody
```

只对可恢复状态使用，预算不能降低；如果只是普通 failed 且预算未用完，可以 body=`{}`。如果源版本变化，增预算无法绕过版本保护。

### 20.3 运维命令

```powershell
docker compose logs --follow data-collector data-processor
docker compose logs --tail 100 mcp-service api-service
docker compose build api-service
docker compose up --detach api-service
docker compose down
```

构建 image 不会自动替换已运行容器；要再 up。`restart` 不会自动把新的 .env 配置重新创建到已有容器；改配置后用 up 重建对应服务。更改 PUBLIC_API_URL 后需 build frontend。

单步数据 CLI，以下会更新真实挂载的数据/索引：

```powershell
docker compose run --rm data-collector arxiv --force --max-results 500
docker compose run --rm data-collector references
docker compose run --rm --no-deps data-processor all
```

第三条假定数据库 healthy、原始快照存在。`run` 不带 `--no-deps` 可能启动/触发上游，需理解 Compose 依赖。运行 processor all 会替换文献/图索引；进行研究任务时变更语料可能使恢复被版本检查阻止。

生成检索证据：`docker compose run --rm --build --no-deps retrieval-example`，要求 serving stack 已运行；脚本覆盖 `docs/retrieval_example.md`，只请求 HTTP status 和 hybrid/semantic/keyword 搜索，不跑完整综述，也不逐个测试 MCP 工具。

### 20.4 Makefile 的实际覆盖范围

| target | 作用 |
|---|---|
| setup | 根 dev + 五个 Python 项目环境，安装 pre-commit hook |
| lock | 根、common、四个 Python 应用和 DVC 共 7 个项目重新锁定 |
| run / up | Compose 后台/前台启动；run 本身没有 --wait |
| pipeline | 启动数据库，采集，再处理 |
| down / logs / ps | 停止、日志、状态 |
| retrieval-example / data-version | 证据脚本 / DVC shell |
| test | 五个 Python suites（含 common）+ 根 suite |
| test-images | 四个 Python 应用 dev 镜像；**不含独立 common、根 suite 或前端** |
| fmt / fmt-check / lint | Ruff，目标为 src 和 tests |
| lint-config | YAML、7 份 pyproject、7 份 lock、Dockerfiles |
| check-fast | format + lint + 配置检查；pre-commit 调用 |
| check | check-fast + test |
| clean | 清代码缓存/coverage；不清 data |

Makefile 使用 shell for、grep、awk、find 等，Windows 直接 PowerShell 不一定具备对应 Unix 环境；Compose 可以直接使用，make targets 建议在 Bash/WSL 环境运行。

### 20.5 排查表

| 现象 | 先检查 | 常见原因/处理方向 |
|---|---|---|
| Docker 无 server | docker version / info | Desktop 未启动、非 Linux containers、WSL/虚拟化环境 |
| collector 很慢 | collector logs | 网络、arXiv 重试、S2 429；不要把正常 backoff 当死锁 |
| processor 构建或初始化慢 | build/processor logs | 首次依赖/模型下载；网络代理 |
| processor 写文件失败 | bind mount 和 UID 权限 | app 用户=1000，不保证 Linux 主机目录可写 |
| MCP 503 | index.json、SQL/Chroma、MCP logs | 数据阶段未完成、集合缺失、模型不匹配 |
| API 不起来 | API logs、LLM_PROVIDER/key | 显式 cloud provider 缺 key；数据库/依赖错误 |
| API healthy 但搜索失败 | /api/v1/status、MCP health | API health 不触碰库 |
| graph 返回空或 review 失败 | graph_version、表内容、processor graph | schema 存在但无有效图；缺版本 |
| 前端连不上 API | 浏览器 URL、API_URL、CORS | build 时 URL 错、把容器名当浏览器地址 |
| 搜索结果少 | filters、语料、去重 | 默认只收 500 篇最新匹配摘要；过滤后不足 |
| 任务 partial | budget、error、written_by | 预算耗尽；允许时增加预算恢复 |
| 任务 needs_split | contexts 中 estimated_tokens/omitted | 单篇或角色必需材料过大；拆问题或增加输入上限 |
| resume 409 | 当前状态/模型/provider/lease | 运行中、done、原始 provider 不匹配或 lease 占用 |
| resume 后 failed | source/retrieval_version | 索引或图快照变了，需要新 run |
| .env 更新未生效 | compose 插值、重建方式 | shell 覆盖、变量未透传、仅 restart、前端未重建 |
| SQLAlchemy/其他包找不到 | 该服务 pyproject + venv | 本机环境陈旧；按 lock 同步，不修改业务逻辑掩盖依赖问题 |

`scripts/enable-docker-wsl.ps1` 是需提升权限的 Windows 可选功能辅助脚本，会启用 VirtualMachinePlatform/WSL，使用 NoRestart 并写本地结果；不是应用部署流程必需步骤，也不会自动重启或注销 WSL 发行版。

<a id="s21"></a>
## 21. 数据版本、DVC、备份和复现

### 21.1 两层版本机制

**应用 manifest** 自动生成，控制血缘与复用；**DVC** 用于把大文件内容与 Git 指针分离，需显式 add/push。

版本名形式为 `<kind>-<UTC日期>-<hash前8位>`；`stable_hash` 对 JSON key 排序，文件用 SHA-256。inputs 引用上游 version_id，params 记录算法配置，counts 记录数量，files 记录部分产物摘要。

不同阶段的 hash 输入不完全相同：原始/分块/embedding 包含内容摘要，index 包含 collection UUID，graph 依据参数和计数等构造。不能声称“每个版本 ID 都是整个目录完整内容的纯 hash”。日期来自创建时 UTC；满足复用条件时保留既有 version_id，不因每天重跑自动换日期。

library 和 processed 是当前活动产物，不是每一版都各有独立目录；raw 才按 version 子目录保存。若要恢复某次活动库，应保留当时的 DVC/Git 版本或额外备份。

### 21.2 当前 DVC 状态

`.dvc/config` 默认 remote=surveyscout-gcs，URL=`gs://ac215-surveyscout-data/dvc_store`，autostage=false。项目有 DVC 初始化配置与 DVC 容器；当前 Git 未跟踪 `data/raw.dvc`、`data/library.dvc`、`data/processed.dvc`，也没有 dvc.yaml/dvc.lock 编排。

因此不能把 `git clone` 或 `dvc pull` 描述成必定可获得演示那一版 500 篇语料。默认运行会自行采集；是否存在 bucket、是否授权、是否已 push 都需在对应环境实际确认。

已有相应 GCS bucket 和凭据后，在 DVC shell 执行的流程为：

```bash
dvc add data/raw data/library data/processed
# 检查生成的 .dvc 指针和 data/.gitignore，再按项目流程提交 Git
dvc push
```

恢复特定数据版本时，先在干净或另建 checkout 选择相应 Git 数据指针，再 dvc pull，并重建 SQL/Chroma。不要在有研究任务的运行安装中直接覆盖共享数据或删除 volumes。

### 21.3 三类备份不能混为一谈

| 数据 | 主要位置 | 备份/恢复原则 |
|---|---|---|
| 论文来源与处理产物 | ./data raw/library/processed | DVC 或文件备份；保留 manifest、卡片和向量文件 |
| 文献/图 SQL 与 Chroma 索引 | PG/Chroma volumes | 可从匹配文件重建，但重建改变 index 身份或执行窗口 |
| run、memory、contexts、evidence | PostgreSQL 的四张研究表 | 必须备份数据库或可靠导出；仅 dvc add data 不包含它们 |
| 私有 provider/GCP 配置 | .env、仓库外 secrets | 依环境安全管理；不进入 Git/镜像 |

若只丢 Chroma volume，可从现有 chunks/embeddings 重新 load，不必重新请求 embedding。若丢 PG，既需要重建文献与图，也需要恢复研究状态备份；研究记忆无法从 paper cards 完全反推。

### 21.4 复现的含义

同代码/lock/数据/参数可以复现结构和检索流程；外部 API 输出、上游实时数据、LLM 随机性和供应商版本变化可能使文本不逐字一致。当前 generation 请求没有统一设置所有 provider 的 seed/temperature；也没有宣称 bitwise deterministic 研究报告。

每次比较应记录 Git commit、raw/library/index/graph version、provider/model、RunConfig、contexts、decisions、usage 和执行环境。`year_max` 能过滤首发年份，但最新版摘要可能包含之后的更新信息，因此不是严格的历史全文时间隔离。

<a id="s22"></a>
## 22. 依赖、质量门禁与测试

### 22.1 依赖管理

根、common、collector、processor、MCP、API、DVC 共 **7 份 pyproject.toml/uv.lock**；前端另用 package.json/package-lock.json 和 npm ci。common 是 hatchling 打包库，其余 Python 应用 tool.uv.package=false。

`pyproject.toml` 表达允许范围，`uv.lock` 表达该次解析的精确版本。当前 lock 核心版本包括：Chroma 1.5.9，FastMCP 4.1.0，FastAPI 0.143.0，Pydantic 2.14.1，httpx 0.28.1，OpenAI SDK 3.29.0，uvicorn 0.54.0，DVC 3.67.1。SQLAlchemy 在 processor/MCP/common 为 2.1.4，在 API 为 2.1.5，独立项目可有不同兼容锁定。前端 lock 为 Next 14.2.35、React/React DOM 18.3.1。

MCP/API 对 cryptography<47 有兼容约束，注释记录 Apple M4 Docker Desktop 上的历史 illegal instruction 问题；该注释不是所有新机器必须失败的结论。Python Docker 构建固定 uv=0.13.0，本机 uv 版本可能不同。

### 22.2 质量门禁

- Ruff 根配置：line length=100、Python 3.12；检查 E/W/F/I/B/UP/SIM/S/N/ANN/D1；测试有少量合理 per-file 例外。
- yamllint strict，配置见 `.yamllint`。
- validate-pyproject + uv lock --check 检查 7 个项目。
- hadolint 检查 Dockerfiles；Windows 根 lint 依赖声明不安装 hadolint-bin，应使用 Linux/容器环境验证该项。
- 每个 Python suite 的 pytest 配置要求 coverage>=85%，根 repository suite 不单独设 coverage floor。
- `.pre-commit-config.yaml`：大文件、merge conflict、禁止 `.env`、禁止 service account key，再运行 `make check-fast`。它本身不运行完整 test。
- `.gitattributes` 强制 yml/yaml/sh 使用 LF，避免 Windows 换行影响 Linux 与 lint。

### 22.3 测试范围

| suite | 重点 |
|---|---|
| common | ID/文本清理、manifest、schema、embedder mock、概念抽取 |
| collector | XML、分页、重试、Kaggle 过滤、快照去重/复用、S2 缺失补采 |
| processor | 三种 chunk、cards、SQL 加载、pipeline 复用、向量与图重建、Louvain |
| MCP | BM25/RRF、过滤、去重、grep、邻居、graph 信号、HTTP MCP 工具 |
| API | 路由校验、provider mock、budget、resume、lease、记忆、上下文、topic membership、grounding、分批综合 |
| 根 repository | context/Dockerfile/lock 一致、Chroma client/server 匹配、挂载/端口/secret 等约定 |

测试以本地 fake、临时目录/SQLite、mock HTTP 为主，不需要真实 key、真实 PostgreSQL/Chroma 服务或付费云请求。通过测试不能替代真实服务集成和模型质量评估。当前没有独立前端自动化测试套件，也未提交 GitHub Actions workflow。

### 22.4 本次验证与历史证据

本次 2026-10-24 的具体执行见 [technical_document_verification_20261024.txt](evidence/technical_document_verification_20261024.txt)。先运行现有 Windows venv，发现 API 环境缺 SQLAlchemy；按锁文件同步后再核验，初次环境失败日志也保留，以免把它当作业务断言失败。

最终六套合计 **246 passed**，具体如下。API 首次失败属于本机旧虚拟环境漏装依赖；同步锁定环境后 99 条通过，没有修改业务代码。

| suite | 本次通过数 | 本次覆盖率 |
|---|---:|---:|
| common | 35 | 99.65% |
| collector | 27 | 98.48% |
| processor | 43 | 97.61% |
| MCP | 31 | 96.02% |
| API | 99 | 91.88% |
| 根 repository | 11 | 不配置独立 coverage |
| 合计 | 246 | 各业务 suite 均超过 85% |

`docker compose config --quiet` 通过。Compose config 语法验证与真实启动整个容器栈是不同检查，本次没有重采集、重写演示数据或请求真实云模型；也没有把历史 Docker/Linux 日志冒充本次 Windows 测试。

README 的 246 与 `graph_automated_tests.log` 的 248 是不同日期/测试状态的历史记录；后者包括 13 条根测试，当前根 suite 是 11 条。引用测试数时必须带执行来源，不能把不同日志加总成“本次全部通过”。

<a id="s23"></a>
## 23. 历史运行证据与可演示样本

索引：[evidence/README.md](evidence/README.md)。下面数字属于仓库记录的历史运行，不代表用户当前电脑已经装载该语料。

| 证据 | 日期/语料 | 可支持的结论 |
|---|---|---|
| pipeline_run.log | 2026-10-20 fresh clone，500 篇 | 采集、S2 retry、库、向量、图流水线及二次复用 |
| retrieval_example.md | 同 fresh-clone stack | hybrid/semantic/keyword 的具体 ranks 与 RAG context |
| sample/1–6 | 论文 2412.20993 | raw → citations → Markdown → chunks → vectors → 检索完整血缘 |
| graph_retrieval_verification.json | 15 篇本地语料 | graph/HTTP/MCP 工具和可解释检索信号 |
| graph_memory_verification.json | 15 篇，真实官方 DeepSeek | graph review、预算/恢复、重启、项目记忆隔离 |
| graph_data_preservation.json | 集成前后本地库 | 原 SQL 数据保留，新增图与验证任务 |
| graph_vector_preservation.json | 集成前后本地库 | 原 Chroma ID/文本/metadata/vector 保留 |
| graph_snippet_regression.json | 29 个真实 snippet 版本回放 | snippet 变化不误伤记忆状态 |
| deepseek_batch_screening.json | 500 篇历史 OpenRouter DeepSeek | batch 与 report reserve 降低调用、quote 规则行为 |
| review_run_offline/deepseek.json | 对应历史 run | 完整 state、decision、context、report |
| synthesis_budget_recovery.json | 较早本地运行 | 超大综合分拆与恢复 |
| compose_ps.txt、images | 对应历史运行 | 截图/容器状态；不代替当前机器状态 |

### 23.1 Fresh-clone 500 篇记录

| 项目 | 值 |
|---|---|
| arxiv version | arxiv-20261020-471b9b36 |
| S2 version | s2-20261020-0def2902 |
| library version | library-20261020-a7666ebe |
| chunks version | chunks-20261020-5f05f5cd |
| embeddings version | embeddings-20261020-afd783c5 |
| index version | index-20261020-c0f9df0c |
| graph version | graph-20261020-aba9d5a0 |
| 论文/卡片/chunks | 500 / 500 / 1138 |
| S2 总引用 / 带 arXiv 目标 / 库内引用 | 15903 / 8733 / 11 |
| 概念 / graph_links / communities | 27157 / 3264 / 14 |

graph_links 为 paper_edges 行数的一半，包含按 relation 计的双向关系，不一定是去除关系类型后唯一论文对数。S2 15903 不是“15903 篇可读论文”。

pipeline log 的 healthy after 94s 明确注明 images cached，约三分钟首次 build 是该机器记录，不是性能 SLA。

### 23.2 单篇讲解范例

`2412.20993` 的 Certaindex 论文样本可以逐文件展示：规范化 metadata、S2 引用、heuristic 卡片、recursive chunk、384 维向量节选，再到 hybrid 返回。示例 query 为 `certainty to stop LLM reasoning early`，该次 semantic 第三、BM25 第一，RRF 后第一。

这里证明处理链路和排序行为；它不证明 heuristic 卡片每个字段都是最佳摘要，也不证明 hybrid 在所有 query 都优于单一检索。

<a id="s24"></a>
## 24. 安全、可用性、规模和评估边界

### 24.1 当前已有措施

凭据不进入 Git/构建 context；服务账号外置只读挂载；应用非 root；host ports 绑定 127.0.0.1；SQL 用参数化的 SQLAlchemy；XML 用 defusedxml；DeepSeek endpoint allowlist；provider 错误避免回显 key/响应体；应用指令与证据分层；项目/问题/源版本范围筛选。

### 24.2 当前没有实现的生产能力

API/MCP 没有认证授权、租户身份与审计权限，没有 TLS 终止、业务限流、独立任务队列、分布式调度、指标告警、数据库 migration 工具或全套云 IaC。CORS 只是浏览器跨源策略，不是鉴权。MCP 文件挂载只读，但 SQL 用户在默认栈不是专用只读账号。

上下文和 evidence endpoint 可能包含论文材料、用户约束和研究历史；部署给多人访问前需要加实际授权。默认配置用于本机/受控环境，不能把只监听 localhost 等同完整生产安全。

### 24.3 可用性与一致性

SQL 文献重载在事务内，但文件重写、SQL、Chroma 和 graph manifest 之间没有统一原子发布。当前 load 会删除旧同名向量集合再建；并发 serving 或 review 期间重建可能短暂不一致。MCP 重开 index 和 review 的源版本冻结降低部分风险，不保证零停机快照切换。

SQLite 和多数 SQL 接口为同步调用，嵌入和部分检索亦为同步；在单进程 async API/MCP 中，大任务可能阻塞事件循环。90 秒 lease 依赖 worker 及时续租。高并发需要压测、worker 隔离和任务调度设计。

### 24.4 规模瓶颈

BM25 在进程内保存语料，grep 逐个读 Markdown；processor 选定记录、chunks、向量等多处一次读入内存；概念建边枚举同概念 holders 的两两组合。默认 df 阈值减噪，但某个高频概念的候选对仍可能随语料平方增长。

500 篇能运行不代表 20–40 万篇只改 MAX_RESULTS 即有同等延迟。可考虑流式/增量写入、专用 lexical index、图边候选限制、分页 API、blue/green collection、后台 jobs 和正式负载测试；这些是扩展方向，当前未实现。

### 24.5 评估计划

仓库设计计划用 survey 引用中库内论文作 gold set，survey 时间给 year_max；比较 B0 单 query top-k、B1 一次多 query、Codex 同 MCP、完整 harness 和 ablations。指标可包括 gold recall/precision、citation-ID validity、覆盖、多主题分类准确性、调用/token/延迟/成本。

要控制相同语料和工具、问题、时间范围和预算；固定 plan 的对照与动态规划产生不同主题的运行不是同一实验设计。未通过标注 gold set 验证前，不宣称 Jev/LLM 概率在本任务校准，也不根据 coverage 更均衡就声称语义质量更高。

主要研究局限：摘要不足以支持全文细节；词串证据不等于语义支持；引用 ID 合法不等于结论真实；memory conflict 只是保守标记，没有自动真值判断；memory 没有自动保留/压缩策略；当前真实演示语料与历史大语料必须分开。

<a id="s25"></a>
## 25. 文件级实现索引与维护路线

### 25.1 代码职责定位

| 文件/目录 | 负责的问题 |
|---|---|
| common/records.py | ID、PaperRecord、CitationEdge、PaperCard |
| common/manifest.py | hash、manifest、LATEST、version resolution |
| common/library_schema.py | 11 张文献/图表及删除顺序 |
| common/embeddings.py | 文档/query 同模型接口和四种实现 |
| common/concepts.py | 统一概念归一化、抽取、specificity |
| collector/cli.py | env/参数、arxiv/kaggle/references/all 调度 |
| collector/arxiv_api.py | Atom、query、分页和重试 |
| collector/kaggle_snapshot.py | 本地 JSONL 过滤和统一记录 |
| collector/semantic_scholar.py | 批量引用和 missing IDs |
| collector/snapshots.py | 快照写入、复用、去重、读写 |
| processor/settings.py | 数据/DB/算法配置 |
| processor/cli.py | 七阶段处理流水线入口 |
| processor/library.py | Markdown、卡片缓存、版本、库内引用 |
| processor/cards.py | heuristic/OpenAI 卡片 writer |
| processor/database.py | SQL engine、批插、事务替换、图计数 |
| processor/chunking.py | char/recursive/semantic 算法 |
| processor/indexing.py | stages、向量文件、Chroma load/复用 |
| processor/graph.py | extractor、概念边、citation 边、Louvain、graph manifest |
| mcp_server/settings.py | MCP 路径和地址 |
| mcp_server/server.py | 8 个工具、health、库重开 |
| mcp_server/library.py | SQL/文件/向量/图访问与统一 retrieve |
| mcp_server/keyword.py | tokenize、BM25、RRF |
| api/settings.py | provider 自动选择和配置 |
| api/service.py | FastAPI app、lifespan、CORS、routers |
| api/library_client.py | MCP client protocol、session、LibraryError |
| api/runs.py | start/resume、冻结约束、task、heartbeat、退出 |
| api/storage.py | 四张研究表、lease、checkpoint、artifact、source、memory |
| api/memory.py | evidence 提取/身份和 Memory 验证 |
| api/routers/ | health/search/papers/reviews/memory 及依赖 |
| api/harness/contracts.py | RunConfig/RunState/报告等数据契约 |
| api/harness/context.py | 所有角色上下文、预算估算和视图 |
| api/harness/planner.py | plan/replan schema、offline、checked leads |
| api/harness/relevance.py | Jev/LLM/offline、threshold、quote、batch schema |
| api/harness/carder.py | 复用库卡片/新卡片/片段 fallback |
| api/harness/synthesizer.py | section schema、ID regex、白名单和 offline report |
| api/harness/workflow.py | 主状态机、幂等 operation、筛选、预算、分批综合 |
| api/harness/loop.py | 对 workflow 的兼容 import |
| frontend src/lib/api.js | 浏览器 HTTP 方法和错误处理 |
| frontend app/layout.jsx | 全局布局、metadata、header |
| frontend app/page.jsx | 首页、新综述、检索、历史 |
| frontend app/runs/[id]/page.jsx | 轮询、恢复、进度、报告、md/bib 导出 |
| frontend app/globals.css | 色彩、响应式、状态/日志/coverage 样式 |
| frontend next.config.js / jsconfig.json | standalone、strictMode、@ 路径别名 |
| 每个 tests/ | 对应模块回归；fakes/fixtures/conftest 提供假服务和数据 |
| 各 pyproject/uv.lock、package/lock | 依赖范围、精确解析、测试配置 |
| 各 Dockerfile/docker-shell.sh/.dockerignore | 生产/开发镜像及上下文边界 |
| docs/evidence/sample | 一个真实记录的处理产物节选 |
| docs/images | logo、wireframe、架构/运行界面证据，不是应用处理输入 |
| frontend public/.gitkeep、各 __init__.py | 目录保留/Python package 标识，无独立业务服务 |

上表使用模块缩写：`common/` 指 `src/common/surveyscout_common/`，`collector/` 指 `src/data-collector/collector/`，`processor/` 指 `src/data-processor/processor/`，`mcp_server/` 指 `src/mcp-service/mcp_server/`，`api/` 指 `src/api-service/api/`。完整路径以本文各章链接和仓库目录为准。仓库原有 `docs/presentation_script_ms2.md` 为工作区未跟踪材料，本文未修改它，也不把它视为该 Git 提交的实现证据。

### 25.2 常见改动应从哪里开始

| 需求 | 应修改/核对 |
|---|---|
| 换采集范围 | .env.example、Compose、collector CLI；是否 force 刷新 |
| 增数据源 | 转 PaperRecord → snapshots → processor 保持契约 |
| 改 chunk | chunking + 缓存 params + 测试；不能仅改函数却忘失效旧缓存 |
| 加 embedder | common factory/name/dimension + 文档/query 同步 + collection 校验 |
| 改概念算法 | concepts.VERSION、extractor cache version、graph tests |
| 加检索模式 | Library.retrieve → MCP signature → API Literal → frontend → 端到端契约测试 |
| 加工具 | MCP server、Library、client/fakes、参数边界和 filters |
| 加生成 provider | StructuredLLM → make_llm/settings/Compose/.env → attempt/usage 和失败测试 |
| 改预算 | RunConfig、workflow 检查、ResumeRequest、UI、resume 幂等测试 |
| 改记忆规则 | Memory validator、Storage、ContextBuilder、隔离/陈旧/冲突测试 |
| 上生产 | 认证授权、secret、TLS、队列、快照发布、迁移、监控、备份与压测 |

<a id="s26"></a>
## 26. 答辩速记、演示路线和术语

### 26.1 建议演示路线

1. `docker compose ps --all` 解释 5 个常驻服务和 2 个成功退出 job。
2. `/api/v1/status` 展示版本、语料规模和实际 provider，避免照搬历史数。
3. 同一问题对比 semantic/keyword/hybrid/graph，解释 ranks、RRF、signals，不把分数当概率。
4. 打开一篇 paper Markdown，指出摘要、heuristic 卡片和库内引用的区别。
5. 创建有明确预算的小 review，展示 query、pair decisions、唯一 cards 和多主题 memberships。
6. 打开 contexts/evidence，说明必需上下文、原文/衍生摘要、omitted reason。
7. 展示完成报告和 md/bib；若 partial/failed，按真实状态解释与恢复，不称为成功完整综述。
8. 最后说明 gold-set 评估、全文支持和生产部署的后续计划。

### 26.2 最容易答错的 15 个事实

| 追问点 | 正确口径 |
|---|---|
| 是否训练大模型 | 没有，使用本地 embedding 与外部 API |
| read_paper 是否 PDF 全文 | 是完整库条目，当前主要是摘要 |
| 当前 MCP 工具几个 | 8 个 |
| graph 是否 Neo4j | PostgreSQL 的概念/论文边/社区表 |
| SQL 表几个 | 11 个文献/图表 + 4 个研究状态表 |
| chunk_size 单位 | 字符 |
| similarity 是否 probability | 不是；offline 仅启发式借用 |
| quote 的代码最小词数 | 4；prompt 要求 5–25 |
| relevance_calls 是否 HTTP 次数 | 是 pair decision 计数 |
| coverage 是否真实 recall | 是每主题纳入唯一论文数 |
| citation check 是否事实验证 | 只检查可识别 ID 白名单 |
| offline 是否完全断网 | 首次构建、采集、模型下载仍联网 |
| down 是否丢数据 | 普通 down 保留；删除 volume 会丢研究状态 |
| DVC 是否已上传 | 只有已配置的证据，没有已提交的数据指针 |
| UI/API 默认是否一致 | review UI=graph/3 rounds，API=hybrid/4 |

### 26.3 中英术语

| 术语 | 本项目含义 |
|---|---|
| harness | 用代码约束模型、工具、预算、状态与验证的运行框架 |
| ledger | run 的 cards、pair decisions、coverage 等研究账本 |
| paper card | 固定字段的论文摘要，区别于原始 abstract |
| grounding | 将判断与可定位文本联系；当前 quote 检查为字面级 |
| provenance | 结果来自哪个工具、概念、邻居、源版本和证据 |
| hybrid retrieval | 本项目通常指 semantic + BM25 的 RRF |
| graph retrieval | 加入 concept 和一跳 paper-edge ranking |
| RRF | Reciprocal Rank Fusion，按排名融合 |
| checkpoint | SQL 持久化的可恢复执行边界 |
| lease / fencing | 有期限执行权及对过期 worker 写入的拒绝 |
| artifact | 单独存储的工具结果、上下文或操作结果 |
| snapshot / manifest | 数据版本及其输入、参数、计数与文件摘要说明 |
| sparse | 继续搜索收益很小或已标停止的主题 |
| adjudication | 对不确定 paper-topic pair 的进一步纳入判断 |
| ablation | 在受控条件下移除模块来评估其贡献 |

进一步逐题练习见 [100 个技术问答](technical_qa_zh.md)。遇到未知问题时，先定位层次（数据/索引/检索/模型/状态/部署），再给出源码机制、已有证据和明确边界；不要以未来 roadmap 回答当前实现。
