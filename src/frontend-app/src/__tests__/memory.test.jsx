import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import ProjectMemory from "@/app/projects/[id]/memory/page";
import { api } from "@/lib/api";

vi.mock("@/lib/api", () => ({
  api: {
    memories: vi.fn(),
    memoryAudit: vi.fn(),
    memoryHistory: vi.fn(),
    updateMemory: vi.fn(),
    evidence: vi.fn(),
    maintenance: vi.fn(),
  },
}));

const DECISION = {
  include: true,
  reason: "The paper evaluates agents on repository tasks.",
  evidence: "we evaluate agents on real repository issues",
  verdict: { probability: 0.91 },
  scope: { status: "pass", reason: "It addresses the original question." },
};

function memory(overrides = {}) {
  return {
    memory_id: "m1",
    memory_type: "finding",
    status: "active",
    verification_status: "verified",
    revision: 3,
    content: "Agents are evaluated on repository tasks.",
    scope: { paper_id: "2501.00001" },
    evidence_refs: [{ evidence_id: "e1", source_type: "paper" }],
    ...overrides,
  };
}

const AUDIT = { revision: 5, events: [], jobs: [] };

beforeEach(() => {
  Object.values(api).forEach((mock) => mock.mockReset());
  api.memories.mockResolvedValue([memory()]);
  api.memoryAudit.mockResolvedValue(AUDIT);
});

