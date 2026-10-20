# One paper through the pipeline: sample input and output

MS2 asks for a small sample input and the output artifact it becomes. These files follow one
real paper, arXiv 2412.20993 ("Efficiently Scaling LLM Reasoning with Certaindex"), from the
arXiv API to the context a model receives. They were copied from the running stack on
2026-10-18; the versions are those `GET /api/v1/status` reported then.

| Step | Container | File | Version |
|---|---|---|---|
| 1. Paper record from the arXiv API | data-collector | [1_raw_record.json](1_raw_record.json) | `arxiv-20261011-471b9b36` |
| 2. Its references from Semantic Scholar (80 edges; the one to a library paper and five others) | data-collector | [2_citations_excerpt.jsonl](2_citations_excerpt.jsonl) | `s2-20261011-6850c5f7` |
| 3. Its library entry: metadata, abstract, card, citations within the library | data-processor | [3_library_entry.md](3_library_entry.md) | `library-20261018-61546dde` |
| 4. Its chunks (recursive method, 1000 characters, overlap 100) | data-processor | [4_chunks.jsonl](4_chunks.jsonl) | `chunks-20261011-42222593` |
| 5. Their vectors (all-MiniLM-L6-v2, 384 dimensions; the first 8 values shown) | data-processor | [5_embeddings_excerpt.json](5_embeddings_excerpt.json) | `embeddings-20261011-2a9eec12` |
| 6. A query that retrieves it, and the RAG context | mcp-service, api-service | [6_search.json](6_search.json) | `index-20261011-0b0f1be4` |

The search in step 6 shows why the retrieval is hybrid. For "certainty to stop LLM reasoning
early", the embeddings alone rank this paper third and BM25 ranks it first; reciprocal rank
fusion puts it first, ahead of the papers that only one retriever liked.

Reproduce step 6 against your own stack (`make run`):

```bash
curl -X POST http://localhost:9000/api/v1/search -H 'Content-Type: application/json' \
  -d '{"query": "certainty to stop LLM reasoning early", "k": 3, "mode": "hybrid"}'
```
