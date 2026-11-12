# SurveyScout · Milestone 2 — Presentation Script

英文讲稿＋中文提示；严格按 PPT 的实际页码和页面内容编排。

**使用方式：**第 1–14 页是 12 分钟正式展示。第 15–20 页是答疑备用页，不计入 12 分钟。演讲时只说英文正文，不读中文提示、标题和时间。英文尽量沿用 PPT 的词，同时把技术概念解释成容易听懂的话。

## 正式展示时间表

| PPT 页码 | 内容 | 建议用时 | 累计时间 |
|---|---|---:|---:|
| 1 | Introduction | 0:30 | 0:30 |
| 2 | Problem and motivation | 0:50 | 1:20 |
| 3 | AI and code | 1:00 | 2:20 |
| 4 | Containers and services | 1:20 | 3:40 |
| 5 | Data pipeline | 1:10 | 4:50 |
| 6 | Search methods | 1:05 | 5:55 |
| 7 | Review workflow | 1:00 | 6:55 |
| 8 | Final screening | 1:10 | 8:05 |
| 9 | Memory | 0:50 | 8:55 |
| 10 | Containerization details | 0:45 | 9:40 |
| 11 | Web app | 0:40 | 10:20 |
| 12 | Limits and MS3 | 1:00 | 11:20 |
| 13 | Team contributions | 0:35 | 11:55 |
| 14 | Thank you | 0:05 | 12:00 |

## Slide 1 — An AI assistant that writes literature reviews you can check

**时间：0:00–0:30｜30 秒**

**中文提示：**先说项目的一句话定义，再点明 MS2 做了什么。最后报团队名字。

Hi everyone. We are Yuhui Liu, Ziheng Qi, and Wenhao Zhang. This is our AC215 Fall 2026 Milestone Two presentation of SurveyScout, an AI assistant that writes literature reviews you can check.

Ask a research question, and it finds arXiv papers, sorts them by subtopic, and writes a short review. Every citation points to a paper it found.

For Milestone Two, we built the data pipeline, searchable library, review workflow, and first web app.

## Slide 2 — Today’s tools solve half the problem

**时间：0:30–1:20｜50 秒**

**中文提示：**按表格两行讲 “Good at” 和 “Falls short”，再讲 SurveyScout 的完整流程和示例问题。

Today’s tools solve half the problem. A search engine like Google Scholar finds real papers, but gives us a flat list. We still read and organize everything.

A chatbot like ChatGPT writes a fluent summary, but may cite papers that do not exist or do not support its claims. It may also miss papers without telling us.

SurveyScout splits a question into subtopics, finds papers for each one, shows how many papers support each subtopic, and writes a review using only papers it checked.

Our example question is: “How is long-context retrieval in large language models evaluated?”

## Slide 3 — The AI handles language; plain code enforces the rules

**时间：1:20–2:20｜60 秒**

**中文提示：**先按左栏四项讲 AI，再按右栏五项讲 code。结尾明确不用训练新模型。

We divide the work between AI and ordinary code.

The AI handles language: it splits the question into subtopics, judges whether a paper covers one, suggests the next search, and writes each summary.

Code enforces the rules. It counts papers and decides when to stop. It controls the budgets for AI calls, tokens, and what each call can see. It checks quotes and citations, and saves each step so a stopped run can resume.

AI is good with language but unreliable at bookkeeping. Code is the opposite. We use existing models and do not train a new one.

## Slide 4 — Every part runs in its own container

**时间：2:20–3:40｜80 秒**

**中文提示：**先讲上排 “Prepare the library”，再讲下排 “Answer a question”。最后解释 MCP、8 个工具、memory 和 MS3 baseline。

Every part runs in its own container. The top row prepares the library once. The data collector downloads arXiv papers and Semantic Scholar citations. The data processor builds the library. PostgreSQL stores data and memory; Chroma stores vectors.

The bottom row answers each question. The frontend website calls the API service, which runs the review. It reaches the library through the MCP service and calls DeepSeek or Jev through APIs.

MCP, or Model Context Protocol, is a standard way to give AI agents tools. We have eight: search papers, graph search, grep papers, read paper, filter papers, get neighbors, list communities, and library stats.

The Codex baseline planned for MS3 will use the same tools and data, so the comparison is fair.

## Slide 5 — One command builds the library

**时间：3:40–4:50｜70 秒**

**中文提示：**按表格五行顺序讲；然后解释 version id、DVC，以及第一次和第二次运行。

One command, “make run,” builds the library.

It downloads the 500 newest 2024 papers in cs.CL and cs.LG, then 15,903 Semantic Scholar citation links. It builds one text file per paper and PostgreSQL tables. Rules, not AI, pick the key sentences for each paper card.

