# SurveyScout：Frontend、Backend 与 Algorithm 详细说明

> 依据：当前仓库 `milestone2`，commit `d7ed2d4`。编写日期：2026-10-24。本文按“用户看到了什么 → 系统如何处理 → 为什么这样设计”解释实际实现。示意数据和教学推演会明确标注，不代表一次真实模型运行。
>
> 配套阅读：[完整技术与 Docker 手册](technical_document_zh.md)、[100 个答辩问答](technical_qa_zh.md)。本文集中解释产品和代码如何协作，不要求读者先熟悉 RAG 或 agent harness。

## 目录

1. [先理解三个部分的分工](#overview)
2. [Frontend：用户如何操作，页面如何更新](#frontend)
3. [Backend：请求、任务、工具和数据如何组织](#backend)
4. [Algorithm A：把论文准备成可检索文献库](#preparation)
5. [Algorithm B：如何找到相关论文](#retrieval)
6. [Algorithm C：如何组织一次完整综述](#review)
7. [完整例子：一次操作经过前后端和算法](#example)
8. [设计选择、能力边界与验证](#decisions)
9. [读代码顺序和答辩表述](#reading)

<a id="overview"></a>
## 1. 先理解三个部分的分工

SurveyScout 让用户提出研究问题，系统从准备好的 arXiv 文献库中找论文，按子主题整理证据，再写出带引用的综述。系统也提供独立的文献搜索，用户可以只搜索，不生成报告。

| 部分 | 回答的问题 | 实际工作 |
|---|---|---|
| Frontend | 用户怎样提出需求、看进度和拿结果？ | 表单、检索结果、任务页面、覆盖图、日志、恢复按钮、文件导出 |
| Backend | 请求怎样进入系统、长任务怎样执行、状态怎样保存？ | HTTP API、参数校验、后台任务、MCP 调用、数据库、模型连接、检查点和恢复 |
| Algorithm | 检索谁、接受谁、补搜哪里、怎样写报告？ | 分块、embedding、BM25、排名融合、图检索、主题规划、筛选仲裁、覆盖统计和综合 |

Backend 是软件执行与数据管理的层次，Algorithm 是其中的决策和计算逻辑。因此算法并没有全部放在一个叫 algorithm 的目录里：检索在 mcp-service，数据算法在 data-processor/common，综述算法在 api-service/api/harness。

```mermaid
flowchart LR
    U[用户] --> F[Frontend：输入与展示]
    F -->|HTTP JSON| API[Backend：FastAPI]
    API --> H[Algorithm：综述 harness]
    H -->|MCP tools| M[Backend：文献工具服务]
    M --> R[Algorithm：向量 / BM25 / 图检索]
    R --> D[(文献与索引)]
    H --> LLM[语言模型 / 相关性模型]
    API --> S[(任务 / 记忆 / 证据)]
    API -->|状态 / 结果| F
```

还有一条预先准备数据的链路：collector 采集论文与引用，processor 构建文件、卡片、SQL、向量和图。用户点击搜索时主要查询已经准备好的库，不是每次去互联网实时搜索所有论文。

<a id="frontend"></a>
## 2. Frontend：用户如何操作，页面如何更新

### 2.1 技术选择与文件结构

前端使用 Next.js 14、React 18 和 JavaScript/JSX。使用 App Router 通过目录定义页面，React hooks 保存界面状态。没有独立 Redux 状态库、TypeScript 类型层或复杂 UI 组件库。

```text
src/frontend-app/
├── src/app/layout.jsx          每个页面共用的外壳与顶栏
├── src/app/page.jsx            首页
├── src/app/runs/[id]/page.jsx   某个任务的进度和报告
├── src/app/globals.css         主题、布局、表单、卡片、日志等样式
├── src/lib/api.js             浏览器调用后端的统一入口
├── next.config.js             standalone 构建、React strictMode
└── Dockerfile                 构建和提供生产前端
```

`layout.jsx` 给所有页面提供 SurveyScout 标题、返回首页链接和内容容器。首页和任务页都有 `"use client"`，因为表单、轮询、下载等需要浏览器中的交互状态。

源码：[layout.jsx](../src/frontend-app/src/app/layout.jsx)、[首页](../src/frontend-app/src/app/page.jsx)、[任务页](../src/frontend-app/src/app/runs/[id]/page.jsx)。

### 2.2 首页实际包含四个功能区域

| 区域 | 用户能做什么 | 数据来自哪里 |
|---|---|---|
| New review | 输入问题，选轮数、截至年份、主分类、检索模式 | 用户输入，提交给 `/reviews` |
| Search the library | 输入 query，选择检索模式，查看论文和 RAG context | `/search` |
| Library | 看论文数、引用数、chunks、embedder、版本、图和 provider | `/status` |
| Recent reviews | 查看已有任务并进入其详情 | `/reviews` GET |

首页 `useEffect` 在页面挂载后分别请求库状态和历史任务。它们不是读取本地 mock 常量；界面显示的是后端当前返回的状态。不过首页并不持续轮询这两块，任务进行中的实时更新发生在任务详情页。

### 2.3 React state 分别管理什么

首页大致分为三组状态：

| 状态 | 例子 | 为什么需要 |
|---|---|---|
| 表单输入 | question、maxRounds、yearMax、categories、reviewMode、query、mode | 输入改变后让 React 更新表单，提交时组成请求 |
| 服务端结果 | status、runs、results | 保存库状态、历史列表和搜索返回 |
| 交互状态 | starting、showContext、error | 防止重复提交、展开上下文、展示错误 |

`reviewMode` 和 `mode` 是两份独立状态：一个控制综述任务的检索方式，另一个控制独立搜索。改一个不会自动改另一个。

实际默认值也有区别：

| 入口 | 默认检索 | 默认轮数/数量 |
|---|---|---|
| 前端 New review | graph | 3 轮 |
| HTTP RunConfig 未提供参数时 | hybrid | 4 轮 |
| 前端 Search | hybrid | k=8 |

这说明最终行为取决于请求参数；不能只看服务端默认值推断 UI 发了什么。

### 2.4 用户点击 Start review 后发生什么

首页的 `startReview(event)` 做以下操作：

1. `event.preventDefault()`，阻止浏览器以传统表单方式整页提交。
2. 设置 starting=true、清空旧错误，按钮显示 Starting 并禁用。
3. 把字符串形式的轮数/年份转为 Number；把逗号分隔分类转成数组。
4. 调 `api.startReview(body)`，向后端发送 JSON。
5. 后端返回 run_id 后，`router.push('/runs/<run_id>')` 进入任务页。
6. 请求失败时显示错误，恢复按钮可用状态。

例如，用户填了 2024 和 `cs.CL, cs.LG`，实际请求可以是下面这样。此处是说明界面序列化的示意：

```json
{
  "question": "How is long-context retrieval in large language models evaluated?",
  "max_rounds": 3,
  "retrieval": "graph",
  "year_max": 2024,
  "categories": ["cs.CL", "cs.LG"]
}
```

前端没有发送整个算法配置。k_per_query、阈值、max_cards、调用预算等未提供项由后端补默认值。首页目前也没有输入 project_id/constraints 的字段，所以同项目研究记忆的显式共享主要通过 API 使用。

### 2.5 独立搜索和 New review 有什么区别

Search 表单只发 `{query, k:8, mode}`。后端检索后返回 results 和 context，前端逐条显示标题、arXiv 链接、年份、similarity/BM25、found_by、concepts 和 related_to；用户可展开 RAG context。

New review 则会启动 planner、筛选、补搜和报告生成，持续时间更长。Search 不会自动调用生成模型写答案，也不会创建一份综述任务。

还有一个容易忽略的交互细节：首页的年份和分类输入目前属于 New review；独立 Search 的提交函数没有把它们带入。不能以为同一页上的过滤条件天然作用于两个表单。

### 2.6 api.js 如何统一访问后端

源码：[api.js](../src/frontend-app/src/lib/api.js)。它将公共逻辑放进 `request(path, options)`：

```text
拼接 API_URL 与 path
    → fetch，并设置 JSON Content-Type
    → HTTP 非成功：读错误文本并 throw Error
    → HTTP 成功：解析 JSON 返回给页面
```

具体页面通过以下方法访问：

| 前端方法 | HTTP 请求 | 作用 |
|---|---|---|
| api.status() | GET /api/v1/status | 库与 provider |
| api.search(body) | POST /api/v1/search | 单次检索 |
| api.startReview(body) | POST /api/v1/reviews | 创建任务 |
| api.review(id) | GET /api/v1/reviews/id | 读完整状态 |
| api.reviews() | GET /api/v1/reviews | 任务历史 |
| api.resumeReview(id,options) | POST /api/v1/reviews/id/resume | 恢复原任务 |

这使页面不必重复写 fetch 和 JSON 解析。当前这是一个轻量封装，没有自动重试、复杂缓存或独立全局错误系统。

### 2.7 任务页如何做到“实时更新”

任务页用 params.id 读取 run_id，进入页面立即调用 `api.review(id)`。如果返回状态还是 queued/running，就在 **该次响应之后等待 1500 ms** 再查询一次。

因此实际机制是轮询，不是 token streaming、SSE 或 WebSocket，也不是每 1.5 秒绝对固定频率。每次等待请求完成后才安排下一次。离开页面时清除已安排 timer；终态不再继续轮询。

后端返回的 RunState 直接成为 React state，再由同一状态派生出预算、卡片、日志和章节。没有在浏览器重新执行检索/筛选，也没有把模型 API key 发给浏览器。

当前轮询遇到请求错误会显示错误并停止自动安排下一次；它没有完整网络断线重连策略。刷新页面会按 run_id 重新读取持久化任务，不会因此自动新建另一份任务。

### 2.8 任务页各部分表示什么

| 界面元素 | 对应后端字段 | 含义 |
|---|---|---|
| 状态 badge | state.status | 运行、部分完成、失败等 |
| Stage | state.phase | 当前执行到 plan/search/replan/synthesis 等哪阶段 |
| Saved version | state.state_version | 检查点版本，不是论文版本 |
| Round / LLM calls / tool calls | state.budget | 执行消耗 |
| Subtopics | state.subtopics | 子主题、候选数、纳入数、query、novelty |
| Accepted papers | state.cards | 全局唯一论文卡片及多主题归属 |
| Log | state.events | 关键搜索、决策和停止事件 |
| Report | state.report | 章节、引用、partial 等 |

coverage bar 的宽度计算为：

```text
width(topic) = 100 × topic.accepted / max(1,所有 topic.accepted)
```

假设三个主题分别纳入 4、2、1 篇，条形宽度为 100%、50%、25%。它只比较主题之间纳入数，不表示第一个主题已经完成 100%，也不表示找到了真实相关论文总数的多少。

卡片显示的 relevance 是首次接受时保存的分数，不是同一论文对所有主题评分的列表。完整 paper-topic 判断要查 RunState.decisions。

### 2.9 前端如何帮助恢复任务

| 状态 | 用户能调整什么 | 实际请求 |
|---|---|---|
| needs_split | 输入预算，原值以上且不超过100000 | input_token_budget |
| partial | LLM calls，不超过400；界面通常建议原值+40 | max_llm_calls，并联动提高 max_api_attempts |
| failed/interrupted | 点击恢复 | 通常空对象 |
| done/running/queued | 不显示普通恢复按钮 | 不发恢复请求 |

partial 的前端公式为 `max_api_attempts=min(1200,max(原尝试预算,calls+40))`。这不是把过去花掉的调用清零，而是提高原任务的总上限。服务端仍会做二次校验；前端按钮不是绕过版本或 provider 限制的入口。

恢复成功后页面 reload，重新开始读取这个 run 的状态。恢复失败显示 resumeError，与首次载入 error 分开。

### 2.10 报告展示与导出

`linkCitations()` 将方括号片段变成 arXiv 链接。章节以普通文本保留换行展示，并非完整 Markdown 渲染器。判断引用是否属于允许论文是后端工作，前端负责链接和呈现。

导出在浏览器本地完成：

- `.md`：问题作标题，section 作小标题，后面追加论文列表。
- `.bib`：每篇一个简化 `@misc`，含 title、year、eprint、archivePrefix。
- `download()` 用 Blob 和临时 object URL 触发下载，不需要后端再生成文件。

当前 BibTeX 没有完整作者、期刊、DOI 等元数据，不能当作已整理完整的出版级参考文献库。

### 2.11 布局、部署与前端职责边界

CSS 使用明暗主题和响应式网格；宽屏可显示两栏首页和三栏任务视图，窄屏退回单栏。大部分页面逻辑直接写在两个页面组件里，适合当前规模，尚未拆成完善的组件系统。

前端生产镜像使用 Next standalone 输出，浏览器直接访问 API。`NEXT_PUBLIC_API_URL` 在构建时固定；Compose 从 PUBLIC_API_URL 传入，默认 http://localhost:9000。这是公开服务地址，不能放模型秘密。换地址通常要重新 build 前端，并检查后端 CORS。

前端的任务是表达需求和解释执行结果；它不会自行训练模型、计算 embedding、判断相关性、计算图社区，也不决定哪篇论文可被报告引用。

<a id="backend"></a>
## 3. Backend：请求、任务、工具和数据如何组织

### 3.1 后端不只有一个 FastAPI 文件

| 模块/服务 | 职责 | 为什么单独存在 |
|---|---|---|
| data-collector | 采集论文记录和引用快照 | 将外部数据获取与在线请求解耦 |
| data-processor | 卡片、SQL、chunks、向量和图 | 一次准备，供多次 review 复用 |
| mcp-service | 统一文献检索和读取工具 | 屏蔽存储细节，支持其他 MCP 客户端 |
| api-service | 用户 API、review 任务和记忆 | 管理用户操作与算法执行生命周期 |
| PostgreSQL | 元数据、关系、run、memory | 查询、关联、事务与恢复 |
| Chroma | 向量集合 | embedding 近邻检索 |
| data/library 文件 | 每篇 Markdown 条目 | 人读、grep、卡片和证据获取 |

“backend 调用算法”不意味着算法在远程黑盒服务里。大部分 harness 逻辑就在 API 进程中；MCP 的 Library 也直接执行检索算法。

### 3.2 FastAPI app 启动时准备什么

源码：[service.py](../src/api-service/api/service.py)、[settings.py](../src/api-service/api/settings.py)。

`create_app()` 创建路由与 CORS；lifespan 启动时：

1. 从配置构建 generation LLM。
2. 构建相关性 decider；它可以与 generation 使用不同服务，例如 Jev + DeepSeek。
3. 记录当前 providers，供前端 status 和 run 显示。
4. 创建 RunStore，连接持久化数据库并处理过期 lease。
5. 设置 library_factory，用来按请求/任务创建 MCP session。

这些对象放在 app.state，供不同 routers 共用。退出时 RunStore.close() 取消当前进程任务、保存中断状态并释放数据库资源。

### 3.3 路由层首先做契约校验

前端收到 HTTP 成功，不应来自随意拼接的参数处理。Pydantic 为不同输入定义数据契约，例如：

| 输入 | 核心约束 |
|---|---|
| SearchRequest | query 2–500 字符，k=1–50，检索模式枚举 |
| RunConfig | question 10–1000 字符，轮数1–8，cards1–300，调用和输入上限 |
| ResumeRequest | 只接受可调整的预算字段及范围 |
| Memory | 来源、scope、evidence 和类型约束 |

非法输入通常返回 422；业务层进一步检查模型、预算是否只能增加、任务是否允许恢复等。`vector` 在入口规范化为 `semantic`，使保存状态使用一致名称。

这些约束减少前后端理解不一致，但当前不是所有跨字段关系都校验了，例如 reject_threshold 必须小于 accept_threshold 仍需合理配置。

### 3.4 一次普通 Search 请求如何经过后端

```mermaid
sequenceDiagram
    participant F as Frontend
    participant A as FastAPI search route
    participant M as MCP server
    participant L as Library retriever
    F->>A: POST /api/v1/search
    A->>A: 校验 SearchRequest
    A->>M: search_papers(query,k,mode,filters)
    M->>L: retrieve(...)
    L-->>M: 论文、片段、评分、来源
    M-->>A: structured result
    A->>A: build_context(results)
    A-->>F: query + results + context
```

API 的 `library_session` 依赖负责开启和关闭 MCP session；`MCPLibraryClient.call()` 把 MCP tool error 变成 LibraryError，search route 再映射成 503。API 不自己复制一遍 Chroma/BM25 查询实现。

源码：[search.py](../src/api-service/api/routers/search.py)、[dependencies.py](../src/api-service/api/routers/dependencies.py)、[library_client.py](../src/api-service/api/library_client.py)。

### 3.5 为什么 Review 请求马上返回 run_id

文献综述要经过多轮模型和工具调用，不能要求浏览器保持同一 HTTP 请求直到全部完成。`POST /reviews` 负责创建并启动任务，返回202；`GET /reviews/<id>` 负责之后查询。

`RunStore.start()` 的关键步骤：

1. 生成12位 run_id。
2. 决定 project_id；未提供时使用独立的 `run:<id>`。
3. 读取可继承的 active constraints，本次显式约束优先，冻结进 RunConfig。
4. 保存初始 RunState，记录真实 provider 和 coverage_version=2。
5. 保存本次显式用户约束为项目记忆。
6. acquire lease，标 running，创建 `asyncio.create_task(execute())`。
7. 后台 execute 开启 MCP session，进入 Harness.run()。

任务本体在 API 进程里执行，没有 Celery、Redis、外部 job scheduler。数据库保存的是执行事实，进程里的 `_tasks` 只追踪当前仍活跃的 asyncio tasks。

源码：[runs.py](../src/api-service/api/runs.py)、[reviews.py](../src/api-service/api/routers/reviews.py)。

### 3.6 RunState 是前后端共同理解的任务“快照”

| 类别 | 代表字段 | 用途 |
|---|---|---|
| 需求 | config、project_id、providers | 本次任务问什么、受什么约束、用什么模型 |
| 流程 | status、phase、round_number、pending | 正在做什么、待处理哪些候选 |
| 结果 | subtopics、decisions、cards、sections、report | 主题、判断、卡片和报告 |
| 去重/恢复 | seen_by_subtopic、completed_steps、active_step、state_version | 避免重复、恢复进度 |
| 预算/审计 | budget、events、context_ids、memory_ids | 花费、轨迹、材料和记忆 |
| 版本 | source_version、retrieval_version | 避免混用不同语料/图快照 |

`status` 是任务当前处境，例如 running/partial/failed；`phase` 是算法执行位置，例如 search/synthesis。partial 任务可能停在 search，也可能停在 synthesis，恢复时要知道从哪里继续。

源码：[contracts.py](../src/api-service/api/harness/contracts.py)。

### 3.7 数据库到底保存什么

文献和图共11张 SQL 表：papers、authors、paper_authors、paper_categories、citations、cards、concepts、paper_concepts、paper_edges、communities、paper_communities。

研究过程另有4张独立表：

| 表 | 保存内容 | 为什么不能只存在内存 |
|---|---|---|
| review_runs | 完整任务状态、owner、lease | 刷新页面/服务重启后还能找回任务 |
| review_artifacts | 完成步骤结果、上下文等较大材料 | 恢复时复用，且不把所有文本塞进 event |
| review_sources | 原始证据及其内容身份 | 确认某次调用实际用了哪一版文本 |
| project_memories | 分范围的用户约束、finding、decision、procedure | 同项目的后续任务可受控复用 |

processor 重建的是文献/图表，不删除研究四表。SQL 库虽然同在 PostgreSQL，生命周期并不相同。删除 PostgreSQL volume 仍会丢研究记忆；仅备份原始论文和向量不能恢复全部 run 历史。

源码：[library_schema.py](../src/common/surveyscout_common/library_schema.py)、[storage.py](../src/api-service/api/storage.py)。

### 3.8 检查点如何支持恢复

Backend 给每个操作生成稳定 step ID。执行前保存 active_step；成功后把结果 artifact 和 completed_steps 标记在同一事务提交。之后同一步骤再次执行时，直接读取结果，不必重新请求模型/工具。

为了防止两个进程同时恢复同一个任务，Storage 使用 owner、90秒 lease 和 state_version；后台每15秒续租，保存时拒绝失去 lease 的旧 worker。

这能复用**已成功保存**的外部工作。但如果供应商已经计费、响应还没保存时进程崩溃，系统不能知道远端是否完成，恢复可能重发；代码记录 uncertain_request。不能承诺所有外部调用 exactly-once。

resume 仅允许 failed/interrupted/needs_split/partial，并要求原模型和相关性 provider；预算只能增加。源版本变化时还会阻止混用，需要新建任务。

### 3.9 项目记忆与证据如何防止“记错了还越传越真”

记忆有四类：用户 constraint、论文 finding、纳入 decision、观察事件 procedure。上下文选择会检查 project、question、source version、论文、角色和 active 状态。

finding 必须引用已保存 evidence；相反 finding 保留冲突并标 unresolved；用户修订约束保留 superseded 历史。原始文本变化可能让旧 finding stale，但不同查询命中同论文的不同 snippet 不应自动算作原文变化。

EvidenceRef 标记 paper、类型、内容 hash 和字符定位。原始 abstract 与包含生成卡片的 library_entry/mixed 分开，不把模型摘要当作原论文。当前没有语义事实验证，因此 Memory validator 禁止写 verified；active 仅表示生命周期可用。

记忆管理、contexts 和 evidence 有 HTTP 接口，但当前前端没有完整记忆编辑台。project_id 是数据范围标识，API 本身没有用户身份认证，不能等同真正的多租户授权。

### 3.10 MCP 服务提供怎样的“文献工具箱”

| 工具 | 算法/存储动作 | 典型用途 |
|---|---|---|
| search_papers | semantic/keyword/hybrid/graph 统一入口 | 从自然语言 query 找论文 |
| graph_search | graph 兼容入口 | 概念与一跳关系增强 |
| list_communities | 查社区表 | 查看语料静态主题分组 |
| grep_papers | 读 Markdown 匹配词/正则 | 找精确名称、作者、引用行 |
| read_paper | 读取 Markdown 条目 | 深入查看某个库中记录 |
| filter_papers | SQL 元数据筛选 | 年份、作者、分类或社区 |
| get_neighbors | SQL 引用/作者/概念关系 | 追踪论文附近的相关工作 |
| library_stats | 读 manifest 与索引计数 | 准备状态、数据版本和规模 |

MCP 用8080的 `/mcp`，FastAPI 用9000，前端用3000。MCP 每次取得 Library 时检查 index.json 版本，变化则重开集合和进程内缓存。`read_paper` 返回的是库条目，当前没有论文全文下载阅读器。

源码：[server.py](../src/mcp-service/mcp_server/server.py)、[library.py](../src/mcp-service/mcp_server/library.py)。

### 3.11 后端还做了哪些“看起来不是算法但不可缺”的事

provider adapter 把 DeepSeek/Gemini/OpenAI 统一为结构化 `parse(instructions,prompt,schema)` 接口；参数、JSON 和 Pydantic 检查让模型输出能被后续代码使用。auto 根据 key 选择 provider；显式选择云模型后失败不会自动切成另一模型掩盖错误。

DeepSeek 有有限重试、endpoint allowlist、attempt/usage 记录；CORS 允许前端 origin；health/status 区分 API 存活与文献库可访问。容器把批处理、MCP、API 和前端分开部署并安排健康依赖。

这些工程机制确保算法在实际操作中有明确输入、可观察过程和失败处理。它们没有替代算法质量评估，也没有构成完整生产认证、队列、监控和云平台。

<a id="preparation"></a>
## 4. Algorithm A：把论文准备成可检索文献库

### 4.1 为什么先准备库，再回答问题

原始论文记录不是可以直接高效搜索、筛选、引用的完整系统。一次采集的数据要被不同问题多次使用，因此项目先生成结构一致的记录和索引，在线任务才不必每次从头清洗、计算向量和写摘要。

```text
arXiv / 本地 Kaggle metadata + Semantic Scholar references
    → 统一 PaperRecord / CitationEdge
    → raw 版本快照
    → Markdown 文献条目 + PaperCard
    → SQL 元数据与关系表
    → title+abstract chunks
    → embedding vectors / Chroma
    → concept mentions / paper edges / communities
```

默认采集最多500篇2024年 cs.CL/cs.LG 的最新匹配论文。数据边界会限制算法能回答的问题：库外研究即使重要，也不会因模型知道它就自动变成本次允许引用的库内证据。

### 4.2 标准化与可追溯数据

PaperRecord 将来源差异消化成相同字段，包括规范化 arxiv_id、标题摘要、作者、分类和日期。例如 `arXiv:2401.01234v2` 与相同论文 URL 合并到 `2401.01234`；year 从首版 published 取，不直接从 ID 猜。

manifest 记录 inputs、params、counts 和文件摘要，LATEST 指向默认活动快照。相同采集参数通常复用；分块和向量也按阶段输入和参数复用。这里实现的是数据血缘和缓存协议，不是每次启动自动检查整个互联网是否更新。

源码：[records.py](../src/common/surveyscout_common/records.py)、[snapshots.py](../src/data-collector/collector/snapshots.py)、[manifest.py](../src/common/surveyscout_common/manifest.py)。

### 4.3 结构化卡片：把长摘要变成固定比较维度

预处理 PaperCard 保存贡献、方法、评估场景、关键结果、局限和生成者。字段固定后，在线综述能用相同维度比较论文，不必每次重新解析全部摘要。

默认 heuristic writer 的算法是句子选择：先切句，再按 cue words 找 method、setting、result、limitation，例如方法提示 `we propose`，结果提示 `outperform` 或 `%`；贡献常取首句。没有依据时填 Not stated in the abstract。可选 OpenAI writer 使用结构化输出。

因此卡片不是原文事实认证。heuristic 可能选到包含 improve 的背景句，而不是最佳实验结果；LLM 卡片也可能有解释偏差。综合阶段仍需要区分原始 abstract 与衍生 card。

源码：[processor/cards.py](../src/data-processor/processor/cards.py)、[review carder.py](../src/api-service/api/harness/carder.py)。

### 4.4 Chunking：控制检索证据的粒度

默认分块文本严格是 **title+abstract**，不把生成卡片或作者/引用行一起 embedding。每块用 `paper_id#chunk_index` 标识，保存论文年份、分类等过滤 metadata。

| 方法 | 怎样切 | 作用与代价 |
|---|---|---|
| char | 固定字符窗、重叠滑动 | 简单确定，但可能切断语句 |
| recursive 默认 | 段落→换行→句子→空格→字符 | 尽量保持文本结构，同时控制大小 |
| semantic | 句子窗口 embedding 差异大处分组，再限制大小 | 按意义变化切，但需要额外 embedding |

默认 size=1000、overlap=100，都是字符。char 的起点步长为900；recursive 的重叠是按合并片段保留，不能保证每处精确100字符。保留重叠是为了减少关键语义刚好跨分界时的损失。

semantic 先为每句及左右邻句构造窗口，计算相邻向量的 cosine distance，将超过第95百分位的距离当边界，之后对过长组 recursive。不是训练了一个新切分模型。

源码：[chunking.py](../src/data-processor/processor/chunking.py)、[indexing.py](../src/data-processor/processor/indexing.py)。

### 4.5 Embedding：让 query 与文本可比较

embedding 将文本变成固定维度向量。当前默认用 ONNX MiniLM，384维，本机 CPU 可运行。processor 为 chunks 计算 document vectors；MCP 用同一模型为 query 计算 query vector。

```text
同一 embedder 的 document(chunk) → v_chunk
同一 embedder 的 query(query)    → v_query
比较 v_query 与 v_chunk 的方向接近程度
```

源码还支持 OpenAI1536维、Vertex256维和 hashing256维。hashing 是确定性的单词 hash 加符号后归一化，适合测试和无模型演示，不等同语义模型。

Chroma collection 保存 vectors、chunk text、metadata，使用 cosine 空间。index manifest 和 collection metadata 都记录 embedder；MCP 检查是否一致，避免把不同模型的向量强行比较。

### 4.6 为什么还要建立概念图

向量擅长意义接近，关键词擅长词面；图能表达“这篇论文与哪些论文有可解释关系”。项目从 chunks 提取概念，并把共享概念/库内引用转成 paper edges，给 query 增加关系候选。

默认 heuristic extractor 主要抽2–4词技术短语和 RAG/LoRA 等名称，统一小写、连字符和简单单数形式。query 用同一规范，允许更多单词候选；可选 OpenAI extractor。

设N篇论文中概念c出现于df(c)篇：

```text
idf(c) = ln(N / df(c))
max_df = max(2, floor(0.1 * N))     # 0.1 可配置
```

高于 max_df 的概念过于普遍，会被排除；df=1概念可作为节点，但不能单独连接不同论文。两篇论文共享一个多词概念，或至少两个概念，才形成概念边；权重为共享概念 IDF 之和。

这让罕见而具体的共同概念比普遍词贡献更大。每篇保留 top10 概念邻居后取全局并集，最终度数可能超过10。引用关系只为库内两端加双向检索边，权重ln(N)；原始 citations 表仍保留真实方向和库外目标。

### 4.7 Louvain 社区在这里做什么

根据概念/引用形成的加权论文图，用 Louvain 将内部连接更紧的论文聚成社区：局部移动节点以提高 modularity，再聚合为更小图并重复。节点顺序固定，提高同一输入的确定性。

至少两篇的社区才输出；标签由成员支持数乘 IDF 较高的概念组成。这不是用户研究问题的直接答案，而是语料本身的结构，可通过 list_communities 查看。

**社区与子主题的区别**：社区随语料图建立；review subtopic 随问题生成。一个是预处理结构，一个是在线问题结构。

源码：[concepts.py](../src/common/surveyscout_common/concepts.py)、[graph.py](../src/data-processor/processor/graph.py)。

<a id="retrieval"></a>
## 5. Algorithm B：如何找到相关论文

### 5.1 先区分“检索候选”与“纳入综述”

retrieval 的目标是找到可能相关的候选，并按某种信号排序。relevance screening 的目标是判断论文是否直接支持研究问题的某个部分。这两步不能合并：高 cosine 可能只是同领域，关键词命中也可能只在背景提到。

独立 Search 到检索和展示就结束；完整 Review 还会对结果做主题筛选。

### 5.2 Semantic retrieval 的计算

```text
cosine(q,d) = dot(q,d) / (norm(q) * norm(d))
similarity = 1 - Chroma_cosine_distance
```

查询时先 embedding，再在 Chroma 搜索最近 chunks。为得到k篇论文，底层会多取 chunks 后按论文ID去重，每篇保留最佳片段。如果结果被同一论文多个 chunk 占据，最终篇数可能少于k。

semantic 能匹配用词不同但含义接近的文本；它不执行逐个结论的支持验证，也不保证能很好识别最新方法缩写。

### 5.3 BM25 keyword retrieval 的计算

BM25 的文档单位是每篇的标题+摘要。分词规则主要为小写英文字母/数字、去停用词与单字符；倒排表记录每个词出现在哪些论文、出现几次。

```text
IDF(t) = ln(1 + (N-df(t)+0.5)/(df(t)+0.5))

BM25(q,d) = Σ IDF(t) × tf(t,d)×(k1+1)
                    / (tf(t,d)+k1×(1-b+b×len(d)/avglen))

k1=1.5，b=0.75
```

含义是：罕见词更有区分度；重复出现会加分，但收益递减；长文档不能只因词更多就无限占优势。具体 benchmark 或方法名常适合这种匹配。

BM25 index 首次查询从 SQL 建在进程内；当前没有独立 Elasticsearch。grep 是另一种工具，搜索 Markdown 全条目，作用与 BM25 不同。

### 5.4 Hybrid retrieval：用名次融合，而不是硬加不同分数

hybrid 各取 `max(2*k,20)` 篇 semantic 和 keyword 候选，按 Reciprocal Rank Fusion 组合：

```text
RRF(paper) = Σ 1/(60+rank_in_signal)
```

教学示例，名次从1开始：

| 论文 | semantic名次 | keyword名次 | RRF近似值 |
|---|---:|---:|---:|
| A | 1 | 未进入候选 | 0.01639 |
| B | 3 | 2 | 0.03200 |
| C | 未进入候选 | 1 | 0.01639 |

论文B同时被两个信号找到，融合后超过只有一个信号支持的第一名。这是组合互补信号的策略，不是证明B语义上必然更正确。

RRF 没有要求 BM25 和 cosine 在同一尺度；约0.03的小分数正常，不能按百分数解释。hybrid 还为词匹配独有候选补算 semantic similarity，供后续判断和展示。

### 5.5 Graph retrieval 的四路融合

graph 不是简单地“查 citation 后拼上结果”，而是：

1. 获取 semantic、BM25 和 query concept 的候选，各池深度为 `max(3*k,20)`。
2. concept ranking 按命中概念的 IDF 求和，并要求具体性。
3. 融合这三路，取前5篇作为 seeds。
4. 从 seeds 沿 paper_edges 走一跳，对邻居累加 `edge_weight/(1+seed_rank_zero_based)`。
5. 得到 graph ranking，再与前三路一起RRF。
6. 返回前k篇及最佳 snippet、signals、concepts、related_to。

较早种子的邻居得到更大贡献。关闭 expand_graph 时仍有 semantic+keyword+concept，只是不跟一跳关系。

provenance 让用户可以解释结果：“这篇由关键词和概念找到”“它与某个 seed 有图关系”。这比只展示一个无法解释的小数更便于分析，但关系本身也可能噪声较大。

### 5.6 过滤、别名与数量的细节

| 细节 | 实际行为 |
|---|---|
| year_min/year_max | inclusive 首版年份过滤 |
| search categories | 匹配 primary_category |
| filter_papers(category) | 匹配全部分类关联，可含副分类 |
| vector | semantic 的兼容拼法 |
| hybrid expand_citations=true | 从前三种子跟 cites/cited_by，邻居追加，结果数可能超过k |
| graph expand_graph=true | 一跳图作为ranking融合，最终通常按k截取 |
| 图中论文缺对应向量 | 不能保证能作为正常有证据结果返回 |

各图分支与扩展执行相同过滤，避免跟邻居绕过年份限制。year_max只筛发布时间，不能还原某篇论文当年的摘要版本。

### 5.7 四种分数不能混淆

| 值 | 表达什么 | 不表达什么 |
|---|---|---|
| similarity | 向量方向接近程度 | 经本项目校准的纳入概率 |
| BM25 | 词匹配强度 | 跨任意query可直接比较的概率 |
| RRF score | 多个候选排名的共同支持 | 答案正确率 |
| relevance probability | decider对paper-topic的判断 | 已经实测校准的事实置信度 |

源码：[keyword.py](../src/mcp-service/mcp_server/keyword.py)、[Library.retrieve/hybrid_search/graph_search](../src/mcp-service/mcp_server/library.py)。

<a id="review"></a>
## 6. Algorithm C：如何组织一次完整综述

### 6.1 Harness 控制流程，模型提供受约束的判断

系统并非把“请写综述”一次发给LLM就结束。代码掌握当前阶段、工具白名单、候选队列、计数、预算、checkpoint和停止条件；模型负责规划、相关性、仲裁、摘要和文字综合。

```mermaid
flowchart TD
    Q[问题与约束] --> P[规划子主题和queries]
    P --> S[优先搜索覆盖薄弱主题]
    S --> C[筛选每个paper-topic pair]
    C --> A{接受 / 拒绝 / 不确定}
    A -->|不确定| J[仲裁]
    J --> K[纳入或拒绝]
    A -->|接受| K
    K --> CARD[复用或生成Card / 更新归属]
    CARD --> V[计算coverage和novelty]
    V --> R{继续还是停止}
    R -->|补搜| RP[新query / grep / 引用lead]
    RP --> S
    R -->|停止| SY[每主题综合cards与证据]
    SY --> VC[引用ID白名单检查]
    VC --> OUT[Report]
```

下面用步骤解释其输入、输出和边界。

### 6.2 Step 1：冻结数据与选择记忆

开始或恢复时获取 library_stats，保存source_version。graph review另保存graph_version为retrieval_version；变化时拒绝继续混用。

然后选择同项目、同问题范围、有效源版本的记忆。旧finding需要检查来源；当前显式约束优先。这样一次任务不会因服务重启就忘记先前采用了什么设置。

### 6.3 Step 2：Planner 将问题变成搜索计划

planner的输出是多个Subtopic，每个有ID、名称、描述、queries。schema允许2–6个主题、每个1–3个query，prompt建议3–6个。

例如问题是“长上下文检索如何评估”，模型可能提出“评测数据”“检索方法”“长度和噪声影响”等维度；这是教学例子，真实主题取决于实际模型输出，不是硬编码分类。

offline planner按问题子句生成Overview和少量主题，不具有同等语义规划能力。主题生成质量决定后续覆盖统计的意义，主题分得不好，数量再均衡也不能保证回答完整。

源码：[planner.py](../src/api-service/api/harness/planner.py)。

### 6.4 Step 3：选择主题、检索并持久化候选队列

当前实现优先选择accepted较少且仍有query的主题，执行一条query。返回论文去重后先写pending，而不是拿到结果立刻把全部工作藏在内存中。

每个主题有自己的seen_by_subtopic；同一论文在另一个主题中仍可能值得判断。全局cards只保留一份论文，避免储存重复摘要。

简化伪代码，说明核心机制而不是逐行复制实现：

```python
subtopic = least_covered_topic_with_queries()
hits = retrieve(subtopic.next_query, filters, mode)
candidates = remove_seen_for_this_topic(hits)
checkpoint_pending_queue(candidates)
for paper in candidates:
    judge_open_topic_pairs(paper)
    card_once_if_accepted(paper)
    checkpoint_progress()
```

当唯一card数已达max_cards时，新论文不能继续增加，但已有card仍可以补充其他主题归属。

### 6.5 Step 4：筛选的是paper-topic pair

论文可能整体与问题有关，但只支持某一部分。系统把每个判断存为 `(subtopic_id,paper_id)`，而不是“第一次被哪条query搜到，就永远只能属于那个主题”。

| decider | 输入/输出 | 在线行为 |
|---|---|---|
| Jev | 论文状态与每主题noul问题 → 概率 | 一篇请求可判断多个主题 |
| LLM | 论文片段、主题 → 概率、reason、evidence | 默认可批量判断多篇多主题 |
| offline | similarity → clamp到[0,1] | 没有真正的多主题语义筛选 |

默认LLM一批6篇，但最多40个open pairs，避免生成太长。缺失判断记screen_gap，按不支持处理，不能为了补齐结构而默认接受。

默认路由：

```text
p >= 0.7             → accept
p <= 0.3             → reject
0.3 < p < 0.7        → adjudicate
```

LLM仲裁更明确地判断是否直接支持该主题；offline没有LLM时在中间区按0.5中点处理。这些阈值是配置选择，不是已完成最优阈值实验的结论。

### 6.6 Step 5：Grounding 检查模型有没有引用论文自己的话

当LLM倾向接受时，要求给出标题/snippet中的连续词串。prompt要求5–25词，代码实际检查至少4词、归一化后连续匹配，不强制25词上限。

若高概率接受但quote无效，代码把概率降到两阈值中点，转去仲裁；仲裁include也必须有能匹配的quote。Jev/offline直接概率不套这条LLM-specific规则。

该检查的价值是阻止模型完全脱离当前材料给高分；它只证明词串存在。即使quote是原文，也可能与目标主题无关，不能当作语义蕴含验证。

源码：[relevance.py](../src/api-service/api/harness/relevance.py)、[workflow.ground/settle/screen_batch](../src/api-service/api/harness/workflow.py)。

### 6.7 Step 6：接受后生成或复用一张Card

先通过read_paper取库条目并注册证据。carder按以下优先级获得内容：

```text
条目已有library card → 直接复用
否则有LLM             → 根据条目生成结构化card
否则                  → snippet首句和缺省字段
```

review Card保存contribution、method、key_result、limitation、纳入分数、来源query、证据、检索signals和subtopic_ids。它与预处理PaperCard不同，后者还有setting等库摘要字段；review card更强调本次研究归属和provenance。

例如论文A支持s1和s3，只存一张A卡片，subtopic_ids=[s1,s3]，之后两个主题综合都可使用A。这比为每个主题各复制一份摘要更一致，也便于对比全局唯一论文数和归属数。

### 6.8 Step 7：Coverage与novelty决定继续搜索哪里

coverage是每个主题纳入的唯一card数：

```text
coverage(s) = count(unique paper IDs whose card belongs_to(s))
```

教学例子：A属于s1、s3，B属于s2、s3，C只属于s1，则唯一论文3篇，coverage=[2,1,2]，总归属5。这个总和超过cards数完全合理。

一轮的新颖度实际是新增接受率：

```text
novelty(s,round) = 新增accepted membership / max(1,新增候选数)
```

全局按各主题的新增计数求和后计算。假设本轮新增20个主题候选、纳入1个membership，则为0.05；默认低于0.1，记一次quiet round。连续两轮低于阈值才触发该停止条件。

这里novelty不是论文的科学创新度；coverage也不是对已知完整相关集合算出的recall。

### 6.9 Step 8：Replanner根据缺口补搜

replanner看问题、coverage表、每主题最近5条query，以及最好三篇已接受论文的ID/title，不读所有摘要。这减少重复输入，也让它更关注哪里还缺材料。

它可以提出新query、标某主题done，或提出受限lead：

| lead | 意图 | 代码检查 |
|---|---|---|
| grep | 搜一个精确名称/缩写 | 2–80字符，literal escaping，主题存在且未sparse |
| cites | 跟某已接受论文的参考文献 | ID必须已在cards中 |
| cited_by | 找引用某已接受论文的工作 | 同上 |

模型只提出动作，代码决定能否执行，并保留年份/主分类过滤。query和lead会去重。无新候选的主题可标sparse，避免继续浪费搜索。

### 6.10 Step 9：停止条件与预算分配

停止搜索的主要原因：达到max_rounds、连续两轮低novelty、replanner不再继续，或剩余调用必须留给综合。

默认RunConfig包括max_llm_calls=80、max_api_attempts=120、max_cards=60、input_token_budget=24000。前端未显式传这些时使用默认。

有卡片主题数为S，剩余逻辑LLM调用不超过S+1时，harness优先转synthesis。这是预留策略，不保证分批和重写永远够用。

| budget字段 | 实际含义 |
|---|---|
| llm_calls | 新执行的逻辑模型调用 |
| relevance_calls | 记录的paper-topic decisions，不是网络次数 |
| api_attempts | 当前精细计数主要接入DeepSeek实际HTTP尝试 |
| input_tokens/output_tokens | DeepSeek返回usage累加，不覆盖所有provider账单 |
| tool_calls | 文献工具访问 |

预处理embedding、卡片和图概念若用付费模型，不属于某次review预算。

### 6.11 Step 10：ContextBuilder控制模型实际看见什么

每次workflow LLM调用先构建system+user两条message：system放应用边界和角色任务，user放JSON参考材料。Builder带上有效用户约束，标记原文/摘要/推断，筛选适用记忆，并记录选入和排除原因。

| 角色 | 核心材料 |
|---|---|
| planner/replanner | 问题、coverage、必要标题ID |
| relevance | 当前候选/候选批次和目标主题 |
| carder | 一篇条目 |
| synthesizer | 当前主题cards与原始摘要 |

输入上限按UTF-8字节数加每message32进行保守估算，不是精确tokenizer。可选历史材料超限则不加入；必需材料不静默截断。源文本已在prompt中时避免再完整重复一次。

综合太大时按整篇论文二分，保存分区，分别生成后拼接；单篇仍过大时needs_split。分批之间没有额外全局对照生成，报告的跨批比较能力因此有限。

源码：[context.py](../src/api-service/api/harness/context.py)、[workflow.synthesis_batch](../src/api-service/api/harness/workflow.py)。

### 6.12 Step 11：综合与citation-ID verifier

每个有card的主题生成一个section。LLM得到该主题cards和对应证据，要求只引用允许的arxiv_id。没有card的主题保留coverage=0，但不强制写空章节。

代码用regex找引用ID，检查是否在本节允许集合：第一次发现非法ID请求一次重写；最后仍非法则移除并记录removed_citations。检查是主题级，不仅仅“全库里存在就可以引”。

例如本节允许A/B，模型写了C，即使C在库里，只要没有为该节接受，也不属于允许引用。前端之后只展示结果和链接，不再决定引用有效性。

该机制没有验证每一句结论是否被摘要支持，删除ID也不会自动删除整条主张，所以它是citation-ID validation，不是自动事实证明。

### 6.13 Step 12：完成、部分报告和可恢复失败

| 结果 | 算法含义 | 前端体验 |
|---|---|---|
| done | 按当前问题、停止规则和配置完成 | 展示报告并允许导出 |
| partial | 调用预算耗尽，保留已写章节，其他可用摘取列表 | 提醒partial，可增预算恢复 |
| needs_split | 必需上下文仍过大 | 调整输入预算/任务范围后恢复 |
| failed | provider/工具/存储或版本等失败 | 显示error，条件修复后再试 |
| interrupted | worker停止或过期lease恢复 | 从保存步骤继续 |

done不等于已穷尽全部领域文献；partial也不能因为有一段可读文本就声称已完成完整模型综述。系统保留written_by和partial，便于区分模型综合与extractive fallback。

整个主循环和错误处理位于 [workflow.py](../src/api-service/api/harness/workflow.py)，`loop.py`只是兼容导出。

<a id="example"></a>
## 7. 完整例子：一次操作经过前后端和算法

以下以“长上下文检索如何评估”为问题说明跨层协作。子主题、候选A/B和计数是教学推演，不声称是仓库里某个真实run的输出。

### 7.1 用户输入与Frontend动作

用户在New review输入问题，保留graph模式，选择3轮、截至2024年和cs.CL。前端把表单变成JSON，禁用Start按钮，发POST /reviews。

Backend补齐调用预算等默认值，生成run_id并持久化。响应示意为：

```json
{"run_id":"a1b2c3d4e5f6","status":"running"}
```

Frontend跳到/runs/a1b2c3d4e5f6，开始轮询。这时用户看到的可能还是零张卡片，因为任务已启动但算法尚未找到并接受论文。

### 7.2 Backend启动研究，算法产生计划

API后台打开MCP session，Harness读取library_stats冻结版本。Planner提出s1“评测数据”、s2“检索方法”、s3“长上下文干扰”等示意主题，并为每个生成queries。

新的RunState保存后，下一次轮询让Frontend展示主题列表和phase=search。页面并不是自己依据用户文本猜了三个主题。

### 7.3 第一条query怎样得到候选

s1的query发给search_papers(mode=graph)。MCP计算query embedding，做semantic、BM25、concept匹配，融合取seeds，再跟一跳图并融合。

假设得到论文A/B/C，返回各自片段与signals。API把候选队列写pending，再开始筛选。即使进程在筛选第二篇时停止，也有记录知道这条query已经执行、还有谁没处理完。

### 7.4 为什么一篇候选会增加多个主题的coverage

假设论文A对s1判断为0.9、有有效quote；对s2为0.2；对s3为0.55，仲裁后认为支持且quote有效。A于是属于s1和s3。

系统只生成一张A Card，记录两个memberships。前端Accepted papers增加1，s1和s3条形计数各增加1。这里不是重复论文，也不是统计错误。

### 7.5 Replanner如何看到缺口

假设一轮结束后accepted为[3,0,2]。Replanner看到s2没有接受论文，会考虑换query，或从某已接受论文跟引用。它不是再把所有摘要读一遍，也不能任意下载库外论文纳入。

下一次得到新候选仍要经过筛选，不会因为某篇是“被好论文引用的”就自动接受。直到无有效query、低收益达到条件、轮数上限或报告预算需要保留，才转综合。

### 7.6 报告怎样回到页面

Harness按主题cards生成章节和检查引用，逐节保存。Frontend轮询得到report后展示内容；若status=done停止轮询。用户点Export .md/.bib，浏览器根据当前状态生成文件。

如果预算先耗尽，Backend返回partial状态与已保存报告；Frontend显示部分报告提示和增预算按钮。用户授权的预算变更提交到resume，Backend验证后继续同一run，而非丢掉原账本从头来。

### 7.7 整条链路的时序

```mermaid
sequenceDiagram
    participant U as 用户
    participant F as Frontend
    participant A as API / RunStore
    participant H as Harness
    participant M as MCP / Library
    participant L as LLM / Decider
    participant DB as PostgreSQL
    U->>F: 输入问题并开始
    F->>A: POST /reviews
    A->>DB: 保存run与lease
    A-->>F: 202 + run_id
    A->>H: 后台执行
    H->>M: library_stats / 源版本
    H->>L: 规划子主题与query
    loop 搜索和筛选
        H->>M: search_papers或lead
        M-->>H: 候选及证据片段
        H->>DB: 保存pending
        H->>L: 筛选 / 必要时仲裁
        H->>M: read_paper
        H->>DB: cards / decisions / checkpoint
    end
    H->>L: 各主题综合
    H->>H: 引用ID检查
    H->>DB: 保存report和终态
    F->>A: GET /reviews/id 轮询
    A->>DB: 读取最新状态
    A-->>F: RunState与report
    F-->>U: 展示 / 导出
```

图中轮询在实际执行期间反复发生；为了易读只画出一次读取，不表示必须等报告完成前端才能看中间过程。

### 7.8 用仓库真实样本检查处理链路

如果想从示意走到可核验材料，可以看 [sample/README.md](evidence/sample/README.md)：论文2412.20993从raw记录、S2引用、Markdown、chunks、MiniLM向量节选到hybrid搜索都有文件。

这是2026-10-20的历史fresh-clone样本，适合解释“数据怎样变成检索上下文”。它不是上面教学review的真实结果，也不代表当前本机一定有相同数据。当前演示时应先看/status再引用实际版本和计数。

<a id="decisions"></a>
## 8. 设计选择、能力边界与验证

### 8.1 为什么这样分工

| 选择 | 目的 | 当前取舍 |
|---|---|---|
| Frontend只调API | 集中后端规则和秘密 | 浏览器需正确API地址与CORS |
| 长任务返回run_id | 用户能尽快进入可观察进度页 | 当前依赖API进程内task，非独立队列 |
| MCP统一读文献 | 算法与存储解耦，外部客户端可复用 | 增加一次服务边界与连接管理 |
| 文件+SQL+向量 | 同时支持阅读、关系和语义查询 | 多份索引需版本一致 |
| 混合/图检索 | 利用意义、精确词和关系互补 | 信号多不自动等于准确率更高 |
| 主题级筛选与coverage | 避免只搜到问题某一方面 | plan质量和筛选质量仍影响结果 |
| 一篇card多归属 | 省重复摘要且保持跨主题一致 | 需区分唯一论文数和membership数 |
| checkpoint和lease | 失败可恢复、防旧worker覆盖 | 不能消除不确定的外部重复计费 |
| 原文与摘要分层 | 便于检查证据来源 | 当前仍无主张级事实验证 |

### 8.2 三层分别做到哪里

**Frontend** 已实现可用搜索/综述界面、进度、恢复和导出。它不是完整研究工作台：没有完整记忆管理UI，没有WebSocket流式生成，没有完善的离线重连和独立自动化前端测试。

**Backend** 已实现持久化任务、工具、数据和模型边界。当前没有用户鉴权、生产任务队列、数据库迁移平台或完整云运维；index文件、SQL和Chroma之间没有统一事务，运行中重建可能产生短暂不一致。

**Algorithm** 已实现多路检索、可控综述循环和字面/ID检查。当前主要基于摘要，不读取完整论文，不训练自己的基础模型，未完成gold-set效果基准，不能把coverage或引用ID合法当作事实准确性证明。

这些边界应随实现一起解释，因为它们决定用户能从结果推断什么。例如一份done报告说明流程完成，并不说明研究领域已被全面覆盖；一次测试通过说明代码行为符合测试，不说明LLM文字结论一定正确。

### 8.3 默认无key模式到底能做什么

auto在没有云key时选择offline generation/relevance；本地MiniLM、heuristic cards/概念、规则规划和摘取式报告可跑。首次采集、构建和模型下载仍要网络。

offline筛选借用检索similarity，不具备完整多主题语义判断。keyword-only结果缺少正常semantic similarity时，offline路径可能很保守。不能把这种演示行为与配置了有效LLM/Jev的完整路径混同。

### 8.4 哪些证据支持本文

- 本文逐项核对页面、API、MCP、processor和harness源码，链接指向对应文件。
- 仓库六套Python/配置测试覆盖参数、检索、topic membership、预算、记忆、恢复和引用等行为；前一轮2026-10-24验证共246通过，日志见 [technical_document_verification_20261024.txt](evidence/technical_document_verification_20261024.txt)。本轮仅增加说明文档，不把该记录称为新的一次执行。
- 历史真实数据/模型运行见 [evidence/README.md](evidence/README.md)，不同日期、500篇/15篇语料和offline/cloud provider证据须分开解释。
- 本文中的教学概率、A/B/C论文与coverage演算用于解释机制，不构成性能实验。

Frontend没有独立自动化测试不代表其行为都未经检查；但源码阅读和历史截图也不能替代浏览器端功能回归、真实API联调和可访问性测试。

<a id="reading"></a>
## 9. 读代码顺序和答辩表述

### 9.1 沿一次用户操作阅读，最容易看清分工

| 顺序 | 文件 | 看懂什么 |
|---:|---|---|
| 1 | [frontend page.jsx](../src/frontend-app/src/app/page.jsx) | 用户能提供哪些参数，提交后去哪里 |
| 2 | [frontend api.js](../src/frontend-app/src/lib/api.js) | 请求方法、地址和错误怎么传 |
| 3 | [reviews router](../src/api-service/api/routers/reviews.py) | 创建、查询、恢复的HTTP契约 |
| 4 | [RunStore](../src/api-service/api/runs.py) | run怎样落库、启动和恢复 |
| 5 | [contracts](../src/api-service/api/harness/contracts.py) | 前后端与算法共享的状态对象 |
| 6 | [Harness workflow](../src/api-service/api/harness/workflow.py) | 研究循环和停止逻辑 |
| 7 | [planner](../src/api-service/api/harness/planner.py)、[relevance](../src/api-service/api/harness/relevance.py) | 计划、筛选、仲裁的模型输入输出 |
| 8 | [MCP server](../src/mcp-service/mcp_server/server.py)、[Library](../src/mcp-service/mcp_server/library.py) | 工具到真实检索的映射 |
| 9 | [keyword](../src/mcp-service/mcp_server/keyword.py)、[processor graph](../src/data-processor/processor/graph.py) | BM25/RRF与图算法 |
| 10 | [context](../src/api-service/api/harness/context.py)、[storage](../src/api-service/api/storage.py) | 证据选择、预算、持久化一致性 |
| 11 | [synthesizer](../src/api-service/api/harness/synthesizer.py) | 章节生成契约和ID校验 |
| 12 | [frontend run page](../src/frontend-app/src/app/runs/[id]/page.jsx) | 状态怎样重新成为界面与下载文件 |

数据来源问题再往前读collector → processor.cli → chunking/indexing。部署问题看 [Docker详细章节](technical_document_zh.md#s18)。

### 9.2 三段可以直接用于答辩的表述

**Frontend：** 我们用Next.js和React做了两条用户路径：单次文献搜索，以及多轮文献综述。首页将问题和过滤条件发给API；任务页根据run_id轮询后端快照，把主题覆盖、接受论文、预算、日志和报告呈现出来，并支持恢复任务和浏览器本地导出。前端负责交互与解释状态，研究判断在后端执行。

**Backend：** 我们把数据准备、文献工具和用户API分成不同服务。FastAPI校验请求，创建持久化run，在后台执行harness；MCP统一访问Markdown、PostgreSQL和Chroma。数据库保存任务、证据、上下文和项目记忆，checkpoint与lease使失败后可继续，并防止过期worker覆盖新状态。

**Algorithm：** 我们先把标题摘要转换为结构化卡片、chunks、向量和概念图。查询时用semantic、BM25及可选概念/图信号融合找候选；review再按paper-topic pair筛选和仲裁，一张论文卡片可支持多个主题。覆盖和新增接受率指导补搜，预算约束决定停止，最后按主题综合并检查引用ID。我们验证的是结构、词串和允许引用，尚未实现逐条科学结论的事实蕴含验证。

### 9.3 一个功能由谁完成：快速对照

| 用户看到的功能 | Frontend | Backend | Algorithm |
|---|---|---|---|
| 开始review | 收集输入、禁用按钮、跳转 | 校验、建run、持久化、启动 | 规划和执行研究循环 |
| 搜索结果 | 展示标题、评分和来源 | API转MCP、组context | semantic/BM25/RRF/graph |
| 主题覆盖图 | 按accepted数画条形 | 返回状态快照 | 按card memberships计算coverage |
| 为什么接受论文 | 显示首分数、主题和贡献 | 保存decisions/evidence | decider、阈值、仲裁、quote检查 |
| 研究日志 | 展示events | 保存和返回events | 搜索/停止等关键点产生日志 |
| 恢复任务 | 选择预算、点击恢复 | 校验lease/模型/状态、重启task | 复用完成步骤、继续原阶段 |
| 带引用报告 | 展示文本与arXiv链接 | 保存Report、返回run | 综合、一次重写、ID白名单 |
| 导出md/bib | 浏览器生成文件 | 提供已有状态数据 | 不会因下载而重跑研究 |

准备问答时，可先指出所属层，再解释该层收到什么、产出什么、由哪个文件实现，最后说明结果能证明到哪里。这样比把整个项目笼统称作“一个RAG模型”更准确。
