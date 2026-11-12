"use client";

import { useEffect, useState } from "react";
import { api } from "@/lib/api";

export default function ProjectMemory({ params }) {
  const project = params.id;
  const [items, setItems] = useState([]);
  const [audit, setAudit] = useState(null);
  const [query, setQuery] = useState("");
  const [error, setError] = useState("");
  const [detail, setDetail] = useState(null);
  const [editing, setEditing] = useState(null);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);

  async function refresh() {
    const [memories, history] = await Promise.all([api.memories(project), api.memoryAudit(project)]);
    setItems(memories);
    setAudit(history);
  }
  useEffect(() => { refresh().catch((e) => setError(e.message)); }, [project]);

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

  return <div>
    <div className="panel">
      <h2>Project knowledge: {project}</h2>
      <p>Saved claims retain their evidence and history. Unverified claims are not established facts.</p>
      <a href={`/?project_id=${encodeURIComponent(project)}`}>Start another question in this project</a>
      <label htmlFor="memory-search">Search saved content</label>
      <input id="memory-search" value={query} onChange={(e) => setQuery(e.target.value)} />
      {error && <p className="error" role="alert">{error}</p>}
    </div>
    {items.filter((m) => `${m.content} ${m.scope.paper_id || ""}`.toLowerCase().includes(query.toLowerCase())).map((m) => <div className="panel" key={m.memory_id}>
      <div className="muted">{m.memory_type} · {m.status} · {m.verification_status} · revision {m.revision}</div>
      {m.scope.paper_id && <a href={`https://arxiv.org/abs/${m.scope.paper_id}`} target="_blank" rel="noreferrer">Paper {m.scope.paper_id}</a>}
      {m.verification_status === "unresolved" && <p>There is an unresolved disagreement. Inspect its evidence and related records before relying on it.</p>}
      {editing === m.memory_id ? <>
        <textarea aria-label="Revised memory content" value={text} onChange={(e) => setText(e.target.value)} />
        <button disabled={busy || !text.trim()} onClick={() => update(m, { content: text })}>Save revision</button>
        <button className="secondary" onClick={() => setEditing(null)}>Cancel</button>
      </> : <p style={{ whiteSpace: "pre-wrap" }}>{m.content}</p>}
      <button disabled={busy} onClick={() => { setEditing(m.memory_id); setText(m.content); }}>Edit</button>{" "}
      <button className="secondary" disabled={busy || m.status !== "active"} onClick={() => update(m, { status: "archived" })}>Archive</button>{" "}
      <button className="secondary" disabled={busy || m.status !== "active"} onClick={() => update(m, { status: "unsupported" })}>Mark unsupported</button>{" "}
      <button className="secondary" onClick={() => api.memoryHistory(project, m.memory_id).then(setDetail).catch((e) => setError(e.message))}>Version history</button>
      {(m.dependency_refs?.length ? m.dependency_refs : m.evidence_refs).map((r) => <button className="secondary" key={r.evidence_id} onClick={() => api.evidence(r.evidence_id).then(setDetail).catch((e) => setError(e.message))}>Read {r.source_type} evidence</button>)}
    </div>)}
    {detail && <div className="panel"><h2>Evidence or history</h2><button onClick={() => setDetail(null)}>Close</button><pre style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>{JSON.stringify(detail, null, 2)}</pre></div>}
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
