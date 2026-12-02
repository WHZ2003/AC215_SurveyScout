import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import RunPage from "@/app/runs/[id]/page";
import { api } from "@/lib/api";

vi.mock("@/lib/api", () => ({
  api: { review: vi.fn(), contexts: vi.fn(), resumeReview: vi.fn() },
}));

function run(overrides = {}) {
  return {
    status: "done",
    phase: "done",
    project_id: "run:abc",
    state_version: 7,
    coverage_version: 2,
    config: { question: "How are agents evaluated?", max_rounds: 2, max_llm_calls: 60, max_api_attempts: 120, input_token_budget: 12000 },
    budget: { rounds: 2, llm_calls: 46, relevance_calls: 30, tool_calls: 12 },
    providers: { llm: "deepseek", relevance: "llm" },
    subtopics: [{ id: "s1", name: "Benchmarks", accepted: 2, retrieved: 9, novelty: [0.4], tried: ["agent benchmarks"], sparse: false }],
    cards: [{ arxiv_id: "2501.00001", title: "A benchmark for agents", year: 2025, relevance: 0.9, decided_by: "llm", found_by: "agent benchmarks", subtopic_ids: ["s1"], contribution: "Introduces a benchmark." }],
    events: [
      { kind: "plan", message: "1 subtopic" },
      { kind: "api_attempt", message: "deepseek 200" },
    ],
    report: {
      partial: false,
      removed_citations: ["2501.99999"],
      sections: [{ subtopic_id: "s1", heading: "Benchmarks", text: "Agents are scored on tasks [2501.00001]." }],
    },
    ...overrides,
  };
}

function failure(message, status) {
  return Object.assign(new Error(message), { status });
}

// jsdom's Blob has no text(): read it the way a browser download would be read back
function textOf(blob) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result);
    reader.onerror = () => reject(reader.error);
    reader.readAsText(blob);
  });
}

beforeEach(() => {
  api.review.mockReset();
  api.contexts.mockReset();
  api.resumeReview.mockReset();
});
afterEach(() => vi.useRealTimers());

