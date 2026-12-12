# Evidence

What each file shows. The pipeline log is from a fresh clone of the submitted code on the
500-paper corpus. The graph and memory integration evidence uses Wenhao's 15-paper local
corpus; the earlier 500-paper review runs predate the graph integration.

## The submitted pipeline, 2026-10-20

| File | What it shows |
|---|---|
| [pipeline_run.log](pipeline_run.log) | the whole data pipeline from a fresh clone of `milestone2` with no keys (`cp .env.example .env && docker compose up --build`): arXiv collection, Semantic Scholar rate limits and their recovery, library, cards, database, chunks, embeddings, Chroma and the concept graph; then a second run that collects nothing and reuses every stage |

## Graph and memory integration, 2026-10-20

| File | What it shows |
|---|---|
| [graph_retrieval_verification.json](graph_retrieval_verification.json) | live HTTP modes and eight MCP tools, including graph ranking signals and communities |
| [graph_memory_verification.json](graph_memory_verification.json) | three real official-API DeepSeek graph reviews, saved graph provenance, budget guard/resume, restart, memory reuse and project isolation |
| [graph_data_preservation.json](graph_data_preservation.json) | every original SQL row retained after integration, with added graph tables and separate verification runs |
| [graph_vector_preservation.json](graph_vector_preservation.json) | exact original Chroma document IDs, text, metadata and vector values preserved |
| [graph_snippet_regression.json](graph_snippet_regression.json) | final API image replays 29 real snippet versions without altering memory state |
| [graph_automated_tests.log](graph_automated_tests.log) | 248 passing container tests, coverage and final lint/configuration checks |

## Inherited Ziheng milestone evidence

| File | What it shows |
|---|---|
| [compose_ps.txt](compose_ps.txt) | `make ps` after `make run`: every serving container healthy, both pipeline jobs exited with 0 |
| [sample/](sample/README.md) | one paper from its arXiv record to the context a model receives: the sample input and output |
| [../retrieval_example.md](../retrieval_example.md) | one retrieval from query to context, with each retriever's ranks (`make retrieval-example`) |
| [review_run_offline.json](review_run_offline.json) | the full state of an offline review: three subtopics, cards, events, report |
| [deepseek_batch_screening.json](deepseek_batch_screening.json) | the same question three times with DeepSeek (OpenRouter) on the 500-paper library: 80 calls without finishing round one; with batched screening and the report reserve, two rounds and a written report in 42 calls; with the quote rule, 38 calls and every included pair backed by the paper's own words |
| [review_run_deepseek.json](review_run_deepseek.json) | the full state of the last DeepSeek review: subtopics, 400 pair decisions with their quotes, cards, contexts, report |

## Earlier verifications (history)

| File | What it shows |
|---|---|
| [container_memory_verification.json](container_memory_verification.json), [memory_deepseek_verification.json](memory_deepseek_verification.json) | real DeepSeek reviews: memory reuse within a project, isolation across projects, resume, restart retention |
| [container_retrieval_verification.json](container_retrieval_verification.json), [local_verification.json](local_verification.json) | HTTP retrieval and all six MCP tools on the 15-paper local corpus |
| [container_stack_verification.json](container_stack_verification.json), [container_uv_runtime.json](container_uv_runtime.json), [container_uv_audit.json](container_uv_audit.json) | the local container stack and its uv environments |
| [review_coverage_comparison.json](review_coverage_comparison.json), [topic_coverage_verification.json](topic_coverage_verification.json) | topic coverage before and after per-topic screening |
| [synthesis_budget_recovery.json](synthesis_budget_recovery.json), [synthesis_budget_recovered.png](synthesis_budget_recovered.png) | an oversized synthesis split into batches and resumed |
| [local_gemini_review.json](local_gemini_review.json) | an early Gemini review |
| [container_api_tests.txt](container_api_tests.txt), [container_repository_tests.txt](container_repository_tests.txt), [local_tests.txt](local_tests.txt), [memory_tests.txt](memory_tests.txt), [synthesis_budget_tests.txt](synthesis_budget_tests.txt), [topic_coverage_tests.txt](topic_coverage_tests.txt), [precommit_checks.json](precommit_checks.json) | test and check logs of those dates; the current suites run with `make check` |

## Kubernetes scaling on GKE, 2026-12-11

| File | What it shows |
|---|---|
| [k8s/scaling-frontend-20261211.txt](k8s/scaling-frontend-20261211.txt) | `kubectl scale` of the frontend Deployment 1 → 3 → 1 on the Autopilot cluster `surveyscout-gke`: three Pods on two nodes, three endpoints behind the Service, back to one Pod |
| [k8s/scaling-api-20261211.txt](k8s/scaling-api-20261211.txt) | the API Deployment 1 → 2 → 1 with no review running: two endpoints behind the Service, status requests answered through it, back to one Pod |
