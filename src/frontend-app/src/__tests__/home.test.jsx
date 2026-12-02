import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import Home from "@/app/page";
import { api } from "@/lib/api";

const push = vi.fn();
vi.mock("next/navigation", () => ({ useRouter: () => ({ push }) }));
vi.mock("@/lib/api", () => ({
  api: { status: vi.fn(), reviews: vi.fn(), search: vi.fn(), startReview: vi.fn() },
}));

const STATUS = {
  library: {
    papers: 40,
    citations: 12,
    chunks: 85,
    embedder: "minilm",
    library_version: "library-20261202-abc",
    graph_available: false,
  },
  providers: { llm: "offline", relevance: "offline" },
};
const PAPER = { arxiv_id: "2501.00001", title: "Long documents and language models", year: 2025, found_by: ["bm25", "dense"] };

function deferred() {
  let resolve;
  const promise = new Promise((done) => { resolve = done; });
  return { promise, resolve };
}

beforeEach(() => {
  push.mockReset();
  api.status.mockResolvedValue(STATUS);
  api.reviews.mockResolvedValue([]);
  window.history.replaceState(null, "", "/");
});

describe("the home page", () => {
  it("shows that it waits for the library, then the library's size", async () => {
    const status = deferred();
    api.status.mockReturnValue(status.promise);
    render(<Home />);
    expect(screen.getByText("Waiting for the library...")).toBeInTheDocument();
    status.resolve(STATUS);
    expect(await screen.findByText(/40 papers · 12 citation edges · 85 chunks/)).toBeInTheDocument();
    expect(screen.getByText("Graph: not indexed")).toBeInTheDocument();
    expect(screen.getByText("None yet.")).toBeInTheDocument();
  });

  it("says so when the API cannot be reached", async () => {
    api.status.mockRejectedValue(new Error("Failed to fetch"));
    render(<Home />);
    expect(await screen.findByText("Library not reachable yet: Failed to fetch")).toBeInTheDocument();
  });

  it("lists the recent reviews with their status", async () => {
    api.reviews.mockResolvedValue([{ run_id: "r1", question: "How are agents evaluated?", status: "done", papers: 8 }]);
    render(<Home />);
    const link = await screen.findByRole("link", { name: "How are agents evaluated?" });
    expect(link).toHaveAttribute("href", "/runs/r1");
    expect(screen.getByText("done")).toHaveClass("badge", "done");
  });

  it("takes the project from the address, for a follow-up question", async () => {
    window.history.replaceState(null, "", "/?project_id=long-context-study");
    render(<Home />);
    await waitFor(() => expect(screen.getByLabelText("Research project (optional)")).toHaveValue("long-context-study"));
  });

  it("disables the start button and explains why while the question is too short", async () => {
    const user = userEvent.setup();
    render(<Home />);
    const question = screen.getByLabelText("Research question");
    await user.clear(question);
    await user.type(question, "too short");
    expect(screen.getByRole("button", { name: "Start review" })).toBeDisabled();
    expect(screen.getByText(/at least 10 characters/)).toBeInTheDocument();
  });

  it("starts a review with the form's values and opens its page", async () => {
    const user = userEvent.setup();
    api.startReview.mockResolvedValue({ run_id: "abc123", status: "queued" });
    render(<Home />);
    const question = screen.getByLabelText("Research question");
    await user.clear(question);
    await user.type(question, "How are language models evaluated on long documents?");
    await user.type(screen.getByLabelText("Research project (optional)"), " long-docs ");
    await user.selectOptions(screen.getByLabelText("Search rounds"), "1");
    await user.type(screen.getByLabelText("Papers up to year"), "2024");
    await user.type(screen.getByLabelText("Primary categories"), "cs.CL, , cs.LG");
    await user.click(screen.getByRole("button", { name: "Start review" }));

    await waitFor(() => expect(push).toHaveBeenCalledWith("/runs/abc123"));
    expect(api.startReview).toHaveBeenCalledWith({
      question: "How are language models evaluated on long documents?",
      max_rounds: 1,
      retrieval: "graph",
      project_id: "long-docs",
      memory_mode: "improved",
      distillation_enabled: false,
      year_max: 2024,
      categories: ["cs.CL", "cs.LG"],
    });
  });

  it("shows the API's sentence when a review cannot start, and lets the user try again", async () => {
    const user = userEvent.setup();
    api.startReview.mockRejectedValue(new Error("The library is not reachable"));
    render(<Home />);
    await user.click(screen.getByRole("button", { name: "Start review" }));
    expect(await screen.findByText("The library is not reachable")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Start review" })).toBeEnabled();
    expect(push).not.toHaveBeenCalled();
  });

  it("shows a loading state while it searches, then the papers and the RAG context", async () => {
    const user = userEvent.setup();
    const search = deferred();
    api.search.mockReturnValue(search.promise);
    render(<Home />);
    const query = screen.getByLabelText("Search query");
    await user.clear(query);
    await user.type(query, "language models");
    await user.click(screen.getByRole("button", { name: "Search" }));

    expect(screen.getByRole("button", { name: "Searching..." })).toBeDisabled();
    expect(screen.getByRole("status")).toHaveTextContent("Searching the library...");
    expect(api.search).toHaveBeenCalledWith({ query: "language models", k: 8, mode: "hybrid" });

    search.resolve({ results: [PAPER], context: "[2501.00001] Long documents and language models" });
    expect(await screen.findByText("Long documents and language models")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "2501.00001" })).toHaveAttribute("href", "https://arxiv.org/abs/2501.00001");
    expect(screen.getByText(/found by bm25 \+ dense/)).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Show RAG context" }));
    expect(screen.getByText("[2501.00001] Long documents and language models")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Hide RAG context" })).toBeInTheDocument();
  });

  it("says when a search finds nothing", async () => {
    const user = userEvent.setup();
    api.search.mockResolvedValue({ results: [], context: "" });
    render(<Home />);
    await user.click(screen.getByRole("button", { name: "Search" }));
    expect(await screen.findByText("No papers matched. Try other words or another retrieval mode.")).toBeInTheDocument();
  });

  it("shows the API's sentence when a search fails", async () => {
    const user = userEvent.setup();
    api.search.mockRejectedValue(new Error("Library unavailable"));
    render(<Home />);
    await user.click(screen.getByRole("button", { name: "Search" }));
    expect(await screen.findByText("Library unavailable")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Search" })).toBeEnabled();
  });
});
