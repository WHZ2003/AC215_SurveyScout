# Baseline: Codex over the same MCP tools

The TF suggested Codex connected to a dataset MCP server as the baseline. The mcp-service is that
server. Codex and SurveyScout then see the same library through the same six tools, so the
comparison measures the workflow, not the data access. `search_papers` is hybrid by default for
both (BM25 and embeddings fused); an ablation can set `mode="semantic"` on both sides.

## Connect Codex

Start the stack (`make run`), then register the server with Codex. With a Codex CLI that speaks
streamable HTTP, add to `~/.codex/config.toml`:

```toml
[mcp_servers.surveyscout]
url = "http://localhost:8080/mcp"
```

With a Codex CLI that only launches stdio servers, bridge to the HTTP endpoint:

```toml
[mcp_servers.surveyscout]
command = "npx"
args = ["-y", "mcp-remote", "http://localhost:8080/mcp"]
```

Check with `codex mcp list` (the exact subcommands vary across Codex versions; see `codex --help`).

## Run the baseline

Give Codex the same question and the same output contract as SurveyScout:

```text
Using only the surveyscout tools, write a literature review that answers:
<research question>
Search as much as you need. Group the papers into subtopics. Cite every claim as [arxiv_id],
and cite only papers you read with read_paper. Do not use papers published after <year_max>.
End with a list of every arxiv_id you cited.
```

Save the transcript and the final answer under `outputs/baselines/codex/<question id>/`. The
evaluation runner (MS3) scores the cited ids against the gold set exactly as it scores
SurveyScout's report, and counts tool calls from the transcript.