Next, it turns 1,138 text pieces into vectors with all-MiniLM-L6-v2. It also builds a concept graph linking papers with shared key phrases or citations.

Every output gets a version ID, such as “arxiv-20261020-471b9b36”: the step, date, and a fingerprint, which is a short code based on its settings and content. Unchanged steps reuse their output. DVC is like version control for these generated data files. Together with a Google Cloud Storage remote, it lets the team share the versions.

The first run from a fresh copy took about three minutes without AI keys. The second took about thirty seconds because every stage was already up to date.

## Slide 6 — Search by meaning and by words, then merge

**时间：4:50–5:55｜65 秒**

**中文提示：**依次讲 meaning、exact words、merged，再讲 Certaindex 的 3rd/1st/1st 和 graph mode。

We search by meaning and by exact words, then merge the results.

Embeddings turn text into numbers, so similar meanings are close. They find paraphrases but can miss exact names. BM25 scores shared words, with rare words counting more. It finds names and technical terms.

Hybrid search, the API default, runs both and combines their rankings. A higher place earns more points.

For “certainty to stop LLM reasoning early,” the correct paper is Certaindex. Meaning search ranks it third because two papers sound closer. Exact words rank it first, and the merged result also ranks it first.

Graph mode, the web app default, adds papers that share key phrases or cite each other.

## Slide 7 — How one review runs

**时间：5:55–6:55｜60 秒**

**中文提示：**清楚地数出六步，并说清每一步由 AI 还是 code 负责。第 5 步用手势指回第 2 步。

One review has six steps.

First, the AI plans three to six subtopics and search queries. Second, code searches the library and keeps unseen papers.

Third, the AI checks every paper against every subtopic. A “yes” must quote the paper, and code checks the quote. Fourth, code keeps one short card for each accepted paper. A card is a compact, reusable record of the paper and its evidence.

Fifth, the AI finds subtopics with few papers and refines the query. Code searches again, returning to step two, until little new appears or the budget ends.

Sixth, the AI writes one section per subtopic from accepted papers. Code removes citations to papers that failed screening.

## Slide 8 — Final screening: a whole review in 38 of 80 AI calls

**时间：6:55–8:05｜70 秒**

**中文提示：**严格按三个编号区块讲；结果区讲 38、80、two rounds、80 papers、7 pairs，以及预留写报告的 calls。

The final screening version has three parts.

First, batches of six. One AI call rates six papers against every subtopic and gives each pair a probability. This fits the call budget.

Second, sure or unsure. At least point seven means accept; at most point three means reject. Pairs in between get one more AI check, so hard cases get a second look.

Third, quote to accept. A “yes” must copy at least four words, and code finds them in the paper’s title or abstract. No paper is picked without source text.

For our example, the run used 38 of 80 allowed AI calls. It completed two search rounds over 80 papers and wrote a review. All seven accepted paper-and-subtopic pairs quoted their paper. A pair means one paper matched to one subtopic, so it does not necessarily mean seven different papers. We also kept calls for writing, so the run did not run out during search.

## Slide 9 — Memory: runs resume and build on each other

**时间：8:05–8:55｜50 秒**

**中文提示：**先说 all in PostgreSQL，再按四层讲每层存什么和带来的作用。

Everything a review produces is saved in PostgreSQL in four layers.

Evidence stores every abstract and snippet with a text fingerprint, so summaries point to their sources.

Checkpoints save the subtopics, decisions, papers, and calls used after every step. A stopped run resumes where it was.

Project memory shares rules and findings across one project. For example, the next run can remember “use abstracts only.”

The context log records what each AI call received, what was left out, and why. That makes every AI call checkable.

## Slide 10 — Containerization

**时间：8:55–9:40｜45 秒**

**中文提示：**逐条讲 package lock、multi-stage、启动顺序、secrets、截图和约 3 分钟。

Each part has its own container and locked package list: uv for Python and npm for the web app.

We use multi-stage Docker builds. The build stage prepares the application, while the final image keeps only the code and dependencies needed to run it.
Containers start in order and wait for what they need.

API keys and the Google Cloud key file enter at runtime. The key file is read-only; secrets never enter the images or Git.

The screenshot shows all services after “make run.” “Exited zero” means the two download and build jobs finished successfully. The recorded first build took about three minutes.

## Slide 11 — The web app: start a review and follow it

**时间：9:40–10:20｜40 秒**

**中文提示：**先指 Home 图，再指 Review 图，最后说明 offline run 的局限。

The web app lets users start and follow a review.

On the home page, they can ask a question, try one search, and see what the library holds. On the review page, they see subtopics and paper counts, accepted papers with summaries, and a log of each step.

These screenshots use no API keys. Simple rules stand in for the AI, so the paper choices are rough. They show the working app, not final AI quality.

## Slide 12 — Current limits, and next steps for MS3

