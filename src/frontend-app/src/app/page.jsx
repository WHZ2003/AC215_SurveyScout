"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { api } from "@/lib/api";

export default function Home() {
  const router = useRouter();
  const [status, setStatus] = useState(null);
  const [runs, setRuns] = useState([]);
  const [error, setError] = useState("");
  const [question, setQuestion] = useState("How is long-context retrieval in large language models evaluated?");
  const [maxRounds, setMaxRounds] = useState(3);
  const [yearMax, setYearMax] = useState("");
  const [categories, setCategories] = useState("");
  const [starting, setStarting] = useState(false);
  const [query, setQuery] = useState("long context retrieval benchmark");
  const [mode, setMode] = useState("hybrid");
  const [reviewMode, setReviewMode] = useState("graph");
  const [results, setResults] = useState(null);
  const [searching, setSearching] = useState(false);
  const [showContext, setShowContext] = useState(false);
  const [project, setProject] = useState("");
  const [memoryMode, setMemoryMode] = useState("improved");
  const [distillation, setDistillation] = useState(false);

  useEffect(() => {
    setProject(new URLSearchParams(window.location.search).get("project_id") || "");
    api.status().then(setStatus).catch((e) => setError(`Library not reachable yet: ${e.message}`));
    api.reviews().then(setRuns).catch(() => {});
  }, []);

  async function startReview(event) {
    event.preventDefault();
    setStarting(true);
    setError("");
    try {
      const body = { question, max_rounds: Number(maxRounds), retrieval: reviewMode };
      if (project.trim()) body.project_id = project.trim();
      body.memory_mode = memoryMode;
      body.distillation_enabled = distillation;
      if (yearMax) body.year_max = Number(yearMax);
      const cats = categories.split(",").map((c) => c.trim()).filter(Boolean);
      if (cats.length) body.categories = cats;
      const { run_id } = await api.startReview(body);
      router.push(`/runs/${run_id}`);
    } catch (e) {
      setError(e.message);
      setStarting(false);
    }
  }

  async function search(event) {
    event.preventDefault();
    setError("");
    setSearching(true);
    try {
      setResults(await api.search({ query, k: 8, mode }));
    } catch (e) {
      setError(e.message);
    } finally {
      setSearching(false);
    }
  }

  return (
    <div className="grid two">
      <div>
        <form className="panel" onSubmit={startReview}>
          <h2>New review</h2>
          <label htmlFor="question">Research question</label>
          <textarea id="question" value={question} onChange={(e) => setQuestion(e.target.value)} />
          <label htmlFor="project">Research project (optional)</label>
          <input id="project" value={project} onChange={(e) => setProject(e.target.value)} placeholder="e.g. long-context-study" maxLength={128} />
          <p className="muted">Use the same project for related questions. Leave empty for an isolated review.</p>
          <label htmlFor="memory-mode">Project knowledge</label>
          <select id="memory-mode" value={memoryMode} onChange={(e) => setMemoryMode(e.target.value)}>
            <option value="improved">Relevant, evidence-linked memory</option>
            <option value="off">Do not recall historical memory</option>
            <option value="legacy">Milestone 2 comparison</option>
          </select>
          <label><input type="checkbox" checked={distillation} onChange={(e) => setDistillation(e.target.checked)} /> Organize reusable knowledge after the review (up to 3 additional API attempts and a separate 12,000-token conservative budget)</label>
          <div className="row">
            <div>
              <label htmlFor="rounds">Search rounds</label>
              <select id="rounds" value={maxRounds} onChange={(e) => setMaxRounds(e.target.value)}>
                {[1, 2, 3, 4, 5, 6].map((n) => <option key={n} value={n}>{n}</option>)}
              </select>
            </div>
            <div>
              <label htmlFor="year">Papers up to year</label>
              <input id="year" placeholder="any" value={yearMax} onChange={(e) => setYearMax(e.target.value)} />
            </div>
            <div>
              <label htmlFor="cats">Primary categories</label>
              <input id="cats" placeholder="cs.CL, cs.LG" value={categories} onChange={(e) => setCategories(e.target.value)} />
            </div>
          </div>
          <label htmlFor="review-mode">Review retrieval</label>
          <select id="review-mode" value={reviewMode} onChange={(e) => setReviewMode(e.target.value)}>
            {["graph", "hybrid", "semantic", "keyword"].map((m) => <option key={m} value={m}>{m}</option>)}
          </select>
          <button type="submit" disabled={starting || question.trim().length < 10}>
            {starting ? "Starting..." : "Start review"}
          </button>
          {question.trim().length < 10 && <p className="muted">Enter a research question of at least 10 characters to start a review.</p>}
        </form>

        <form className="panel" onSubmit={search}>
          <h2>Search the library</h2>
          <p className="muted">One retrieval step. Hybrid combines meaning and BM25; graph also matches concepts and follows related papers. Semantic and keyword use a single ranking.</p>
          <input aria-label="Search query" value={query} onChange={(e) => setQuery(e.target.value)} />
          <div className="row">
            <div>
              <label htmlFor="mode">Retrieval</label>
              <select id="mode" value={mode} onChange={(e) => setMode(e.target.value)}>
                <option value="hybrid">hybrid</option>
                <option value="graph">graph</option>
                <option value="semantic">semantic</option>
                <option value="keyword">keyword</option>
              </select>
            </div>
          </div>
          <button type="submit" disabled={searching || !query.trim()}>
            {searching ? "Searching..." : "Search"}
          </button>
          {searching && <p className="muted" role="status">Searching the library...</p>}
          {results && !searching && results.results.length === 0 && (
            <p className="muted">No papers matched. Try other words or another retrieval mode.</p>
          )}
          {results && !searching && results.results.length > 0 && (
            <div style={{ marginTop: 12 }}>
              {results.results.map((r) => (
                <div className="result" key={r.arxiv_id}>
                  <div className="title">{r.title}</div>
                  <div className="muted">
                    <a href={`https://arxiv.org/abs/${r.arxiv_id}`} target="_blank" rel="noreferrer">{r.arxiv_id}</a>
                    {" · "}{r.year ?? "n.d."}
                    {r.similarity !== undefined && <>{" · similarity "}{r.similarity}</>}
                    {r.bm25 != null && <>{" · BM25 "}{r.bm25}</>}
                    {r.found_by && <>{" · found by "}{r.found_by.join(" + ")}</>}
                    {r.concepts?.length > 0 && <div>Matched concepts: {r.concepts.join(", ")}</div>}
                    {r.related_to?.length > 0 && <div>Graph neighbors of: {r.related_to.join(", ")}</div>}
                  </div>
                </div>
              ))}
              <button type="button" className="secondary" onClick={() => setShowContext(!showContext)}>
                {showContext ? "Hide" : "Show"} RAG context
              </button>
              {showContext && <pre>{results.context}</pre>}
            </div>
          )}
        </form>
        {error && <p className="error">{error}</p>}
      </div>

      <div>
        <div className="panel">
          <h2>Library</h2>
          {status ? (
            <div className="muted">
              <div>{status.library.papers} papers · {status.library.citations} citation edges · {status.library.chunks} chunks</div>
              <div>Embedder: {status.library.embedder}</div>
              <div>Library version: {status.library.library_version}</div>
              <div>Graph: {status.library.graph_available ? `${status.library.concepts} concepts · ${status.library.graph_links} links · ${status.library.communities} communities` : "not indexed"}</div>
              <div>LLM: {status.providers.llm} · Relevance: {status.providers.relevance}</div>
            </div>
          ) : (
            <div className="muted">Waiting for the library...</div>
          )}
        </div>
        <div className="panel">
          <h2>Recent reviews</h2>
          {runs.length === 0 && <div className="muted">None yet.</div>}
          {runs.map((r) => (
            <div className="result" key={r.run_id}>
              <a href={`/runs/${r.run_id}`}>{r.question}</a>
              <div className="muted"><span className={`badge ${r.status}`}>{r.status}</span> · {r.papers} papers</div>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}
