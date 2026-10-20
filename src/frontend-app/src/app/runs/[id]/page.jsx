"use client";

import { useEffect, useState } from "react";
import { api } from "@/lib/api";

function download(name, text, type) {
  const url = URL.createObjectURL(new Blob([text], { type }));
  const link = document.createElement("a");
  link.href = url;
  link.download = name;
  link.click();
  URL.revokeObjectURL(url);
}

function toMarkdown(state) {
  const lines = [`# ${state.config.question}`, ""];
  for (const section of state.report.sections) {
    lines.push(`## ${section.heading}`, "", section.text, "");
  }
  lines.push("## Papers", "");
  for (const c of state.cards) lines.push(`- [${c.arxiv_id}] ${c.title} (${c.year ?? "n.d."})`);
  return lines.join("\n");
}

function toBibtex(cards) {
  return cards
    .map((c) => `@misc{${c.arxiv_id.replace(/\W/g, "_")},\n  title = {${c.title}},\n  year = {${c.year ?? ""}},\n  eprint = {${c.arxiv_id}},\n  archivePrefix = {arXiv}\n}`)
    .join("\n\n");
}

function linkCitations(text) {
  return text.split(/(\[[^\]]+\])/g).map((part, i) => {
    const match = part.match(/^\[([^\]]+)\]$/);
    return match ? (
      <a key={i} href={`https://arxiv.org/abs/${match[1]}`} target="_blank" rel="noreferrer">{part}</a>
    ) : (
      part
    );
  });
}

export default function RunPage({ params }) {
  const [state, setState] = useState(null);
  const [error, setError] = useState("");

  useEffect(() => {
    let timer;
    async function poll() {
      try {
        const next = await api.review(params.id);
        setState(next);
        if (next.status === "queued" || next.status === "running") timer = setTimeout(poll, 1500);
      } catch (e) {
        setError(e.message);
      }
    }
    poll();
    return () => clearTimeout(timer);
  }, [params.id]);

  if (error) return <p className="error">{error}</p>;
  if (!state) return <p className="muted">Loading...</p>;

  const maxAccepted = Math.max(1, ...state.subtopics.map((s) => s.accepted));
  const budget = state.budget;
  return (
    <div>
      <div className="panel">
        <h2>{state.config.question}</h2>
        <div className="muted">
          <span className={`badge ${state.status}`}>{state.status}</span>
          {" · round "}{budget.rounds}/{state.config.max_rounds}
          {" · LLM calls "}{budget.llm_calls}/{state.config.max_llm_calls}
          {" · relevance decisions "}{budget.relevance_calls}
          {" · tool calls "}{budget.tool_calls}
          {" · "}{state.providers.llm} / {state.providers.relevance}
        </div>
        {state.error && <p className="error">{state.error}</p>}
      </div>

      <div className="grid three">
        <div className="panel">
          <h2>Subtopics</h2>
          {state.subtopics.map((s) => (
            <div key={s.id} style={{ marginBottom: 12 }}>
              <div className="title">{s.name}{s.sparse ? " (done)" : ""}</div>
              <div className="bar"><span style={{ width: `${(100 * s.accepted) / maxAccepted}%` }} /></div>
              <div className="muted">{s.accepted} accepted of {s.retrieved} new · novelty {s.novelty.length ? s.novelty[s.novelty.length - 1] : "-"}</div>
              <div className="muted">queries: {s.tried.join("; ") || "-"}</div>
            </div>
          ))}
        </div>

        <div className="panel">
          <h2>Accepted papers ({state.cards.length})</h2>
          {state.cards.map((c) => (
            <div className="card" key={c.arxiv_id}>
              <div className="title">{c.title}</div>
              <div className="muted">
                <a href={`https://arxiv.org/abs/${c.arxiv_id}`} target="_blank" rel="noreferrer">{c.arxiv_id}</a>
                {" · "}{c.year ?? "n.d."}{" · relevance "}{c.relevance}{" by "}{c.decided_by}{" · found by '"}{c.found_by}{"'"}{c.signals?.length > 0 && <>{" via "}{c.signals.join(" + ")}</>}
              </div>
              <div>{c.contribution}</div>
            </div>
          ))}
        </div>

        <div className="panel">
          <h2>Log</h2>
          <div className="log">
            {state.events.map((e, i) => (
              <div key={i}>{e.kind}: {e.message}</div>
            ))}
          </div>
        </div>
      </div>

      {state.report && (
        <div className="panel">
          <h2>Report{state.report.partial ? " (partial: a limit was reached)" : ""}</h2>
          {state.report.sections.map((s) => (
            <div key={s.subtopic_id} style={{ marginBottom: 16 }}>
              <h3>{s.heading}</h3>
              <div className="section-text">{linkCitations(s.text)}</div>
            </div>
          ))}
          {state.report.removed_citations.length > 0 && (
            <p className="muted">Citations removed by the verifier: {state.report.removed_citations.join(", ")}</p>
          )}
          <button onClick={() => download("review.md", toMarkdown(state), "text/markdown")}>Export .md</button>{" "}
          <button className="secondary" onClick={() => download("review.bib", toBibtex(state.cards), "text/plain")}>Export .bib</button>
        </div>
      )}
    </div>
  );
}