**时间：10:20–11:20｜60 秒**

**中文提示：**左栏四项全部讲到，再讲右栏四项 MS3 计划。这里要坦诚、简洁。

Today’s library has only 500 papers from 2024, so few match one question. They cite older papers we do not have, so following citations rarely finds more. Jev, our planned yes-or-no relevance model, is connected but has not run because we have no key; the AI model did the screening. We also have no test yet showing graph search beats merged search.

For MS3, survey reference lists will become answer keys for what a good review should find. We will measure how much SurveyScout finds and compare it with simple LLM baselines using the same tools. We will train a reranker from those answer keys, grow the library, and add AI-written topic labels for filtering.

## Slide 13 — Who built what

**时间：11:20–11:55｜35 秒**

**中文提示：**必须把三个人名及各自所有贡献说全，语速可稍快。

Yuhui built the concept graph from key phrases, links between papers, topic groups, and graph search. Ziheng built the initial framework and containers, batched screening, the quote check, and resume with more calls. Wenhao built the four-layer memory, the DeepSeek integration, and the connection between the concept graph and the review.

## Slide 14 — Thank you!

**时间：11:55–12:00｜5 秒**

**中文提示：**停在本页进入问答，不要自动翻到附录。

Thank you. We are happy to take questions.

---

# 答疑备用稿：第 15–20 页

以下页只在相关问题出现时使用，不计入正式展示的 12 分钟。

## Slide 15 — Appendix 1: What changed since our MS1 proposal

**中文提示：**沿表格逐行讲 “Planned in MS1 / Now / Why”，六行全部覆盖。

This table shows what changed since our MS1 proposal and why.

First, we planned to train our own relevance classifier. Now we connect Jev, an existing yes-or-no model from the TypeSafe API, and use an AI model for comparison. This follows the TF’s advice. Jev needs no training from us and returns probabilities.

Second, we planned one AI call for each paper and subtopic. Now one call checks six papers against every subtopic, so the review stays within its call budget.

Third, we planned to fine-tune a language model. Now we use hosted models such as DeepSeek as they are, because our contribution is the workflow.

Fourth, we planned to search by meaning only. Now we use meaning, exact words, and links between papers, because meaning search can miss exact terms.

Fifth, we planned to keep progress in memory. Now we save every step to a database, so runs can resume and reuse earlier findings.

Finally, we planned a library of 200,000 to 400,000 papers. We use 500 papers for now, so we can build the full workflow first and scale later.

## Slide 16 — Appendix 2: Fitting a review into its AI budget

**中文提示：**三个 run 使用同一问题、每次最多 80 calls，但各自规划 subtopics，所以不要称为严格 A/B test。

This slide compares three runs of the same question. Each run could use at most 80 DeepSeek calls. Screening changed between the runs, and each run planned its own subtopics.

With one paper per call, the system used all 80 calls before the first search round ended, so it had no AI-written review.

With six papers per call, the run finished two search rounds and a written review in 42 calls, with calls left over.

With the same batching plus “quote to accept,” the run finished in 38 calls. The AI had to quote a paper before accepting it, and all seven accepted pairs had a quote.

The detailed record is in “docs/evidence/deepseek_batch_screening.json.”

## Slide 17 — Appendix 3: Where to find things in the repository

**中文提示：**按表格从上到下讲完整，可边说边指路径。

This is a map of the repository.

The README contains the Milestone Two deliverables and the instructions for running everything. “docker-compose.yml” and the Makefile start the whole system with one command.

“src/data-collector” downloads the papers, and “src/data-processor” builds the library. “src/mcp-service” contains the search tools over the library. “src/api-service/api/harness” contains the review workflow and its checks. “src/frontend-app” contains the web app.

“docs/evidence” contains logs, a sample paper, and recorded runs. “setup.md” and “docs/environment.md” give the setup steps and explain how API keys enter the containers.

## Slide 18 — Appendix 4: Resume from interrupted process

**中文提示：**解释截图各区域。图里是失败后出现恢复按钮，不是已经恢复成功。

This screenshot shows what happens when an external AI request is interrupted.

At the top, the run is marked failed in the planning stage after two of 80 allowed AI calls. The message says the DeepSeek request was uncertain after three attempts. The saved version is 26, so the work already recorded in the database is still there.

The “Resume saved review” button reloads that saved state instead of starting a new review. The subtopics and accepted-paper panels are empty because the failure happened during planning. The log on the right keeps the request attempts and the interruption event, so the user can see what happened before resuming.

## Slide 19 — Appendix 5: What memory stores

**中文提示：**先讲四层全在 PostgreSQL，再讲 L1、L2、L3 四种 memory、L4。

All four memory layers are stored in PostgreSQL. Layer four picks from layers one through three to build each model prompt.

