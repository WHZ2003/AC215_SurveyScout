# SurveyScout 技术答辩：100 个问题与回答

> 对应 `milestone2`，commit `d7ed2d4`，2026-10-24。详细机制、命令、配置和源码链接见 [完整技术文档](technical_document_zh.md)。回答描述当前代码；历史运行数字不代表当前机器状态。

| 题号 | 主题 |
|---|---|
| [Q01–Q10](#project) | 定位、架构和实现范围 |
| [Q11–Q20](#data) | 数据、版本和卡片 |
| [Q21–Q30](#retrieval) | 分块、embedding、混合检索 |
| [Q31–Q40](#graph) | 图、社区和过滤 |
| [Q41–Q50](#interfaces) | MCP 与 API |
| [Q51–Q60](#workflow) | 综述流程、相关性和预算 |
| [Q61–Q70](#memory) | 上下文、记忆和恢复 |
| [Q71–Q80](#docker) | Docker 构建、网络和卷 |
| [Q81–Q90](#operations) | 部署、provider、故障排查 |
| [Q91–Q100](#evaluation) | 测试、质量、评估和扩展 |

<a id="project"></a>
## 定位与架构

### Q01. 用一句话介绍这个项目？

SurveyScout 是一个在版本化 arXiv 文献库上运行的、跟踪子主题覆盖情况的文献综述 harness，组合 MCP 检索、相关性筛选、结构化卡片、补搜、引用 ID 校验和可恢复研究状态。

### Q02. 项目解决什么问题？

一次 top-k 搜索难以覆盖复杂问题的多个方面。系统把问题拆成主题，跟踪每个主题纳入了哪些论文，再对缺口补搜；同时记录预算、证据和状态，让过程可检查、可恢复。

### Q03. 核心贡献是什么？

是围绕模型构建的工作流和工程控制：覆盖驱动搜索、paper-topic 判断、工具边界、证据分层、预算和检查点。没有训练自有基础模型，也没有完成证明优于所有 baseline 的正式实验。

### Q04. “两个 agent systems”分别是什么？

第一个是 processor 维护文献库和可复用卡片/索引；第二个是在线 review harness。它们是职责划分，实际实现以批处理、确定状态机和模型调用为主，不是多个自主代理进程自由讨论。

### Q05. 主要服务有哪些？

collector、processor、MCP、API、frontend，加 PostgreSQL 和 Chroma，共七个默认 Compose 服务。collector/processor 是 job，其他五个常驻；DVC 和 retrieval-example 是两个 tools 服务。

### Q06. 为什么 PostgreSQL 和 Chroma 都要用？

PostgreSQL 保存结构化元数据、关系图和研究状态，适合过滤、关联和事务；Chroma 保存 chunk vectors，做近邻搜索。文件库支持人读、grep 和重建来源，三者职责不同。

### Q07. API 为什么经过 MCP 而不直接查向量库？

MCP 把存储访问封装成统一工具，使 review harness 和外部 baseline 使用相同语料与工具。API 只直接管理自己的 run/memory 表；文献检索和读取统一走 MCP。

### Q08. 当前有哪些真正实现的模型能力？

本地 MiniLM embedding，DeepSeek/Gemini/OpenAI 结构化生成，Jev/LLM 相关性判断，以及无云生成模型的 offline 路径。卡片和概念可选 heuristic 或 OpenAI。没有训练和部署自有 relevance model。

### Q09. 哪些目录只是占位？

model-training、ml-workflow、model-deploy、deployment 当前主要只有 README，描述未来 gold set、训练、W&B、Vertex Pipeline、Cloud Run/GKE/Pulumi。不能把这些规划说成已经部署。

### Q10. 主要技术栈是什么？

Python 3.12、uv、Pydantic、SQLAlchemy Core、PostgreSQL 16、Chroma、FastMCP、FastAPI/uvicorn、Next.js 14/React 18、Docker Compose 和 DVC/GCS 配置。精确 Python/Node 包版本看各自 lock。

源码与展开：[技术文档 1–4](technical_document_zh.md#s1)。

<a id="data"></a>
## 数据与处理

### Q11. 数据从哪里来？默认多大？

默认 arXiv API 采集 cs.CL/cs.LG、2024 年首次提交的最多 500 篇，按提交日期倒序。Semantic Scholar 补引用关系。另支持读取已下载的 Kaggle arXiv metadata JSONL；不自动下载该文件。

### Q12. 500 篇是随机抽样吗？

不是。arXiv API 使用 sortBy=submittedDate、sortOrder=descending，所以是条件内最新的最多 500 篇，有明显时间和分类选择偏差。它不能代表整个研究领域或所有年份。

### Q13. 系统是否读取论文全文？

当前主要读标题、摘要和元数据，没有 PDF 下载/全文解析。read_paper 的“完整”指 Markdown 库条目，其中也有卡片和库内引用，不是整篇 PDF。

### Q14. 如何处理 arXiv ID 和重复数据？

共享 normalize_arxiv_id 去前缀、URL、PDF 后缀及版本号。write_papers 按统一 ID 去重、保留首次遇到记录，再按 ID 排序；旧式含斜杠 ID 在文件名中换成下划线。

### Q15. arXiv 和 S2 的重试机制一样吗？

不一样。arXiv 默认每页三次尝试，pause 按 attempt 线性增长；S2 默认一批 100 篇、最多六次，指数退避并考虑 Retry-After，最长暂停 60 秒。具体公式见采集章节。

### Q16. S2 失败会让整个程序不能运行吗？

all 中把引用作为可选增强，S2 失败仍保留论文快照。失败批次记录 missing.txt/papers_failed，下次补采；返回 null 的未知论文不等于网络失败，未必进入 missing 列表。

### Q17. 重启会重新采集和计算所有向量吗？

通常不会。采集参数一致默认复用 LATEST；chunk/embedding 按 manifest 参数复用，Chroma 再查 collection 和数量。但 SQL index-db 仍重载，且缓存不是每次完整验证文件内容；刷新上游需 force。

### Q18. manifest、Git、DVC 各管什么？

manifest 记录应用数据版本/血缘并控制阶段缓存；Git 管代码和小配置；DVC 用指针关联大数据内容与远端存储。当前有 GCS remote 配置，没有已提交的语料 .dvc 指针，不能保证 clone 后直接 pull 到演示数据。

### Q19. 论文卡片有什么字段？怎么生成？

预处理卡片包含 contribution、method、setting、key_result、limitation、generated_by。默认 heuristic 选摘要句子，可选 OpenAI 或 none；缺乏依据填 Not stated in the abstract。review 卡片还加 membership、相关性和证据引用。

### Q20. 为什么预先生成卡片？有什么风险？

多次 review 可复用结构化摘要，省调用和上下文。风险是摘要本身信息有限、heuristic 选句不准，模型卡片也可能错误；所以卡片标衍生摘要和 unverified，综合尽量同时提供原始摘要。

源码与展开：[技术文档 5–6](technical_document_zh.md#s5)、[版本章节](technical_document_zh.md#s21)。

<a id="retrieval"></a>
## 分块、向量与混合检索

### Q21. 向量化的文本包含卡片吗？

不包含。PaperRecord.text_for_embedding 返回标题加摘要。卡片、作者行、引用行不是默认 embedding 输入，因此只补引用或改卡片时可以复用相同的标题摘要向量。

### Q22. 有哪些 chunking 方法？默认单位是什么？

char、recursive、semantic，默认 recursive，size=1000、overlap=100，单位都是字符。recursive 优先段落、行、句子、词，再降到字符；不能把 size 说成 1000 tokens。

### Q23. semantic chunking 如何决定分界？

将每句与左右各一个邻句一起 embedding，计算相邻窗口 cosine distance，在高于第 95 百分位处切分；组太长再 recursive。不足三句回退 recursive，分块也会产生额外 embedding 工作。

### Q24. 默认 embedding 模型为什么能本机运行？

使用 Chroma 提供的 ONNX all-MiniLM-L6-v2，384 维，CPU 可运行，首次需下载约 80MB 模型。它负责检索向量，不是生成报告的语言模型。

### Q25. 其他 embedder 有什么区别？

OpenAI text-embedding-3-small 为 1536 维；Vertex gemini-embedding-001 配成 256 维；hashing 默认 256 维、无下载，只捕获词面重合。改变模型需重建匹配的索引，不能混用不同向量空间。

### Q26. 如何保证 query 与 document 用同一个模型？

共享 embedding factory。processor 把 embedder 写入 index/collection metadata，MCP 从 index 选择 query 模型并验证 collection 的 embedder 标识；不匹配则报库未准备好。

### Q27. semantic search 返回 chunk 还是 paper？

先检索 chunks，再按 arxiv_id 去重，每篇保留最佳 chunk。为取 k 篇会过取 chunk 候选，但若很多 chunk 属于同论文，最终仍可能少于 k。

### Q28. 为什么增加 BM25？

向量可能模糊缩写、方法名和 benchmark 名称；BM25 捕获精确词面。当前在标题摘要上分词、去停用词，使用 k1=1.5、b=0.75 的内存倒排索引。

### Q29. hybrid 如何合并分数？

使用 RRF：每个 ranking 为论文加 1/(60+rank)，而不是直接相加 BM25 与 cosine。两边第一名约 0.03279，因此小的 score 不表示“相关概率只有 3%”。

### Q30. 相似度、融合分数和相关概率有什么区别？

similarity 衡量向量接近，BM25 是词匹配，RRF 是排名融合，probability 是筛选器判断。前三者都不是经过本项目校准的相关概率；offline decider 借 similarity 只是演示启发式。

源码与展开：[技术文档 7](technical_document_zh.md#s7)、[检索章节](technical_document_zh.md#s9)。

<a id="graph"></a>
## 图与过滤

### Q31. 图存在哪里？是否是 Neo4j GraphRAG？

图存于 PostgreSQL 的 concepts、paper_concepts、paper_edges、communities、paper_communities 五张表。没有 Neo4j、独立图 embedding 或完整的大规模 GraphRAG 社区摘要生成系统。

### Q32. 概念怎样提取和统一？

默认在停用词/标点处切分，取 2–4 词短语及 RAG/LoRA 等名称；转小写、简单单数化、连字符统一。query 允许更多单词候选；可选 OpenAI extractor，失败 chunk 回退 heuristic。

### Q33. 为什么过滤高 document-frequency 的概念？

过于普遍的概念会让大量无关论文互相连接。默认只保留 df<=max(2,floor(0.1*N)) 的概念，权重用 ln(N/df)；至少出现在两篇的概念才用于连接论文。

### Q34. 两篇论文怎么连边？邻居真的最多十个吗？

共享一个多词概念或至少两个概念时可建边，权重为共享概念 IDF 之和。每节点取 top10 后取全局并集，所以最终度数可能超过十；引用关系还另加边。

### Q35. citations 表和图里的 citation 边有什么不同？

citations 保留原始有向引用，目标可在库外。paper_edges 只连库内论文，citation 关系两向写入，权重 ln(N)，用于图检索和社区；不能据此把原始引用说成无向。

### Q36. graph 模式的四路信号是什么？

semantic、keyword、concept、graph。先融合前三路取前五篇种子，沿论文边走一跳得到 graph ranking，再四路 RRF。每个结果保存 signals、匹配 concepts、related_to。

### Q37. graph 扩展会绕过年份或分类限制吗？

设计上不会，各分支与扩展使用一致的 metadata filters。replanner 的 citation/grep lead 也读取条目后再查年份和主分类；但 year_max 不能还原历史摘要版本。

### Q38. 社区怎么产生？与综述子主题一样吗？

固定顺序 Louvain 按 modularity 聚类，至少两篇才输出社区，以典型概念标名。社区是预处理得到的语料分组；subtopic 是 planner 为当前问题生成的维度，两者不能混称。

### Q39. graph_available=true 能保证图有效吗？

不能。该函数检查五张表存在，不要求有足够边或语义质量好。graph review 还要求 graph_version；排查时应看实际计数、manifest 和数据一致性。

### Q40. search categories 与 filter_papers(category) 一样吗？

不一样。四种 search 的 categories 匹配 primary_category；filter_papers 的 category 匹配所有分类关联，包括副分类。差异会导致同一条件下可见论文集合不同。

源码与展开：[技术文档 8–10](technical_document_zh.md#s8)。

<a id="interfaces"></a>
## MCP 与 HTTP

### Q41. 当前一共几个 MCP 工具？

八个：search_papers、graph_search、list_communities、grep_papers、read_paper、filter_papers、get_neighbors、library_stats。graph_search 是兼容入口；HTTP /health 不算工具。旧文档的六个是历史口径。

### Q42. MCP 如何连接？与 REST API 有何区别？

MCP endpoint 是 8080/mcp，使用 Streamable HTTP 工具协议；REST API 在 9000，供前端发普通 JSON 请求。MCP endpoint 不是一个可以直接当普通网页浏览的页面。

### Q43. grep 和 keyword search 为什么都保留？

keyword 是标题摘要 BM25；grep 在完整 Markdown 条目匹配正则，可找到作者、ID、卡片、引用行并给行号。grep 正则最长 200 字符，无效正则转 literal；长度限制不能消除所有 ReDoS 风险。

### Q44. get_neighbors 能返回什么？

cites、cited_by、coauthors、related。cites 可能返回库外论文，用 in_library 标注；related 是共享概念关系；coauthors 基于相同作者名，不保证作者身份已消歧。

### Q45. MCP 检索到一半索引变了怎么办？

每次工具获取 Library 时查 index.json version，变化就重开连接和缓存。但 collection 重建不是多存储原子切换，仍可能短暂不可用；review 另检查源版本，不能说完全零停机。

### Q46. /search 会给出模型生成的回答吗？

不会。POST /api/v1/search 调 MCP，返回论文结果和格式化 context，没有综合生成。用户要完整综述需 POST /reviews，再轮询 RunState。

### Q47. 如何证明 review 成功？HTTP 202 够吗？

202 只代表任务已创建。需要轮询 run，检查最终 status、error、report.partial、written_by 和预算；done 也只表示当前配置下执行完成，不证明论文选择或结论正确。

### Q48. /health 和 /status 分别证明什么？

API /health 仅证明进程及配置对象可用，不触碰文献库；/status 经 MCP 读库版本计数。MCP /health 更接近文献库准备检查，但两者都不证明真实 DeepSeek 请求成功。

### Q49. 主要参数怎样校验？

Pydantic 限制 question、query 长度、k、轮数、卡片数和预算等；search k 为 1–50，MCP search k 为 1–100。vector 在边界规范成 semantic。阈值各有范围，但当前没验证 reject<accept 的相对顺序。

### Q50. 用户如何查看记忆和实际上下文？

GET /projects/<id>/memories 看全部记忆版本，GET /reviews/<id>/contexts 看选入/排除的材料，GET /evidence/<id> 看保存源文本。当前这些接口没有身份鉴权，project 范围筛选不能替代访问控制。

源码与展开：[技术文档 10–11](technical_document_zh.md#s10)。

<a id="workflow"></a>
## 状态机、筛选与预算

### Q51. 完整综述主流程是什么？

prepare_memory/version check → plan → search 候选队列 → screen/adjudicate → card/membership → coverage/novelty → replan → synthesis → citation-ID check → done。每个安全边界保存状态，真正逻辑在 workflow.py。

### Q52. 模型可以随意执行哪些工具吗？

不能。replanner 只可提出 query 或 grep/cites/cited_by lead；代码校验主题、长度、是否重复、引用论文是否已接受，并执行过滤。不向模型开放任意 shell 或数据库写操作。

### Q53. 一篇论文能属于多个主题吗？怎样去重？

能。decisions 按 topic-paper pair 存，cards 按论文唯一，Card.subtopic_ids 保存多主题归属。max_cards 限唯一论文，不阻止已有卡片进入其他主题；coverage 总和可以大于 cards 数。

### Q54. 什么时候停止补搜？

达到 max_rounds、两轮 global novelty 低于阈值、replanner 认为停止或无可用 query，或剩余 LLM 调用需为报告预留。无新增候选的主题可被标 sparse。停止不等于领域全部覆盖。

### Q55. novelty 和 coverage 到底是什么？

coverage 是每主题接受的唯一论文数；novelty 是某轮新增 accepted membership/新增候选。不是科学创新度、真实 recall 或百分比完成度；前端条形图相对最多接受数归一化。

### Q56. relevance 的三段路由怎么做？

默认 p>=0.7 接受、p<=0.3 拒绝，中间让 LLM 仲裁。无 LLM 时中间按阈值中点决定。Jev 给 noul 概率，LLM 给结构化判断，offline 用 similarity clamp；准确性仍需标注评估。

### Q57. quote grounding 真正检查多少词？

prompt 要求 5–25 个连续词，但代码最低为四个，忽略大小写和标点，检查在 title+snippet 中连续出现，没有实现 25 词上限。LLM 高分无合格 quote 降入仲裁，Jev 直接概率不套此规则。

### Q58. 为何 batch screening？相关性调用计数代表什么？

一批默认六篇、最多四十个 paper-topic pairs，减少逐篇/逐对 LLM 成本；不确定 pairs 也可批仲裁。relevance_calls 统计记录的 pair decisions，不是网络请求数；漏判主题按不支持并记 screen_gap。

### Q59. 如何控制 token 和 LLM 成本？

max_llm_calls 限逻辑调用，DeepSeek observer 限真实尝试并累计 usage；输入由 ContextBuilder 保守估算，预留 S+1 次左右报告调用。卡片复用、batch、去重上下文和整篇分拆减少浪费；预处理成本另算。

### Q60. partial、needs_split、failed 有什么区别？

partial 是预算耗尽并保留部分/摘取报告；needs_split 是必需输入材料放不下；failed 是 provider/工具/存储/版本等错误。都可在满足原模型/版本条件下 resume；done 不能原地继续成新问题。

源码与展开：[技术文档 12–14](technical_document_zh.md#s12)。

<a id="memory"></a>
## 上下文、记忆与恢复

### Q61. 不同模型角色看到什么？

planner/replanner 看问题和 coverage、标题/ID；筛选看当前候选与主题；carder 看当前库条目；synthesizer 看该主题 cards 和源摘要。replanner 不读摘要，batch relevance 会读多篇，不能一概说筛选永远只看一篇。

### Q62. 上下文超长会不会偷偷截断？

必需材料保持完整，可选记忆超限则排除并记原因。综合按整篇论文递归二分，保存分区和完成结果；单篇仍超限就 needs_split。输入估算为 UTF-8 bytes+32/message，非精确 tokenizer。

### Q63. 记忆有哪四种？active 是否代表可信？

constraint、finding、decision、procedure。active 是生命周期状态，不等于事实已验证；当前 validator 禁止写 verified。finding 要证据，constraint 要用户来源和稳定 key，procedure 要真实运行事件。

### Q64. 不同 run 如何共享或隔离记忆？

不填 project_id 时各 run 使用独立 run:<id> 项目；显式同 project 才共享。ContextBuilder 再按项目、问题、source_version、角色、论文和状态筛选，防止把其他主题/run 的 decision 当成当前依据。

### Q65. 用户改项目约束会影响正在运行任务吗？

新建 run 时冻结继承与本次显式约束，本次值优先。后续记忆修订不会悄悄改变已存 RunConfig。项目相同 scope 的旧 constraint 标 superseded，保留历史。

### Q66. 发现冲突或源文本变化怎么处理？

同 scope finding 冲突保留双方、标 unresolved；原始 abstract/library_entry 变化可使相关 finding stale。query 命中不同 snippet 不应被当作原论文修订，所以 snippet 不触发同样的全局失效。

### Q67. EvidenceRef 和哈希证明什么？

记录 paper、source_type、内容 SHA-256、locator 和 source_kind，证明引用的是哪个版本的保存文本。locator 是字符位置，不是 PDF 页码；hash 和引用 ID 合法都不能证明科学结论真实。

### Q68. checkpoint 如何避免重复支付已完成步骤？

稳定 operation ID 关联 artifact；完成标记与结果同事务提交，恢复时命中缓存。外部 API 和数据库无分布式事务，若已计费响应未落盘就崩溃仍可能重发，不能承诺 exactly-once。

### Q69. 如何防止两个 worker 同时恢复同一任务？

SQL 原子 acquire、state_version 和 owner/lease 检查；lease=90 秒，15 秒 heartbeat，过期 worker 无权继续保存。硬杀后可能等 lease 过期再发现 interrupted；没有自动调度器替用户恢复所有任务。

### Q70. 重建索引会丢记忆吗？有哪些恢复限制？

processor 只替换文献/图表，不删四张研究状态表；但删 PG volume 会丢记忆。resume 要原模型、相关性 provider、源版本，graph 另检查图版本；预算只增不减，不能改问题重置已花成本。

源码与展开：[技术文档 14–15](technical_document_zh.md#s14)。

<a id="docker"></a>
## Docker

### Q71. Python Dockerfile 到底是几阶段？

四个 Python 应用实际有 uv、base、build、dev、run 五个命名阶段；“三阶段”指核心 build/dev/run。run 是最后阶段，默认构建目标，只有环境和业务代码；dev 加测试工具。

### Q72. 为什么锁文件先 COPY，代码后 COPY？

依赖层只在 pyproject/lock 改变时失效，只改源码能复用安装缓存。uv sync --locked 防止构建偷偷重锁。shared common 待代码 COPY 后才安装；生产 common 用非 editable。

### Q73. 为什么虚拟环境放 /opt/venv？运行时还有 uv 吗？

开发 bind mount 会覆盖 /app，放外面的 /opt/venv 不受影响。最终 run 只复制环境和业务包，没有 uv，不在启动时同步依赖，降低运行时变数；build/dev 才需要 uv。

### Q74. 哪些服务 build context 是 src，为什么？

collector、processor、MCP，因为依赖兄弟 common。API、frontend、DVC 用各自目录。Docker COPY 不能跳出 context；ignore 也以 context 根为准，不是所有镜像自动使用仓库根 ignore。

### Q75. ENTRYPOINT 和 CMD 在这里怎样配合？

collector/processor ENTRYPOINT 是 Python CLI，CMD 默认 help；Compose command all 替换 CMD，形成 python -m ... all。API 用 uvicorn CMD，retrieval-example 可替换为 Python 证据脚本。

### Q76. Compose 是怎么保证启动顺序的？

collector 成功且 PG/Chroma healthy 后 processor 开始；processor 成功后 MCP；MCP/PG healthy 后 API；API healthy 后 frontend。collector 可与数据库并行启动；job Exited(0) 是成功。

### Q77. 容器里为什么不能用 localhost:8001 找 Chroma？

容器 localhost 是自身；8001 是主机映射端口。容器内用 chromadb:8000。浏览器则通常用 localhost:9000 调 API，无法直接解析 Compose 的 api-service 服务名。

### Q78. 哪些卷保存什么？down 会不会删除？

./data 保存快照/库/处理文件，postgres_data 保存 SQL 含研究记忆，chroma_data 保存向量，model_cache 保存模型。普通 down 保留它们；down -v 删除 named volumes，可能丢任务记忆，不能用于日常重启。

### Q79. 前端为什么改 .env 后 API URL 没变？

NEXT_PUBLIC_API_URL 在 build 时内联，Compose 从 PUBLIC_API_URL 传 build ARG。需重建 frontend 镜像并 up；单纯 restart 或运行时设 env 不会重写浏览器包。还需让 API CORS 匹配前端 origin。

### Q80. 容器安全和开发模式怎样做？

业务 runtime 非 root uid1000、ports 绑 127.0.0.1、文件/凭据按需只读、ignore 排除私有数据。docker-shell.sh 用 dev 镜像和源码挂载；脚本网络名固定，且不会自动读取全部 .env。没有完整生产鉴权/TLS。

源码与展开：[技术文档 18–19](technical_document_zh.md#s18)。

<a id="operations"></a>
## 运行与故障排查

### Q81. 没有任何 API key 能演示吗？

可以，auto 会选 offline generation/relevance，MiniLM 检索、heuristic 卡片/概念、规则规划与摘取报告可运行。但首次构建、arXiv/S2 采集和模型下载仍需网络，效果不等同云模型。

### Q82. provider auto 的优先顺序是什么？

generation：DeepSeek key → Gemini key → OpenAI key → offline。relevance：Jev key → 可用云 LLM → offline。显式 cloud provider 的真实请求失败不会自动切别家或 offline，错误保持可见。

### Q83. 支持任意 OpenAI-compatible DeepSeek 地址吗？

不是。DeepSeek base URL 只允许官方 API、官方 /v1 和 OpenRouter 指定地址，以免任意主机接收 key。JSON mode 加 schema 指令后仍要本地 Pydantic 验证；endpoint/model/key 必须匹配。

### Q84. api_attempts 能直接当所有模型的账单吗？

不能。精细 attempt/usage observer 当前在 DeepSeek 路径；Gemini/OpenAI/Jev 和预处理调用没有相同完整计数。llm_calls 是逻辑调用，relevance_calls 是决策数；价格也不由仓库自动计算。

### Q85. 如何最简验证安装？

先 docker compose config --quiet，再 up --build --detach --wait，ps --all 查看状态；读 /status，再发 /search。若验证真实 cloud generation，需另外运行有界 review 并检查终态，不能只看 health。

### Q86. 构建、restart、up 分别做什么？

build 生成 image，不自动替换运行容器；restart 重启既有容器，不保证新配置进入；up 对照配置创建/重建服务。改 PUBLIC_API_URL 还要重建前端；普通 down/up 保持数据。

### Q87. 如何只跑一部分数据流水线？

用 collector 的 arxiv/kaggle/references 和 processor 的 build-library/cards/index-db/chunk/embed/load/graph。CLI 全局 --data-dir 放子命令前。操作会更新挂载数据/索引，--no-deps 仅适合上游已就绪场景。

### Q88. 为什么前端默认和 API 默认看起来不一样？

首页 New review 默认 graph、3 轮，RunConfig 默认 hybrid、4 轮；独立 Search UI 默认 hybrid、k=8。是调用方显式值覆盖服务默认，不是后端随机切模式。

### Q89. 如何备份和恢复？DVC 够吗？

用 DVC/文件备份保存 raw/library/processed；文献 SQL/Chroma 可重建。研究任务、项目记忆、上下文和保存证据在 PG，必须单独数据库备份；DVC add data 不包含标准栈 PG volume。

### Q90. 运行在 GCP VM 是否等于已经云部署？

Compose 可在配置合适的 VM 运行；仓库环境文档给过 VM 指引和隧道方案。当前没有完成的 IaC、GKE、CI/CD、Vertex Pipeline 实现，不能把可运行方法当作已验证云生产部署。

源码与展开：[技术文档 16–21](technical_document_zh.md#s16)。

<a id="evaluation"></a>
## 测试、评估与局限

### Q91. 自动化测试涵盖什么？需要外部服务吗？

common、采集、processor、MCP、API、根配置六套，覆盖算法、路由、mock provider、SQLite、预算/恢复和记忆边界。设计为不用真实 key/网络/常驻服务；不代表完成真实模型或生产环境验证。

### Q92. make test-images 会测试整个仓库吗？

只跑 collector、processor、MCP、API 四个 dev 镜像，不包含独立 common suite、根 repository suite、frontend。make test 含 common 和根；make check 再加 lint/config，pre-commit 只跑 check-fast。

### Q93. 怎样回答“到底多少测试通过”？

给出执行日期、环境、命令与日志。本次 Windows 六套共 246 条通过，详见 [验证日志](evidence/technical_document_verification_20261024.txt)；旧 graph 日志的 248 属于不同记录。测试也不能代替真实云调用验证。

### Q94. citation verifier 能完全防止幻觉吗？

不能。它对识别出的 arXiv 方括号引用做章节允许 ID 检查，不做 claim entailment，移掉非法 ID 也不自动删相关主张。quote 检查只是字面匹配，卡片和 finding 仍 unverified。

### Q95. 是否已经证明优于普通 RAG/Codex？

没有完成正式 gold-set benchmark。仓库有部分历史真实运行和行为对照；计划比较 B0、B1、同 MCP 的 Codex、完整 harness 及 ablations。公平比较须控制语料、预算、问题和评估协议。

### Q96. gold set 计划怎么构建？为什么要 year_max？

用 survey 的引用中在库内的论文作参考集合，survey 的年份限制候选时间，计算 precision/recall 等。year_max 只按首发年过滤，最新摘要可能已更新，不能宣称严格历史信息隔离。

### Q97. 历史 500 篇演示的重要数字是什么？

2026-10-20 fresh clone 记录为 500 篇、500 卡、1138 chunks、15903 S2 引用、其中库内引用11、27157概念、3264 graph_links、14社区。它们不等于当前机器数据，也不能混用 15 篇集成证据。

### Q98. 扩到几十万篇主要会卡在哪里？

内存 BM25、逐文件 grep、多阶段一次读入、同概念论文两两配对、同步 DB/embedding 以及 API 内 asyncio task。需要增量/流式处理、专用索引、任务队列、快照发布和压测；只改 MAX_RESULTS 不能保证同等性能。

### Q99. 当前最大的工程与研究风险是什么？

研究上是摘要证据不足和语义验证缺失；工程上是跨文件/SQL/Chroma 非原子发布、进程内任务、缺鉴权/迁移/监控及研究状态备份要求。lease、版本冻结和 checkpoint 缓解部分问题，未消除全部风险。

### Q100. 下一步最值得做什么？

先建立标注 gold set，评估 topic-paper relevance、citation support、成本与 recall；再据证据调整筛选/检索。工程上完善认证、后台任务、可恢复备份与原子索引切换，最后逐步实现云管线和 CI/CD。

源码与展开：[技术文档 22–26](technical_document_zh.md#s22)。

## 回答陌生问题的通用顺序

先说明当前行为，再定位对应源码/配置，给出适用的数据版本和测试证据，最后解释边界。对于尚未实现的功能直接说清计划；对于模型质量问题引用实验协议，不用代码覆盖率或均衡的 coverage 数替代效果评估。