describe("the project knowledge page", () => {
  it("decodes the project id from the address before it calls the API", async () => {
    render(<ProjectMemory params={{ id: "run%3Aabc" }} />);
    expect(screen.getByRole("heading", { name: "Project knowledge: run:abc" })).toBeInTheDocument();
    expect(screen.getByRole("status")).toHaveTextContent("Loading project knowledge...");
    await screen.findByText("Agents are evaluated on repository tasks.");
    expect(api.memories).toHaveBeenCalledWith("run:abc");
    expect(api.memoryAudit).toHaveBeenCalledWith("run:abc");
    expect(screen.getByText("1 of 1 saved claims shown.")).toBeInTheDocument();
  });

  it("keeps an id that is not valid percent-encoding as it came", async () => {
    render(<ProjectMemory params={{ id: "100%" }} />);
    expect(screen.getByRole("heading", { name: "Project knowledge: 100%" })).toBeInTheDocument();
    await waitFor(() => expect(api.memories).toHaveBeenCalledWith("100%"));
  });

  it("says when the project has no saved knowledge", async () => {
    api.memories.mockResolvedValue([]);
    render(<ProjectMemory params={{ id: "new-project" }} />);
    expect(await screen.findByText("No saved knowledge in this project yet.")).toBeInTheDocument();
  });

  it("shows the API's sentence when the knowledge cannot be loaded", async () => {
    api.memories.mockRejectedValue(new Error("Database unavailable"));
    render(<ProjectMemory params={{ id: "p" }} />);
    expect(await screen.findByRole("alert")).toHaveTextContent("Database unavailable");
    expect(screen.queryByText("No saved knowledge in this project yet.")).not.toBeInTheDocument();
  });

  it("shows a relevance decision as a verdict, its reason and the quoted evidence", async () => {
    api.memories.mockResolvedValue([memory({ content: JSON.stringify(DECISION) })]);
    render(<ProjectMemory params={{ id: "p" }} />);
    expect(await screen.findByText("Accepted")).toHaveClass("badge", "done");
    expect(screen.getByText(/relevance 0\.91/)).toBeInTheDocument();
    expect(screen.getByText("The paper evaluates agents on repository tasks.")).toBeInTheDocument();
    expect(screen.getByText("Original-question check (pass): It addresses the original question.")).toBeInTheDocument();
    expect(screen.getByText("we evaluate agents on real repository issues").tagName).toBe("BLOCKQUOTE");
    expect(screen.getByText("Full record")).toBeInTheDocument();
  });

  it("filters the claims by text or paper id and says when nothing matches", async () => {
    const user = userEvent.setup();
    api.memories.mockResolvedValue([
      memory(),
      memory({ memory_id: "m2", content: "Retrieval helps long contexts.", scope: { paper_id: "2502.00002" } }),
    ]);
    render(<ProjectMemory params={{ id: "p" }} />);
    await screen.findByText("2 of 2 saved claims shown.");
    const search = screen.getByLabelText("Search saved content");
    await user.type(search, "2502");
    expect(screen.getByText("1 of 2 saved claims shown.")).toBeInTheDocument();
    expect(screen.queryByText("Agents are evaluated on repository tasks.")).not.toBeInTheDocument();
    await user.clear(search);
    await user.type(search, "quantum");
    expect(screen.getByText(/No saved claims match/)).toBeInTheDocument();
  });

  it("saves an edited claim against the revision it was read at, then reloads", async () => {
    const user = userEvent.setup();
    api.updateMemory.mockResolvedValue({});
    render(<ProjectMemory params={{ id: "p" }} />);
    await user.click(await screen.findByRole("button", { name: "Edit" }));
    const editor = screen.getByLabelText("Revised memory content");
    expect(editor).toHaveValue("Agents are evaluated on repository tasks.");
    await user.clear(editor);
    expect(screen.getByRole("button", { name: "Save revision" })).toBeDisabled();
    await user.type(editor, "Agents are scored on repository tasks.");
    await user.click(screen.getByRole("button", { name: "Save revision" }));

    await waitFor(() => expect(api.updateMemory).toHaveBeenCalledWith("p", "m1", {
      content: "Agents are scored on repository tasks.",
      expected_revision: 3,
    }));
    await waitFor(() => expect(api.memories).toHaveBeenCalledTimes(2));
    expect(screen.queryByLabelText("Revised memory content")).not.toBeInTheDocument();
  });

  it("shows a conflict when someone else changed the claim first", async () => {
    const user = userEvent.setup();
    api.updateMemory.mockRejectedValue(new Error("Memory changed; reload and retry"));
    render(<ProjectMemory params={{ id: "p" }} />);
    await user.click(await screen.findByRole("button", { name: "Archive" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Memory changed; reload and retry");
    expect(api.updateMemory).toHaveBeenCalledWith("p", "m1", { status: "archived", expected_revision: 3 });
  });

  it("only lets an active claim be archived or marked unsupported", async () => {
    api.memories.mockResolvedValue([memory({ status: "archived" })]);
    render(<ProjectMemory params={{ id: "p" }} />);
    expect(await screen.findByRole("button", { name: "Archive" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Mark unsupported" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Edit" })).toBeEnabled();
  });

  it("opens a claim's evidence and its version history, and closes them", async () => {
    const user = userEvent.setup();
    api.evidence.mockResolvedValue({ evidence_id: "e1", quote: "real repository issues" });
    api.memoryHistory.mockResolvedValue([{ revision: 1 }, { revision: 3 }]);
    render(<ProjectMemory params={{ id: "p" }} />);
    await user.click(await screen.findByRole("button", { name: "Read paper evidence" }));
    expect(await screen.findByRole("heading", { name: "Evidence" })).toBeInTheDocument();
    expect(screen.getByText(/real repository issues/)).toBeInTheDocument();
    expect(api.evidence).toHaveBeenCalledWith("e1");

    await user.click(screen.getByRole("button", { name: "Version history" }));
    expect(await screen.findByRole("heading", { name: "Version history" })).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Evidence" })).not.toBeInTheDocument();
    expect(api.memoryHistory).toHaveBeenCalledWith("p", "m1");
    await user.click(screen.getByRole("button", { name: "Close" }));
    expect(screen.queryByRole("heading", { name: "Version history" })).not.toBeInTheDocument();
  });

  it("shows the history inside the claim it belongs to, not after every other claim", async () => {
    const user = userEvent.setup();
    api.memories.mockResolvedValue([
      memory(),
      memory({ memory_id: "m2", content: "Retrieval helps long contexts.", scope: { paper_id: "2502.00002" } }),
    ]);
    api.memoryHistory.mockResolvedValue([{ revision: 1, content: "Retrieval helps long contexts." }]);
    render(<ProjectMemory params={{ id: "p" }} />);
    const first = (await screen.findByText("Agents are evaluated on repository tasks.")).closest(".panel");
    const second = screen.getByText("Retrieval helps long contexts.").closest(".panel");

    await user.click(within(second).getByRole("button", { name: "Version history" }));
    expect(await within(second).findByRole("heading", { name: "Version history" })).toBeInTheDocument();
    expect(within(first).queryByRole("heading", { name: "Version history" })).not.toBeInTheDocument();
    expect(api.memoryHistory).toHaveBeenCalledWith("p", "m2");
  });

  it("lists maintenance jobs and retries a failed one", async () => {
    const user = userEvent.setup();
    const job = { id: "j1", run_id: "r1", status: "failed", attempts: 3, max_calls: 3, input_tokens: 900, output_tokens: 100, error: "Budget exhausted" };
    api.memoryAudit.mockResolvedValue({ ...AUDIT, jobs: [job] });
    api.maintenance.mockResolvedValue({});
    render(<ProjectMemory params={{ id: "p" }} />);
    const panel = (await screen.findByRole("heading", { name: "Knowledge maintenance" })).parentElement;
    expect(within(panel).getByText("failed · 3/3 API attempts · 1000 reported tokens")).toBeInTheDocument();
    expect(within(panel).getByText("Budget exhausted")).toBeInTheDocument();
    await user.click(within(panel).getByRole("button", { name: "Retry within remaining budget" }));
    await waitFor(() => expect(api.maintenance).toHaveBeenCalledWith("p", "r1"));
    await waitFor(() => expect(api.memories).toHaveBeenCalledTimes(2));
  });
});