Layer one is evidence. It stores the original abstracts and retrieved snippets that a run read, with a hash of each text.

Layer two is task progress. It stores the run’s plan, screening results, paper cards, and written sections after every step.

Layer three is project memory, shared by runs with the same project ID. It has four types. A constraint is a user requirement, such as “use abstracts only.” A finding is a research finding from a paper card, with its evidence. A decision is an earlier accept or reject result, with its reason. A procedure is a process lesson backed by a real event from a run.

Layer four is the context for one call. It builds the prompt from the first three layers within a token budget and records what it left out.

## Slide 20 — Appendix 6: Workflow design

**中文提示：**这页只在老师追问实现细节时讲。先解释颜色图例，再从上到下走流程，最后讲 failure handling 和各角色能看到什么。

This diagram shows one review run as implemented in “workflow.py.” The colors separate language-model calls, relevance calls that may use an LLM or Jev, code and storage, and the input and output.

The input is a research question, a budget, and a search mode. The planner creates three to six subtopics and one to three queries for each. Code searches in hybrid or graph mode, takes up to twelve new papers per query, and skips papers already seen.

Screening checks six papers against every open subtopic and returns a probability for each pair. For an LLM “yes,” the quote check must find at least four copied words in the paper. If it cannot, the score becomes point five. Code accepts scores of at least point seven, rejects and logs scores of at most point three, and sends the middle scores to the adjudicator. The adjudicator checks only those uncertain pairs and uses the same quote rule.

For an accepted paper, code reuses the library card. It calls an LLM only if the card is missing. The ledger, called RunState in the code, stores cards, coverage, decisions, the event log, and the budget after each step.

At the end of a round, code stops at four rounds, after novelty stays below ten percent twice, or when the remaining calls must be kept for the report. Otherwise, the re-planner sees only the coverage table and suggests new queries or leads, such as grepping a term or following citations.

The context builder creates each LLM prompt from cards, evidence, and project memory within a token budget. The synthesizer writes one section per subtopic from the accepted cards and evidence. The citation check requires every bracketed paper ID to belong to an accepted card. If it finds an unknown ID, the system asks for one rewrite and then removes the ID if it is still invalid. The final report contains the sections, citations, and coverage.

The workflow also handles five failures shown here. A query with no new papers marks that subtopic as sparse. A missing quote sends the pair to the adjudicator. If only enough calls remain for the report, searching stops. If the run reaches the call budget, it saves a partial report that can resume with a larger budget. If a prompt exceeds the token budget, the run stops as “needs split” before sending the call.

Each role sees only what it needs. Screening sees a paper title and snippet. The re-planner sees the coverage table. The synthesizer sees the accepted cards and their evidence.

---

## 排练注意事项

- 正式稿逐页覆盖了 PPT 第 1–14 页的所有文字区块。附录稿逐页覆盖第 15–20 页的表格、图示和截图内容。
- 时间按自然课堂语速分配。若第一次排练超过 12 分钟，优先压缩第 4 页的八个工具名和第 5 页的 version ID 例子，但不要跳过这些区块。
- 第 8 页的 “7 accepted pairs” 指七个论文与子主题的配对，不代表七篇不同论文。
- 第 8 页的 quote check 证明引用的文字确实出现在标题或摘要中。它不等于验证了论文的所有科学结论。
- 第 11 页的图片来自没有 API key 的 offline run，所以只能展示界面流程。第 8 页的 38 calls 来自另一条 DeepSeek 运行记录。
- 第 18 页截图展示失败状态和恢复入口。不要说截图显示恢复已经成功。

## 核对资料

- [PPT 原文件](<D:/AAA_Harvard/APCOMP215/SurveyScout · Milestone 2.pptx>)
- [项目 README](D:/GitHub/AC215_SurveyScout/README.md)
- [架构和工作流](D:/GitHub/AC215_SurveyScout/docs/architecture.md)
- [容器配置](D:/GitHub/AC215_SurveyScout/docker-compose.yml)
- [数据流水线记录](D:/GitHub/AC215_SurveyScout/docs/evidence/pipeline_run.log)
- [检索示例](D:/GitHub/AC215_SurveyScout/docs/retrieval_example.md)
- [DeepSeek screening 运行对比](D:/GitHub/AC215_SurveyScout/docs/evidence/deepseek_batch_screening.json)
- [记忆和恢复机制](D:/GitHub/AC215_SurveyScout/docs/memory.md)
- [实验记录说明](D:/GitHub/AC215_SurveyScout/docs/evidence/README.md)
- [screening 和 quote check](D:/GitHub/AC215_SurveyScout/src/api-service/api/harness/relevance.py)
- [review 状态机](D:/GitHub/AC215_SurveyScout/src/api-service/api/harness/workflow.py)
