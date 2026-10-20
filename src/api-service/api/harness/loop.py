"""The review loop: plan, search, decide, card, re-plan, stop, report (docs/architecture.md).

Every model call goes through Harness.ask and every library call through Harness.tool, so the
budget is counted in one place and a limit stops the run whatever step is running. A stopped run
still delivers: the report is written from the cards so far and marked partial.
"""

import logging
from typing import Any

from api.harness import carder, planner, synthesizer
from api.harness.context import relevance_view
from api.harness.contracts import Paper, RunState, Subtopic
from api.harness.llm import StructuredLLM, T
from api.harness.relevance import (
    ADJUDICATION_INSTRUCTIONS,
    Adjudication,
    RelevanceDecider,
    verdicts,
)
from api.library_client import LibraryClient

log = logging.getLogger(__name__)


class BudgetExceededError(RuntimeError):
    """The run reached its LLM-call limit."""


class Harness:
    """One review run: the state, the tools, the model, the relevance decider, and the limits."""

    def __init__(
        self,
        state: RunState,
        library: LibraryClient,
        llm: StructuredLLM | None,  # None: the offline fallbacks run instead of a model
        decider: RelevanceDecider,
    ) -> None:
        """Bind the run's collaborators."""
        self.state = state
        self.library = library
        self.llm = llm
        self.decider = decider

    @property
    def config(self):  # noqa: ANN201 - RunConfig, shortened for readability
        """The run's configuration."""
        return self.state.config

    async def ask(self, instructions: str, prompt: str, schema: type[T]) -> T:
        """Every model call: count it, refuse it past the budget."""
        if self.llm is None:
            raise RuntimeError("No model configured")
        if self.state.budget.llm_calls >= self.config.max_llm_calls:
            raise BudgetExceededError(f"LLM budget of {self.config.max_llm_calls} calls used")
        self.state.budget.llm_calls += 1
        return await self.llm.parse(instructions, prompt, schema)

    async def tool(self, name: str, **arguments: Any) -> Any:  # noqa: ANN401
        """Every library call: count it."""
        self.state.budget.tool_calls += 1
        return await self.library.call(name, arguments)

    @property
    def _ask(self):  # noqa: ANN202 - the ask callable, or None when running offline
        """What the steps receive: the counting ask, or None to use their fallbacks."""
        return self.ask if self.llm is not None else None

    async def search(self, subtopic: Subtopic, query: str) -> list[Paper]:
        """Run one query and keep only papers the run has not seen."""
        arguments: dict[str, Any] = {"query": query, "k": self.config.k_per_query}
        if self.config.year_max is not None:
            arguments["year_max"] = self.config.year_max
        if self.config.categories:
            arguments["categories"] = self.config.categories
        tool = "graph_search" if self.config.retrieval == "graph" else "search_papers"
        results = await self.tool(tool, **arguments)
        seen = set(self.state.seen)
        fresh = [
            Paper(
                arxiv_id=r["arxiv_id"],
                title=r.get("title") or "",
                year=r.get("year"),
                snippet=r.get("snippet") or "",
                similarity=float(r.get("similarity") or 0.0),
                found_by=query,
                signals=r.get("signals") or ["vector"],
                subtopic_id=subtopic.id,
            )
            for r in results
            if r["arxiv_id"] not in seen
        ]
        self.state.seen += [p.arxiv_id for p in fresh]
        self.state.log(
            "search", f"{subtopic.name}: '{query}' -> {len(fresh)} new of {len(results)}"
        )
        return fresh

    async def screen(self, subtopic: Subtopic, papers: list[Paper]) -> int:  # papers accepted
        """Decide relevance, adjudicate the middle band, card the accepted papers."""
        if not papers:
            return 0
        if self.decider.name.startswith("llm:"):
            if self.state.budget.llm_calls + len(papers) > self.config.max_llm_calls:
                raise BudgetExceededError("LLM budget exhausted by relevance screening")
            self.state.budget.llm_calls += len(papers)
        self.state.budget.relevance_calls += len(papers)
        probabilities = await self.decider.probabilities(self.config.question, papers)
        accepted = 0
        midpoint = (self.config.accept_threshold + self.config.reject_threshold) / 2
        for paper, verdict in zip(
            papers, verdicts(papers, probabilities, self.config, self.decider.name), strict=True
        ):
            include = verdict.route == "accept"
            if verdict.route == "adjudicate":
                if self.llm is not None:
                    decision = await self.ask(
                        ADJUDICATION_INSTRUCTIONS,
                        relevance_view(self.config.question, paper),
                        Adjudication,
                    )
                    include = decision.include
                else:
                    include = verdict.probability >= midpoint
            if not include or len(self.state.cards) >= self.config.max_cards:
                self.state.rejected.append(paper.arxiv_id)
                continue
            entry = await self.tool("read_paper", arxiv_id=paper.arxiv_id)
            card = await carder.make_card(
                self.config.question, subtopic, paper, verdict, entry, self._ask
            )
            self.state.cards.append(card)
            accepted += 1
        self.state.log("screen", f"{subtopic.name}: accepted {accepted} of {len(papers)}")
        return accepted

    async def run(self) -> RunState:
        """The whole review. Never raises: failures end in status 'failed' with the error."""
        state = self.state
        state.status = "running"
        try:
            state.subtopics = await planner.plan(state.config.question, self._ask)
            state.log(
                "plan",
                f"{len(state.subtopics)} subtopics",
                subtopics=[s.name for s in state.subtopics],
            )
            quiet_rounds = 0
            for round_number in range(1, self.config.max_rounds + 1):
                state.budget.rounds = round_number
                new_total = accepted_total = 0
                for sub in sorted(state.subtopics, key=lambda s: s.accepted):
                    new_sub = accepted_sub = 0
                    while sub.queries and not sub.sparse:
                        query = sub.queries.pop(0)
                        sub.tried.append(query)
                        fresh = await self.search(sub, query)
                        accepted_sub += await self.screen(sub, fresh)
                        new_sub += len(fresh)
                    if new_sub or accepted_sub:
                        sub.novelty.append(round(accepted_sub / max(new_sub, 1), 3))
                    elif sub.tried:
                        sub.sparse = True
                    sub.retrieved += new_sub
                    sub.accepted += accepted_sub
                    new_total += new_sub
                    accepted_total += accepted_sub
                novelty = accepted_total / max(new_total, 1)
                state.log(
                    "round",
                    f"round {round_number}: {accepted_total} accepted of {new_total} new",
                    novelty=round(novelty, 3),
                )
                quiet_rounds = quiet_rounds + 1 if novelty < self.config.novelty_stop else 0
                if quiet_rounds >= 2 or len(state.cards) >= self.config.max_cards:
                    state.log(
                        "stop", "coverage saturated" if quiet_rounds >= 2 else "card limit reached"
                    )
                    break
                if round_number == self.config.max_rounds:
                    state.log("stop", "round limit reached")
                    break
                if not await planner.replan(state, self._ask):
                    state.log("stop", "nothing left to search")
                    break
            state.report = await synthesizer.write_report(state, self._ask)
        except BudgetExceededError as error:
            state.log("stop", str(error))
            state.report = await synthesizer.write_report(state, None, partial=True)
        except Exception as error:  # report the failure in the run, never crash the server
            log.exception("Run %s failed", state.run_id)
            state.status = "failed"
            state.error = f"{type(error).__name__}: {error}"
            return state
        state.status = "done"
        state.log("done", f"{len(state.cards)} papers in the review")
        return state
