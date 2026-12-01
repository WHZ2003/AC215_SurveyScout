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

// Per-request provider telemetry and step bookkeeping: kept, but folded away from the progress log.
const TECHNICAL_EVENTS = new Set(["api_attempt", "uncertain_request"]);

export default function RunPage({ params }) {
  const [state, setState] = useState(null);
  const [error, setError] = useState(null);
  const [showTechnical, setShowTechnical] = useState(false);
  const [resumeError, setResumeError] = useState("");
  const [resuming, setResuming] = useState(false);
  const [inputBudget, setInputBudget] = useState(null);
  const [callBudget, setCallBudget] = useState(null);
  const [contexts, setContexts] = useState(null);

  useEffect(() => {
    let timer;
    async function poll() {
      try {
        const next = await api.review(params.id);
        setState(next);
        if (next.status === "queued" || next.status === "running") timer = setTimeout(poll, 1500);
      } catch (e) {
        setError(e);
      }
    }
    poll();
    return () => clearTimeout(timer);
  }, [params.id]);

  if (error) return (
    <div className="panel">
      <h2>{error.status === 404 ? "Review not found" : "This review could not be loaded"}</h2>
      <p className="error" role="alert">{error.message}</p>
      <p><a href="/">Back to the reviews</a></p>
    </div>
  );
  if (!state) return <p className="muted" role="status">Loading the review...</p>;

  const technical = state.events.filter((e) => TECHNICAL_EVENTS.has(e.kind));
  const progress = state.events.filter((e) => !TECHNICAL_EVENTS.has(e.kind));

  const maxAccepted = Math.max(1, ...state.subtopics.map((s) => s.accepted));
  const budget = state.budget;
  return (
    <div>
      <div className="panel">
        <h2>{state.config.question}</h2>
        {state.question_expansion?.question_brief && <div>
          <h3>Question interpretation</h3>
          <p>{state.question_expansion.question_brief}</p>
          <p className="muted">This interpretation guides the search. Your original question and explicit constraints remain authoritative.</p>
          {state.question_expansion.ambiguities?.length > 0 && <p>Open questions: {state.question_expansion.ambiguities.join("; ")}</p>}
          <details><summary>Search expansion and plan provenance</summary>
            <pre style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>{JSON.stringify({ expansion: state.question_expansion, skill: state.plan_result?.skill }, null, 2)}</pre>
          </details>
        </div>}
        {state.plan_result?.mode === "offline" && <p className="muted">Offline plan: no model question expansion or scope verification was performed.</p>}
        <p><a href={`/?project_id=${encodeURIComponent(state.project_id)}`}>Start a new question in this project</a>{" | "}
          <a href={`/projects/${encodeURIComponent(state.project_id)}/memory`}>Inspect and manage project knowledge</a></p>
        <button className="secondary" onClick={() => api.contexts(params.id).then(setContexts).catch((e) => setResumeError(e.message))}>Inspect model inputs and memory selection</button>
        {contexts && <details open><summary>Saved model input bundles</summary>
          <pre style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>{JSON.stringify(contexts, null, 2)}</pre>
        </details>}

        <div className="muted">
          <span className={`badge ${state.status}`}>{state.status}</span>
          {" · round "}{budget.rounds}/{state.config.max_rounds}
          {" · LLM calls "}{budget.llm_calls}/{state.config.max_llm_calls}
          {" · relevance decisions "}{budget.relevance_calls}
          {" · tool calls "}{budget.tool_calls}
          {" · "}{state.providers.llm} / {state.providers.relevance}
        </div>
        {state.error && <p className="error">{state.error}</p>}
        <p className="muted">Project: {state.project_id} · Stage: {state.phase} · Saved version: {state.state_version}</p>
        {(state.coverage_version ?? 1) < 2 && <p>This saved review used legacy first-retrieval topic assignment. Other topics showing zero do not establish a lack of relevant papers. Start a new review to recompute topic matches with the corrected workflow.</p>}
        {state.status === "needs_split" && (
          <div>
            <p>Screening and synthesis automatically split oversized batches into complete papers. Resume to retry with saved progress. If a single paper still exceeds the budget, you can increase the input limit below; the model limit still applies.</p>
            <label htmlFor="input-budget">Input token budget (conservative estimate)</label>
            <input id="input-budget" type="number" min={state.config.input_token_budget} max={100000}
              value={inputBudget ?? state.config.input_token_budget}
              onChange={(e) => setInputBudget(e.target.value)} />
          </div>
        )}
        {state.status === "partial" && (
          <div>
            <p>The review stopped when a budget ran out. The report below is partial: sections without a model-written summary list their cards. Resume with more LLM calls to continue from the saved step.</p>
            <label htmlFor="call-budget">LLM calls (more than {state.config.max_llm_calls}, at most 400)</label>
            <input id="call-budget" type="number" min={state.config.max_llm_calls} max={400}
              value={callBudget ?? Math.min(400, state.config.max_llm_calls + 40)}
              onChange={(e) => setCallBudget(e.target.value)} />
          </div>
        )}
        {["failed", "interrupted", "needs_split", "partial"].includes(state.status) && (
          <button disabled={resuming} onClick={async () => {
            setResumeError("");
            const limit = Number(inputBudget ?? state.config.input_token_budget);
            if (state.status === "needs_split" && (!Number.isInteger(limit) || limit < state.config.input_token_budget || limit > 100000)) {
              setResumeError(`Choose an integer between ${state.config.input_token_budget} and 100000.`);
              return;
            }
            const calls = Number(callBudget ?? Math.min(400, state.config.max_llm_calls + 40));
            if (state.status === "partial" && (!Number.isInteger(calls) || calls < state.config.max_llm_calls || calls > 400)) {
              setResumeError(`Choose an integer between ${state.config.max_llm_calls} and 400.`);
              return;
            }
            const options = state.status === "needs_split" ? { input_token_budget: limit }
              : state.status === "partial" ? { max_llm_calls: calls, max_api_attempts: Math.min(1200, Math.max(state.config.max_api_attempts, calls + 40)) }
              : {};
            setResuming(true);
            try {
              await api.resumeReview(params.id, options);
              window.location.reload();
            }
            catch (e) { setResumeError(e.message); setResuming(false); }
          }}>{state.status === "partial" ? "Continue with more calls" : "Resume saved review"}</button>
        )}
        {resumeError && <p className="error">{resumeError}</p>}
      </div>

      <div className="grid three">
        <div className="panel">
          <h2>Subtopics</h2>
          <p className="muted">A paper may support several topics and is stored once. Bars compare topic-match counts; they are not completion percentages.</p>
          {state.subtopics.map((s) => (
            <div key={s.id} style={{ marginBottom: 12 }}>
              <div className="title">{s.name}{s.sparse ? " (search stopped)" : ""}</div>
              {s.answer_goal && <div>{s.answer_goal}</div>}
              <div className="bar"><span style={{ width: `${(100 * s.accepted) / maxAccepted}%` }} /></div>
              <div className="muted">{s.accepted} topic matches · {s.retrieved} unique candidates for this topic · last-round acceptance rate {s.novelty.length ? s.novelty[s.novelty.length - 1] : "-"}</div>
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
                {" · "}{c.year ?? "n.d."}{" · first acceptance score "}{c.relevance}{" by "}{c.decided_by}{" · found by '"}{c.found_by}{"'"}
              </div>
              <div className="muted">Topics: {(c.subtopic_ids?.length ? c.subtopic_ids : [c.subtopic_id]).map((id) => state.subtopics.find((s) => s.id === id)?.name ?? id).join("; ")}</div>
              <div>{c.contribution}</div>
            </div>
          ))}
        </div>

        <div className="panel">
          <h2>Log</h2>
          <div className="log">
            {progress.length === 0 && <div className="muted">No progress yet.</div>}
            {progress.map((e, i) => (
              <div key={i}>{e.kind}: {e.message}</div>
            ))}
          </div>
          {technical.length > 0 && (
            <>
              <button type="button" className="secondary" onClick={() => setShowTechnical(!showTechnical)}>
                {showTechnical ? "Hide" : "Show"} {technical.length} provider and checkpoint events
              </button>
              {showTechnical && (
                <div className="log">
                  {technical.map((e, i) => (
                    <div key={i}>{e.kind}: {e.message}</div>
                  ))}
                </div>
              )}
            </>
          )}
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
      {Object.keys(state.scope_results ?? {}).length > 0 && <div className="panel">
        <details><summary>Original-question scope checks</summary>
          {Object.entries(state.scope_results).map(([id, check]) => <div className="card" key={id}>
            <strong>{id}: {check.status}</strong>
            <p>{check.reason}</p>
            {check.aspect && <p>Question aspect: {check.aspect}</p>}
            {check.object_task_match && <p>Original task applicability: {check.object_task_match}</p>}
            {state.screening_diagnostics?.[id]?.scope_pass_without_topic && <p className="muted">Scope check passed, but no planned topic had verified support. This paper was not admitted.</p>}
            {check.status === "uncertain" && <p className="muted">Unresolved evidence or exhausted adjudication budget; not established as irrelevant.</p>}
            {check.evidence && <blockquote>{check.evidence}</blockquote>}
          </div>)}
        </details>
      </div>}
    </div>
  );
}