describe("the review page", () => {
  it("shows a loading line until the review arrives", async () => {
    api.review.mockReturnValue(new Promise(() => {}));
    render(<RunPage params={{ id: "abc" }} />);
    expect(screen.getByRole("status")).toHaveTextContent("Loading the review...");
  });

  it("shows a not-found page with a way back for an unknown id", async () => {
    api.review.mockRejectedValue(failure("Run not found", 404));
    render(<RunPage params={{ id: "doesnotexist" }} />);
    expect(await screen.findByRole("heading", { name: "Review not found" })).toBeInTheDocument();
    expect(screen.getByRole("alert")).toHaveTextContent("Run not found");
    expect(screen.getByRole("link", { name: "Back to the reviews" })).toHaveAttribute("href", "/");
  });

  it("names any other failure as a loading problem, with the API's sentence", async () => {
    api.review.mockRejectedValue(failure("The library is not reachable", 503));
    render(<RunPage params={{ id: "abc" }} />);
    expect(await screen.findByRole("heading", { name: "This review could not be loaded" })).toBeInTheDocument();
    expect(screen.getByRole("alert")).toHaveTextContent("The library is not reachable");
  });

  it("shows a finished review: budget, subtopics, papers, log and the report with linked citations", async () => {
    api.review.mockResolvedValue(run());
    render(<RunPage params={{ id: "abc" }} />);
    expect(await screen.findByRole("heading", { name: "How are agents evaluated?" })).toBeInTheDocument();
    expect(screen.getByText("done")).toHaveClass("badge", "done");
    expect(screen.getByText(/round 2\/2 · LLM calls 46\/60/)).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Accepted papers (1)" })).toBeInTheDocument();
    expect(screen.getByText("Topics: Benchmarks")).toBeInTheDocument();
    expect(screen.getByText("plan: 1 subtopic")).toBeInTheDocument();

    expect(screen.getByRole("heading", { name: "Report" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "[2501.00001]" })).toHaveAttribute("href", "https://arxiv.org/abs/2501.00001");
    expect(screen.getByText("Citations removed by the verifier: 2501.99999")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Inspect and manage project knowledge" })).toHaveAttribute("href", "/projects/run%3Aabc/memory");
    expect(screen.queryByRole("button", { name: /Resume|Continue/ })).not.toBeInTheDocument();
  });

  it("keeps provider events out of the log until the user asks for them", async () => {
    const user = userEvent.setup();
    api.review.mockResolvedValue(run());
    render(<RunPage params={{ id: "abc" }} />);
    await screen.findByText("plan: 1 subtopic");
    expect(screen.queryByText("api_attempt: deepseek 200")).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Show 1 provider and checkpoint events" }));
    expect(screen.getByText("api_attempt: deepseek 200")).toBeInTheDocument();
  });

  it("polls a running review every 1.5 seconds and stops when it is done", async () => {
    vi.useFakeTimers();
    api.review
      .mockResolvedValueOnce(run({ status: "running", report: null, events: [] }))
      .mockResolvedValueOnce(run());
    render(<RunPage params={{ id: "abc" }} />);
    await vi.advanceTimersByTimeAsync(0);
    expect(screen.getByText("running")).toBeInTheDocument();
    expect(screen.getByText("No progress yet.")).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Report" })).not.toBeInTheDocument();

    await vi.advanceTimersByTimeAsync(1500);
    expect(screen.getByText("done")).toBeInTheDocument();
    await vi.advanceTimersByTimeAsync(5000);
    expect(api.review).toHaveBeenCalledTimes(2);
  });

  it("explains a run that stopped on a budget and resumes it with more calls", async () => {
    const user = userEvent.setup();
    const reload = vi.fn();
    vi.stubGlobal("location", { ...window.location, reload });
    api.review.mockResolvedValue(run({ status: "partial", report: { partial: true, removed_citations: [], sections: [] } }));
    api.resumeReview.mockResolvedValue({ run_id: "abc", status: "queued" });
    render(<RunPage params={{ id: "abc" }} />);
    expect(await screen.findByText(/The review stopped when a budget ran out/)).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Report (partial: a limit was reached)" })).toBeInTheDocument();
    expect(screen.getByLabelText(/LLM calls/)).toHaveValue(100);

    await user.click(screen.getByRole("button", { name: "Continue with more calls" }));
    await waitFor(() => expect(reload).toHaveBeenCalled());
    expect(api.resumeReview).toHaveBeenCalledWith("abc", { max_llm_calls: 100, max_api_attempts: 140 });
    vi.unstubAllGlobals();
  });

  it("refuses a resume budget outside the allowed range without calling the API", async () => {
    const user = userEvent.setup();
    api.review.mockResolvedValue(run({ status: "needs_split", report: null }));
    render(<RunPage params={{ id: "abc" }} />);
    const budget = await screen.findByLabelText(/Input token budget/);
    await user.clear(budget);
    await user.type(budget, "500");
    await user.click(screen.getByRole("button", { name: "Resume saved review" }));
    expect(screen.getByText("Choose an integer between 12000 and 100000.")).toBeInTheDocument();
    expect(api.resumeReview).not.toHaveBeenCalled();
  });

  it("shows the API's sentence when a resume is refused", async () => {
    const user = userEvent.setup();
    api.review.mockResolvedValue(run({ status: "failed", report: null, error: "The model call failed" }));
    api.resumeReview.mockRejectedValue(failure("The run is already active", 409));
    render(<RunPage params={{ id: "abc" }} />);
    expect(await screen.findByText("The model call failed")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Resume saved review" }));
    expect(await screen.findByText("The run is already active")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Resume saved review" })).toBeEnabled();
  });

  it("exports the report as Markdown and the papers as BibTeX", async () => {
    const user = userEvent.setup();
    const blobs = [];
    URL.createObjectURL = vi.fn((blob) => { blobs.push(blob); return "blob:export"; });
    URL.revokeObjectURL = vi.fn();
    const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
    api.review.mockResolvedValue(run());
    render(<RunPage params={{ id: "abc" }} />);

    await user.click(await screen.findByRole("button", { name: "Export .md" }));
    await user.click(screen.getByRole("button", { name: "Export .bib" }));
    expect(click).toHaveBeenCalledTimes(2);
    const [markdown, bibtex] = await Promise.all(blobs.map(textOf));
    expect(markdown).toContain("# How are agents evaluated?");
    expect(markdown).toContain("## Benchmarks");
    expect(markdown).toContain("- [2501.00001] A benchmark for agents (2025)");
    expect(bibtex).toContain("@misc{2501_00001,");
    expect(bibtex).toContain("eprint = {2501.00001}");
  });

  it("shows the saved model inputs on request", async () => {
    const user = userEvent.setup();
    api.review.mockResolvedValue(run());
    api.contexts.mockResolvedValue([{ role: "planner", omitted: [] }]);
    render(<RunPage params={{ id: "abc" }} />);
    await user.click(await screen.findByRole("button", { name: "Inspect model inputs and memory selection" }));
    expect(await screen.findByText("Saved model input bundles")).toBeInTheDocument();
    expect(api.contexts).toHaveBeenCalledWith("abc");
  });
});
