"use client";

import { useCallback, useEffect, useState } from "react";
import { api } from "@/lib/api";

// The route segment arrives still percent-encoded ("run%3Aabc"); api.js encodes it again.
function decodeSegment(segment) {
  try {
    return decodeURIComponent(segment);
  } catch {
    return segment;
  }
}

// A relevance decision is stored as a JSON record with hashes for auditing. Show its verdict and
// reasons; keep the full record one click away.
function parseDecision(content) {
  try {
    const value = JSON.parse(content);
    return value && typeof value === "object" && value.verdict && typeof value.reason === "string" ? value : null;
  } catch {
    return null;
  }
}

function ClaimContent({ content }) {
  const decision = parseDecision(content);
  if (!decision) return <p style={{ whiteSpace: "pre-wrap" }}>{content}</p>;
  const scope = decision.scope ?? {};
  const probability = decision.verdict.probability;
  return <div>
    <p>
      <span className={`badge ${decision.include ? "done" : "failed"}`}>{decision.include ? "Accepted" : "Rejected"}</span>
      {typeof probability === "number" && <span className="muted">{" · relevance "}{probability}</span>}
    </p>
    <p>{decision.reason}</p>
    {scope.reason && scope.reason !== decision.reason && <p className="muted">Original-question check ({scope.status}): {scope.reason}</p>}
    {decision.evidence && <blockquote>{decision.evidence}</blockquote>}
    <details><summary>Full record</summary>
      <pre style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>{JSON.stringify(decision, null, 2)}</pre>
    </details>
  </div>;
}

export default function ProjectMemory({ params }) {
  const project = decodeSegment(params.id);
  const [items, setItems] = useState(null);
  const [audit, setAudit] = useState(null);
  const [query, setQuery] = useState("");
  const [error, setError] = useState("");
  const [detail, setDetail] = useState(null);
  const [editing, setEditing] = useState(null);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);

  const refresh = useCallback(async () => {
    const [memories, history] = await Promise.all([api.memories(project), api.memoryAudit(project)]);
    setItems(memories);
    setAudit(history);
  }, [project]);
  useEffect(() => { refresh().catch((e) => { setItems([]); setError(e.message); }); }, [refresh]);

  const shown = (items ?? []).filter((m) => `${m.content} ${m.scope.paper_id || ""}`.toLowerCase().includes(query.toLowerCase()));

  async function update(item, body) {
    setBusy(true);
    setError("");
    try {
      await api.updateMemory(project, item.memory_id, { ...body, expected_revision: item.revision });
      await refresh();
      setEditing(null);
    } catch (e) { setError(e.message); }
    finally { setBusy(false); }
  }

  // Evidence and history open inside the claim they belong to, so the reader sees them where they clicked.
  function showDetail(item, title, request) {
    request.then((data) => setDetail({ memoryId: item.memory_id, title, data })).catch((e) => setError(e.message));
  }

  return <div>
    <div className="panel">
      <h2>Project knowledge: {project}</h2>
      <p>Saved claims retain their evidence and history. Unverified claims are not established facts.</p>
      <a href={`/?project_id=${encodeURIComponent(project)}`}>Start another question in this project</a>
      <label htmlFor="memory-search">Search saved content</label>
      <input id="memory-search" value={query} onChange={(e) => setQuery(e.target.value)} />
      {error && <p className="error" role="alert">{error}</p>}
      {items === null && !error && <p className="muted" role="status">Loading project knowledge...</p>}
      {items?.length === 0 && !error && <p className="muted">No saved knowledge in this project yet.</p>}
      {items?.length > 0 && shown.length === 0 && <p className="muted">No saved claims match &ldquo;{query}&rdquo;.</p>}
      {items?.length > 0 && <p className="muted">{shown.length} of {items.length} saved claims shown.</p>}
    </div>
    {shown.map((m) => <div className="panel" key={m.memory_id}>
      <div className="muted">{m.memory_type} · {m.status} · {m.verification_status} · revision {m.revision}</div>
      {m.scope.paper_id && <a href={`https://arxiv.org/abs/${m.scope.paper_id}`} target="_blank" rel="noreferrer">Paper {m.scope.paper_id}</a>}
      {m.verification_status === "unresolved" && <p>There is an unresolved disagreement. Inspect its evidence and related records before relying on it.</p>}
      {editing === m.memory_id ? <>
        <textarea aria-label="Revised memory content" value={text} onChange={(e) => setText(e.target.value)} />
        <button disabled={busy || !text.trim()} onClick={() => update(m, { content: text })}>Save revision</button>
        <button className="secondary" onClick={() => setEditing(null)}>Cancel</button>
      </> : <ClaimContent content={m.content} />}
      <button disabled={busy} onClick={() => { setEditing(m.memory_id); setText(m.content); }}>Edit</button>{" "}
      <button className="secondary" disabled={busy || m.status !== "active"} onClick={() => update(m, { status: "archived" })}>Archive</button>{" "}
      <button className="secondary" disabled={busy || m.status !== "active"} onClick={() => update(m, { status: "unsupported" })}>Mark unsupported</button>{" "}
      <button className="secondary" onClick={() => showDetail(m, "Version history", api.memoryHistory(project, m.memory_id))}>Version history</button>
      {(m.dependency_refs?.length ? m.dependency_refs : m.evidence_refs).map((r) => <button className="secondary" key={r.evidence_id} onClick={() => showDetail(m, "Evidence", api.evidence(r.evidence_id))}>Read {r.source_type} evidence</button>)}
      {detail?.memoryId === m.memory_id && <div className="result">
        <h3>{detail.title}</h3>
        <button onClick={() => setDetail(null)}>Close</button>
        <pre style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere", maxHeight: 400, overflow: "auto" }}>{JSON.stringify(detail.data, null, 2)}</pre>
      </div>}
    </div>)}
    {audit && <div className="panel">
      <h2>Knowledge maintenance</h2>
      <p className="muted">Project revision {audit.revision}. Research reports remain available when maintenance fails.</p>
      {audit.jobs.map((job) => <div className="result" key={job.id}>
        <div>{job.status} · {job.attempts}/{job.max_calls} API attempts · {job.input_tokens + job.output_tokens} reported tokens</div>
        {job.error && <p>{job.error}</p>}
        {job.status === "failed" && <button disabled={busy} onClick={async () => {
          setBusy(true);
          try { await api.maintenance(project, job.run_id); await refresh(); }
          catch (e) { setError(e.message); }
          finally { setBusy(false); }
        }}>Retry within remaining budget</button>}
      </div>)}
      <details><summary>Selection and change history</summary><pre style={{ whiteSpace: "pre-wrap" }}>{JSON.stringify(audit.events, null, 2)}</pre></details>
    </div>}
  </div>;
}
