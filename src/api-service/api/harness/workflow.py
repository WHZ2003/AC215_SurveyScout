"""Checkpointed state machine; every workflow LLM call uses ContextBuilder."""

import asyncio
import re
from collections.abc import Awaitable, Callable
from typing import Any

from api.harness import carder, planner, synthesizer
from api.harness.context import ContextBuilder, relevance_view
from api.harness.contracts import (
    Card,
    EvidenceRef,
    Paper,
    Report,
    RunConfig,
    RunState,
    Section,
    Subtopic,
    Verdict,
)
from api.harness.llm import (
    DeepSeekLLM,
    ProviderError,
    StructuredLLM,
    T,
    attempt_observer,
    schema_instructions,
)
from api.harness.relevance import (
    ADJUDICATION_INSTRUCTIONS,
    BATCH_ADJUDICATION_INSTRUCTIONS,
    BATCH_RELEVANCE_INSTRUCTIONS,
    RELEVANCE_INSTRUCTIONS,
    TOPIC_RELEVANCE_INSTRUCTIONS,
    Adjudication,
    BatchAdjudication,
    BatchScreen,
    RelevanceDecider,
    RelevanceJudgement,
    TopicJudgements,
    adjudication_view,
    batch_view,
    quotes,
    route,
    topic_view,
)
from api.library_client import LibraryClient
from api.memory import Memory, canonical, digest, evidence
from api.storage import Storage

MAX_BATCH_PAIRS = 40  # (paper, subtopic) pairs per batch call: keeps the answer short
_FIELD = re.compile(r"^- (year|primary_category): (.*)$", re.MULTILINE)


def entry_fields(entry: str) -> dict[str, Any]:
    """Title, year, category and abstract of a library entry, as a search result carries them."""
    lines = entry.splitlines()
    title = lines[0].removeprefix("# ").strip() if lines else ""
    found = dict(_FIELD.findall(entry))
    year = found.get("year", "")
    abstract = re.search(r"^## Abstract\s*\n(.*?)(?=^## |\Z)", entry, re.MULTILINE | re.DOTALL)
    snippet = f"{title}\n\n{abstract.group(1).strip()}" if abstract else title
    return {
        "title": title,
        "year": int(year) if year.isdigit() else None,
        "primary_category": found.get("primary_category"),
        "snippet": snippet[:1000],
    }


def quoted(source: dict | None, prompt: str) -> dict | None:
    """A stored source for a context; its text only when the task material does not carry it.

    The relevance prompt already shows the snippet and the carder prompt the whole library
    entry, so repeating them as evidence only spends input budget. The reference stays, so the
    context still records which version of which source the call saw.
    """
    if source and source.get("text") and source["text"] in prompt:
        return {"ref": source["ref"], "text": "(quoted in task_material)"}
    return source


class BudgetExceededError(RuntimeError):
    """Logical call or actual request budget exhausted."""


class NeedsSplitError(RuntimeError):
    """Mandatory material cannot fit; nothing is silently truncated."""


class Harness:
    """Stable operation IDs cache completed external work at safe boundaries."""

    def __init__(
        self,
        state: RunState,
        library: LibraryClient,
        llm: StructuredLLM | None,
        decider: RelevanceDecider,
        storage: Storage | None = None,
        owner: str | None = None,
    ) -> None:
        """Bind persistence, library and providers."""
        self.state, self.library, self.llm, self.decider = state, library, llm, decider
        self.storage, self.owner = storage or Storage(), owner
        if not state.project_id:
            state.project_id = state.config.project_id or f"run:{state.run_id}"
        # Keep old decisions attached only to the topic that actually screened the paper.
        # Reading a historical run never executes this migration or invents new matches.
        for paper_id, decision in list(state.decisions.items()):
            if paper_id.startswith("["):
                continue
            topic_id = decision["subtopic"]
            state.decisions[canonical([topic_id, paper_id])] = state.decisions.pop(paper_id)
            seen = state.seen_by_subtopic.setdefault(topic_id, [])
            if paper_id not in seen:
                seen.append(paper_id)
        if state.pending:
            seen = state.seen_by_subtopic.setdefault(state.pending["subtopic"], [])
            for paper in state.pending["papers"]:
                if paper["arxiv_id"] not in seen:
                    seen.append(paper["arxiv_id"])
        if self.storage.get(state.run_id) is None:
            self.storage.create(state)
        self.memories: list[Memory] = []

    @property
    def config(self) -> RunConfig:
        """Frozen configuration of this run."""
        return self.state.config

    def save(self, result: tuple[str, object] | None = None) -> None:
        """Commit checkpoint and optional operation result atomically."""
        self.storage.save(self.state, self.owner, result)

    def key(self, operation: str) -> str:
        """Stable per-run operation address."""
        return f"step:{self.state.run_id}:{digest(operation)}"

    async def operation(self, operation: str, call: Callable[[], Awaitable[Any]]) -> Any:  # noqa: ANN401
        """A saved result is reusable; unfinished requests remain explicitly uncertain."""
        key = self.key(operation)
        if key in self.state.completed_steps:
            return self.storage.artifact(key)
        if self.state.active_step:
            self.state.log(
                "uncertain_request",
                "Unfinished operation may repeat external charges.",
                step=self.state.active_step,
            )
        self.state.active_step = key
        self.save()
        value = await call()
        self.state.completed_steps.append(key)
        self.state.active_step = None
        try:
            self.save((key, value))
        except Exception:
            # The failure handler may save state again. Do not leak a rolled-back marker
            # into that checkpoint without its result; the external request is uncertain.
            self.state.completed_steps.remove(key)
            self.state.active_step = key
            raise
        return value

    async def tool(self, name: str, operation: str | None = None, **arguments: Any) -> Any:  # noqa: ANN401
        """Persist bulky tool results separately from events."""

        async def call() -> Any:  # noqa: ANN401
            self.state.budget.tool_calls += 1
            self.save()
            return await self.library.call(name, arguments)

        return await self.operation(operation or name + canonical(arguments), call)

    def observe(self, event: dict) -> None:
        """Persist an attempt before dispatch; count actual API usage separately."""
        if event["event"] == "started":
            if self.state.budget.api_attempts >= self.config.max_api_attempts:
                raise BudgetExceededError("Actual API attempt budget exhausted")
            self.state.budget.api_attempts += 1
        else:
            usage = event.get("usage", {})
            self.state.budget.input_tokens += usage.get("prompt_tokens", 0)
            self.state.budget.output_tokens += usage.get("completion_tokens", 0)
        self.state.log("api_attempt", "Provider request telemetry", **event)
        self.save()

    def ask_for(
        self,
        role: str,
        operation: str,
        *,
        paper_id: str = "",
        refs: list | None = None,
        subtopic_id: str = "",
    ) -> planner.Ask | None:
        """Route planning, relevance, carding, synthesis and rewrites through one builder."""
        sequence = 0

        async def ask(instructions: str, prompt: str, schema: type[T]) -> T:
            nonlocal sequence
            call_id = f"{operation}:{sequence}"
            sequence += 1

            async def generate() -> dict:
                if self.llm is None:
                    raise RuntimeError("No model configured")
                if self.state.budget.llm_calls >= self.config.max_llm_calls:
                    raise BudgetExceededError("LLM call budget exhausted")
                ref_list = refs or []
                budget = min(
                    self.config.input_token_budget,
                    getattr(self.llm, "context_window", 32768)
                    - getattr(self.llm, "output_tokens", 4096)
                    - 1024,
                )
                bundle = ContextBuilder(self.memories).build_context(
                    role,
                    self.state,
                    {
                        "goal": role + ": " + operation,
                        "instructions": instructions,
                        "prompt": prompt,
                        "paper_id": paper_id,
                        "subtopic_id": subtopic_id,
                        "evidence_refs": ref_list,
                        "evidence": [
                            quoted(self.storage.source(r.evidence_id), prompt) for r in ref_list
                        ],
                        "schema_instructions": schema_instructions(schema)
                        if isinstance(self.llm, DeepSeekLLM)
                        else "",
                    },
                    budget,
                )
                context_id = f"context:{self.state.run_id}:{digest(canonical(bundle.model_dump()))}"
                self.storage.put_artifact(context_id, bundle.model_dump(mode="json"))
                if context_id not in self.state.context_ids:
                    self.state.context_ids.append(context_id)
                self.save()
                if bundle.status == "needs_split":
                    # This operation has not reached the provider. A local split is safe.
                    self.state.active_step = None
                    self.save()
                    raise NeedsSplitError(
                        f"{role} requires {bundle.estimated_tokens} estimated tokens. "
                        f"Budget: {budget}. Split scope or resume with a larger input budget."
                    )
                self.state.budget.llm_calls += 1
                self.save()
                token = attempt_observer.set(self.observe)
                try:
                    result = await self.llm.parse(
                        bundle.messages[0]["content"],
                        bundle.messages[1]["content"],
                        schema,
                    )
                    return result.model_dump(mode="json")
                finally:
                    attempt_observer.reset(token)

            return schema.model_validate(await self.operation(call_id, generate))

        return ask if self.llm else None

    async def prepare_memory(self) -> None:
        """Validate current source versions before reusing historical findings."""
        self.state.budget.tool_calls += 1
        stats = await self.library.call("library_stats", {})
        # Retrieval topology and source evidence have different lifecycles. Adding a graph
        # must not revoke valid project findings made against the same papers in hybrid mode.
        if self.config.retrieval == "graph":
            graph_version = stats.get("graph_version")
            if not stats.get("graph_available") or not graph_version:
                raise ProviderError("Graph index is not ready; run the graph-index container")
            if self.state.retrieval_version not in {None, graph_version}:
                raise ProviderError("Graph snapshot changed; start a new run")
            self.state.retrieval_version = graph_version
        stats = {
            k: v
            for k, v in stats.items()
            if k
            not in {"graph_version", "graph_available", "concepts", "graph_links", "communities"}
        }
        version = digest(canonical(stats))
        if self.state.source_version == "unknown":
            self.state.source_version = version
        elif self.state.source_version != version:
            raise ProviderError(
                "Library snapshot changed; start a new run to avoid mixing versions"
            )
        for m in self.storage.list_memories(self.state.project_id):
            if m.status != "active" or m.memory_type != "finding":
                continue
            if m.source_version != self.state.source_version:
                self.storage.revoke(m.project_id, m.memory_id, "stale")
                continue
            if m.scope.get("question_hash") not in {None, digest(self.config.question)}:
                continue
            for ref in m.evidence_refs:
                entry = await self.tool(
                    "read_paper",
                    arxiv_id=ref.paper_id,
                    operation="freshness:" + ref.paper_id,
                )
                self.register_entry(ref.paper_id, entry)
        self.memories = self.storage.list_memories(self.state.project_id)
        self.state.memory_ids = [m.memory_id for m in self.memories if m.status == "active"]
        self.save()

    def register_entry(self, paper_id: str, entry: str) -> list[EvidenceRef]:
        """Retain the original abstract and the mixed, derived library entry separately."""
        ref, text = evidence(paper_id, entry)
        self.storage.put_source(ref, text)
        full = EvidenceRef(
            evidence_id=digest(paper_id + "library_entry" + digest(entry)),
            paper_id=paper_id,
            source_type="library_entry",
            content_hash=digest(entry),
            locator=f"library_entry:characters:0-{len(entry)}",
            source_kind="mixed",
        )
        self.storage.put_source(full, entry)
        return list({r.evidence_id: r for r in [ref, full]}.values())

    async def search(self, subtopic: Subtopic, query: str) -> list[Paper]:
        """Return a durable candidate queue before any screening begins."""
        if planner.parse_lead(query):
            results = await self.follow_lead(subtopic, query)
        else:
            args = {"query": query, "k": self.config.k_per_query, "mode": self.config.retrieval}
            if self.config.year_max is not None:
                args["year_max"] = self.config.year_max
            if self.config.categories:
                args["categories"] = self.config.categories
            results = await self.tool(
                "search_papers",
                operation=f"search:{self.state.round_number}:{subtopic.id}:{query}",
                **args,
            )
        seen = set(self.state.seen_by_subtopic.get(subtopic.id, []))
        existing = {c.arxiv_id for c in self.state.cards}
        results = {
            r["arxiv_id"]: r
            for r in results
            if r["arxiv_id"] not in seen
            and (len(existing) < self.config.max_cards or r["arxiv_id"] in existing)
        }
        return [
            Paper(
                arxiv_id=r["arxiv_id"],
                title=r.get("title") or "",
                year=r.get("year"),
                snippet=r.get("snippet") or "",
                similarity=float(r.get("similarity") or 0),
                found_by=query,
                retrieval_signals=r.get("signals") or r.get("found_by") or [],
                matched_concepts=r.get("concepts") or [],
                related_to=r.get("related_to") or [],
                subtopic_id=subtopic.id,
            )
            for r in results.values()
        ]

    async def follow_lead(self, subtopic: Subtopic, query: str) -> list[dict[str, Any]]:
        """Run a lead the re-planner chose: grep a term, or follow an accepted paper's citations.

        The papers it reaches are read from the library and kept only inside the run's year and
        category limits, the same limits search_papers applies, so a lead cannot leak a paper
        published after year_max. They have no query similarity: the relevance step decides.
        """
        tool, argument = planner.parse_lead(query) or ("", "")
        operation = f"lead:{self.state.round_number}:{subtopic.id}:{query}"
        k = self.config.k_per_query
        if tool == "grep":
            hits = await self.tool(
                "grep_papers", operation=operation, pattern=re.escape(argument), k=k
            )
        else:
            hits = await self.tool(
                "get_neighbors", operation=operation, arxiv_id=argument, relation=tool, k=k
            )
            hits = [h for h in hits if h.get("in_library", True)]
        results = []
        for hit in hits:
            entry = await self.tool("read_paper", arxiv_id=hit["arxiv_id"])
            fields = entry_fields(entry)
            year, category = fields["year"], fields["primary_category"]
            if self.config.year_max is not None and (year is None or year > self.config.year_max):
                continue
            if self.config.categories and category not in self.config.categories:
                continue
            results.append({"arxiv_id": hit["arxiv_id"], **fields, "similarity": 0.0})
        self.state.log("lead", f"{subtopic.name}: {query} -> {len(results)} papers", query=query)
        return results

    async def screen_one(self, sub: Subtopic, paper: Paper) -> None:
        """Decide every open (subtopic, paper) pair, then card the paper once if a topic wants it.

        A multi-topic decider (Jev, the LLM) judges the paper against every subtopic that has
        no decision for it yet, in one call. The paper then counts as a candidate of each of
        those subtopics, so their own queries do not screen it again, and it joins every topic
        it fits whichever query found it. Screening and carding keep separate safe boundaries.
        """
        state, key = self.state, paper.arxiv_id
        existing = next((c for c in state.cards if c.arxiv_id == key), None)
        if existing is None and len(state.cards) >= self.config.max_cards:
            return  # Unique-card cap; existing cards may still acquire other topic memberships.
        snippet = self.snippet_ref(paper)
        topics = [sub]
        if self.decider.multi_topic:  # also topics a batch screen already decided for this paper
            topics += [
                t
                for t in state.subtopics
                if t.id != sub.id
                and (
                    canonical([t.id, key]) in state.decisions
                    or key not in state.seen_by_subtopic.get(t.id, [])
                )
            ]
        open_topics = [t for t in topics if canonical([t.id, key]) not in state.decisions]
        if open_topics:
            judged = await self.judge(open_topics, paper, snippet)
            for topic in open_topics:
                await self.settle(topic, paper, snippet, *judged[topic.id])
            for topic in open_topics:  # now a candidate of each judged topic
                seen = state.seen_by_subtopic.setdefault(topic.id, [])
                if key not in seen:
                    seen.append(key)
                    topic.retrieved += 1
            self.save()
        accepted = []
        for topic in topics:
            decision = state.decisions[canonical([topic.id, key])]
            self.storage.write_memory(
                Memory(
                    project_id=state.project_id,
                    origin_run_id=state.run_id,
                    memory_type="decision",
                    content=canonical({"paper_id": key, **decision}),
                    scope={
                        "question_hash": digest(self.config.question),
                        "paper_id": key,
                        "subtopic": topic.id,
                    },
                    source_kind="event",
                    source_version=state.source_version,
                    evidence_refs=[snippet],
                )
            )
            if decision["include"]:
                accepted.append(topic)
        if not accepted:
            if existing is None and key not in state.rejected:
                state.rejected.append(key)
            return
        if key in state.rejected:
            state.rejected.remove(key)
        card = existing
        if card is None:
            first = accepted[0]
            entry = await self.tool("read_paper", arxiv_id=key)
            refs = self.register_entry(key, entry)
            card = await carder.make_card(
                self.config.question,
                first,
                paper,
                Verdict.model_validate(state.decisions[canonical([first.id, key])]["verdict"]),
                entry,
                self.ask_for("carder", "card:" + key, paper_id=key, refs=refs),
            )
            card.evidence_refs = refs
            card.subtopic_ids = []
            card.source_kind = (
                "derived_summary"
                if card.card_source in {"snippet", "library:heuristic", "library:unknown"}
                else "model_summary"
            )
            state.cards.append(card)
        elif not card.subtopic_ids:
            card.subtopic_ids = [card.subtopic_id]
        for topic in accepted:
            if topic.id not in card.subtopic_ids:
                card.subtopic_ids.append(topic.id)
        self.refresh_coverage()
        self.save()
        if existing is None:
            self.record_finding(card)

    async def judge(
        self, topics: list[Subtopic], paper: Paper, snippet: EvidenceRef
    ) -> dict[str, tuple[float, str, str]]:  # subtopic id -> (probability, reason, evidence)
        """The relevance probability of the paper for each topic: one call for all of them."""
        key = paper.arxiv_id
        if len(topics) == 1:
            sub = topics[0]
            decision_key = canonical([sub.id, key])
            if self.decider.name.startswith("llm:"):
                judgement = await self.ask_for(
                    "relevance",
                    "relevance:" + decision_key,
                    paper_id=key,
                    refs=[snippet],
                    subtopic_id=sub.id,
                )(
                    RELEVANCE_INSTRUCTIONS,
                    relevance_view(self.config.question, paper)
                    + f"\nSubtopic: {sub.name}: {sub.description}",
                    RelevanceJudgement,
                )
                return {sub.id: (judgement.probability, judgement.reason, judgement.evidence)}

            async def decide() -> float:
                question = f"{self.config.question}\nTarget subtopic: {sub.name}: {sub.description}"
                return (await self.decider.probabilities(question, [paper]))[0]

            probability = await self.operation("screen:" + decision_key, decide)
            return {sub.id: (probability, "Retrieval similarity threshold", "")}
        ids = [t.id for t in topics]
        operation = canonical([key, ids])
        if self.decider.name.startswith("llm:"):
            result = await self.ask_for(
                "relevance", "relevance_topics:" + operation, paper_id=key, refs=[snippet]
            )(
                TOPIC_RELEVANCE_INSTRUCTIONS,
                topic_view(self.config.question, topics, paper),
                TopicJudgements,
            )
            given = {
                j.subtopic_id: (j.probability, j.reason, j.evidence) for j in result.judgements
            }
            missing = [i for i in ids if i not in given]
            if missing:
                self.state.log(
                    "screen_gap",
                    "The model left subtopics unjudged; they count as not supported.",
                    paper=key,
                    subtopics=missing,
                )
            gap = (0.0, "No judgement returned for this subtopic", "")
            return {i: given.get(i, gap) for i in ids}

        async def decide_all() -> list[float]:
            return await self.decider.topic_probabilities(self.config.question, topics, paper)

        probabilities = await self.operation("screen_topics:" + operation, decide_all)
        return {i: (p, "Jev noul probability", "") for i, p in zip(ids, probabilities, strict=True)}

    async def settle(
        self,
        sub: Subtopic,
        paper: Paper,
        snippet: EvidenceRef,
        probability: float,
        reason: str,
        evidence: str = "",
    ) -> None:
        """Route one pair's probability: accept, reject, or adjudicate the uncertain middle."""
        key = paper.arxiv_id
        decision_key = canonical([sub.id, key])
        probability = self.ground(probability, evidence, paper)
        verdict = Verdict(
            arxiv_id=key,
            probability=probability,
            route=route(probability, self.config),
            decided_by=self.decider.name,
        )
        include = verdict.route == "accept"
        if verdict.route == "adjudicate":
            if self.llm:
                decision = await self.ask_for(
                    "relevance",
                    "adjudicate:" + decision_key,
                    paper_id=key,
                    refs=[snippet],
                    subtopic_id=sub.id,
                )(
                    ADJUDICATION_INSTRUCTIONS,
                    relevance_view(self.config.question, paper)
                    + f"\nSubtopic: {sub.name}: {sub.description}",
                    Adjudication,
                )
                evidence = decision.evidence
                include, reason = decision.include and quotes(evidence, paper), decision.reason
            else:
                include = (
                    probability >= (self.config.accept_threshold + self.config.reject_threshold) / 2
                )
        self.record(sub, paper, verdict, include, reason, evidence)
        self.save()

    def ground(self, probability: float, evidence: str, paper: Paper) -> float:
        """An LLM may accept a pair only with the paper's own words as evidence.

        Without a quote that code finds in the title or snippet, a confident probability drops to
        the uncertain middle, where the adjudicator, under the same rule, decides. Jev and the
        offline decider give no quotes, so their probabilities stand.
        """
        if not self.decider.name.startswith("llm:"):
            return probability
        if probability >= self.config.accept_threshold and not quotes(evidence, paper):
            return (self.config.accept_threshold + self.config.reject_threshold) / 2
        return probability

    def record(
        self,
        sub: Subtopic,
        paper: Paper,
        verdict: Verdict,
        include: bool,
        reason: str,
        evidence: str = "",
    ) -> None:
        """Keep one pair's decision in the run state (saved by the caller)."""
        self.state.decisions[canonical([sub.id, paper.arxiv_id])] = {
            "include": include,
            "reason": reason,
            "evidence": evidence if include else "",
            "question_hash": digest(self.config.question),
            "subtopic": sub.id,
            "verdict": verdict.model_dump(),
            "source_version": self.state.source_version,
        }
        self.state.budget.relevance_calls += 1

    def snippet_ref(self, paper: Paper) -> EvidenceRef:
        """Store the retrieved snippet as evidence and return its reference."""
        key = paper.arxiv_id
        snippet = EvidenceRef(
            evidence_id=digest(key + "snippet" + digest(paper.snippet)),
            paper_id=key,
            source_type="snippet",
            content_hash=digest(paper.snippet),
            locator=f"retrieved_snippet:characters:0-{len(paper.snippet)}",
            source_kind="mixed",
        )
        self.storage.put_source(snippet, paper.snippet)
        return snippet

    @property
    def batching(self) -> bool:
        """Whether an LLM decider screens several papers per call."""
        return (
            self.llm is not None
            and self.decider.name.startswith("llm:")
            and self.decider.multi_topic
            and self.config.screen_batch > 1
        )

    async def screen_batch(self, sub: Subtopic, papers: list[Paper]) -> None:
        """Judge the open pairs of several queued papers in one LLM call, then adjudicate the
        uncertain ones in one more. screen_one then finds them decided and only cards papers.
        """
        state, question = self.state, self.config.question
        items: list[tuple[Paper, list[Subtopic]]] = []
        pairs = 0
        for paper in papers:
            key = paper.arxiv_id
            if len(state.cards) >= self.config.max_cards and not any(
                c.arxiv_id == key for c in state.cards
            ):
                continue
            topics = [sub] + [
                t
                for t in state.subtopics
                if t.id != sub.id and key not in state.seen_by_subtopic.get(t.id, [])
            ]
            topics = [t for t in topics if canonical([t.id, key]) not in state.decisions]
            if not topics:
                continue
            if items and pairs + len(topics) > MAX_BATCH_PAIRS:
                break
            items.append((paper, topics))
            pairs += len(topics)
        if len(items) < 2:
            return  # a single paper is judged by screen_one as before
        snippets = {paper.arxiv_id: self.snippet_ref(paper) for paper, _ in items}
        subtopics = list({t.id: t for _, topics in items for t in topics}.values())
        operation = canonical([[p.arxiv_id, [t.id for t in ts]] for p, ts in items])
        screened = await self.ask_for(
            "relevance", "relevance_batch:" + operation, refs=list(snippets.values())
        )(
            BATCH_RELEVANCE_INSTRUCTIONS,
            batch_view(question, subtopics, [p for p, _ in items]),
            BatchScreen,
        )
        given = {screen.paper_id: screen for screen in screened.papers}
        uncertain: list[tuple[Subtopic, Paper, Verdict, str]] = []
        for paper, topics in items:
            screen = given.get(paper.arxiv_id)
            for topic in topics:
                probability = screen.probabilities.get(topic.id) if screen else None
                evidence = screen.evidence.get(topic.id, "") if screen else ""
                if probability is None:
                    state.log(
                        "screen_gap",
                        "The model left a pair unjudged; it counts as not supported.",
                        paper=paper.arxiv_id,
                        subtopics=[topic.id],
                    )
                    probability, reason = 0.0, "No judgement returned for this subtopic"
                else:
                    probability, reason = min(1.0, max(0.0, float(probability))), screen.reason
                    probability = self.ground(probability, evidence, paper)
                verdict = Verdict(
                    arxiv_id=paper.arxiv_id,
                    probability=probability,
                    route=route(probability, self.config),
                    decided_by=self.decider.name,
                )
                if verdict.route == "adjudicate":
                    uncertain.append((topic, paper, verdict, reason))
                else:
                    accept = verdict.route == "accept"
                    self.record(topic, paper, verdict, accept, reason, evidence)
        if uncertain:
            decided = await self.ask_for(
                "relevance",
                "adjudicate_batch:" + canonical([[p.arxiv_id, t.id] for t, p, _, _ in uncertain]),
                refs=[snippets[p.arxiv_id] for _, p, _, _ in uncertain],
            )(
                BATCH_ADJUDICATION_INSTRUCTIONS,
                adjudication_view(question, [(t, p) for t, p, _, _ in uncertain]),
                BatchAdjudication,
            )
            by_pair = {(d.paper_id, d.subtopic_id): d for d in decided.decisions}
            for topic, paper, verdict, reason in uncertain:
                decision = by_pair.get((paper.arxiv_id, topic.id))
                if decision is None:  # the adjudicator skipped it: no evidence, no inclusion
                    self.record(topic, paper, verdict, False, reason)
                else:
                    include = decision.include and quotes(decision.evidence, paper)
                    self.record(topic, paper, verdict, include, decision.reason, decision.evidence)
        for paper, topics in items:  # now a candidate of each judged topic
            for topic in topics:
                seen = state.seen_by_subtopic.setdefault(topic.id, [])
                if paper.arxiv_id not in seen:
                    seen.append(paper.arxiv_id)
                    topic.retrieved += 1
        self.save()

    def reserve_for_report(self) -> bool:
        """True when the calls left are only enough to write the report: stop searching.

        One call per section that has cards, plus one for a rewrite. Without this reserve a
        search that uses the whole budget ends in an extractive report instead of a written one.
        """
        if self.llm is None:
            return False
        sections = sum(1 for s in self.state.subtopics if s.accepted)
        left = self.config.max_llm_calls - self.state.budget.llm_calls
        return sections > 0 and left <= sections + 1

    def refresh_coverage(self) -> None:
        """Count unique accepted papers per topic, not where the paper was first retrieved."""
        for sub in self.state.subtopics:
            sub.accepted = len({c.arxiv_id for c in self.state.cards if c.belongs_to(sub.id)})

    def record_finding(self, card: Card) -> None:
        """A derived card remains unverified even when a source is present."""
        self.storage.write_memory(
            Memory(
                project_id=self.state.project_id,
                origin_run_id=self.state.run_id,
                memory_type="finding",
                content=canonical(
                    {
                        "title": card.title,
                        "contribution": card.contribution,
                        "method": card.method,
                        "result": card.key_result,
                        "limitation": card.limitation,
                    }
                ),
                scope={
                    "paper_id": card.arxiv_id,
                    "question_hash": digest(self.config.question),
                },
                evidence_refs=card.evidence_refs,
                source_kind=card.source_kind,
                source_version=self.state.source_version,
            )
        )

    async def synthesis_batch(
        self, sub: Subtopic, cards: list[Card], operation: str
    ) -> tuple[str, list[str], list[str]]:
        """Split only at whole-paper boundaries; checkpoint the partition before its calls.

        A persisted partition is reused even if a later resume raises the input budget.
        Each leaf retains its full evidence and constraints. Joining leaf paragraphs does
        not add another model call or imply comparisons across separate evidence batches.
        """
        split_operation = "synthesis_split:" + operation
        split_key = self.key(split_operation)
        groups = None
        if split_key in self.state.completed_steps:
            groups = self.storage.artifact(split_key)
        if groups is None:
            view = synthesizer.synthesizer_view(self.config.question, sub, cards)
            # Each card with its original abstract; the mixed library entry repeats the abstract
            # and the card the view already shows, so it is left out unless it is all there is
            ask = self.ask_for(
                "synthesizer",
                operation,
                refs=[
                    r
                    for c in cards
                    for r in (
                        [r for r in c.evidence_refs if r.source_type == "abstract"]
                        or c.evidence_refs
                    )
                ],
            )
            allowed = {c.arxiv_id for c in cards}
            try:
                if ask:
                    text = (
                        await ask(
                            synthesizer.SECTION_INSTRUCTIONS,
                            view,
                            synthesizer.SectionDraft,
                        )
                    ).text
                    if synthesizer.verify(text, allowed)[2]:
                        text = (
                            await ask(
                                synthesizer.SECTION_INSTRUCTIONS,
                                view + "\nCite only: " + ", ".join(sorted(allowed)),
                                synthesizer.SectionDraft,
                            )
                        ).text
                else:
                    text = synthesizer.offline_section(cards)
                return synthesizer.verify(text, allowed)
            except NeedsSplitError:
                if len(cards) == 1:
                    raise  # Even one complete paper cannot fit: explicit user intervention.

                async def partition() -> list[list[str]]:
                    middle = len(cards) // 2
                    return [[c.arxiv_id for c in part] for part in (cards[:middle], cards[middle:])]

                groups = await self.operation(split_operation, partition)
                self.state.log(
                    "synthesis_split",
                    "Section split into whole-paper evidence batches; input budget unchanged.",
                    operation=operation,
                    groups=groups,
                )
                self.save()
        by_id = {c.arxiv_id: c for c in cards}
        parts = []
        for index, ids in enumerate(groups):
            parts.append(
                await self.synthesis_batch(
                    sub,
                    [by_id[paper_id] for paper_id in ids],
                    f"{operation}:part:{index}",
                )
            )
        return (
            "\n\n".join(p[0] for p in parts),
            list(dict.fromkeys(c for p in parts for c in p[1])),
            list(dict.fromkeys(c for p in parts for c in p[2])),
        )

    async def write_sections(self) -> None:
        """Checkpoint every completed section; only citation IDs are validated."""
        state = self.state
        for sub in state.subtopics:
            if any(s.subtopic_id == sub.id for s in state.sections):
                continue
            cards = [c for c in state.cards if c.belongs_to(sub.id)]
            if not cards:
                continue
            text, kept, removed = await self.synthesis_batch(sub, cards, "section:" + sub.id)
            state.sections.append(
                Section(subtopic_id=sub.id, heading=sub.name, text=text, citations=kept)
            )
            state.removed_citations.extend(removed)
            state.report = self.report()
            self.save()

    def report(self) -> Report:
        """Build a report without claiming semantic factual verification."""
        return Report(
            question=self.config.question,
            sections=self.state.sections,
            coverage={s.id: s.accepted for s in self.state.subtopics},
            removed_citations=self.state.removed_citations,
            written_by="model" if self.llm else "offline",
        )

    async def run(self) -> RunState:
        """Continue from durable boundaries; provider failures never switch cloud models."""
        state = self.state
        state.status, state.error = "running", None
        self.save()
        try:
            await self.prepare_memory()
            # Repair a crash between card checkpoint and its idempotent memory write.
            for card in state.cards:
                self.record_finding(card)
            self.refresh_coverage()
            while state.phase not in {"synthesis", "done"}:
                if state.phase == "plan":
                    state.subtopics = await planner.plan(
                        self.config.question, self.ask_for("planner", "plan")
                    )
                    state.log("plan", f"{len(state.subtopics)} subtopics")
                    state.phase = "search"
                elif state.phase in {"search", "replan"} and self.reserve_for_report():
                    state.log(
                        "stop",
                        "The calls left are reserved for the report; searching stops here.",
                        left=self.config.max_llm_calls - state.budget.llm_calls,
                    )
                    state.pending = {}
                    state.phase = "synthesis"
                elif state.phase == "replan":
                    more = await planner.replan(
                        state, self.ask_for("replanner", f"replan:{state.round_number}")
                    )
                    state.round_number += 1
                    state.phase = "search" if more else "synthesis"
                elif state.phase == "search":
                    state.budget.rounds = state.round_number
                    if not state.round_baseline:
                        state.round_baseline = {
                            s.id: [s.retrieved, s.accepted] for s in state.subtopics
                        }
                    if state.pending:
                        sub = next(s for s in state.subtopics if s.id == state.pending["subtopic"])
                        if state.pending["papers"]:
                            if self.batching:
                                window = state.pending["papers"][: self.config.screen_batch]
                                await self.screen_batch(
                                    sub, [Paper.model_validate(p) for p in window]
                                )
                            paper = Paper.model_validate(state.pending["papers"][0])
                            await self.screen_one(sub, paper)
                            state.pending["papers"].pop(0)
                        else:
                            state.pending = {}
                    else:
                        sub = next(
                            (
                                s
                                for s in sorted(state.subtopics, key=lambda s: (s.accepted, s.id))
                                if s.queries and not s.sparse
                            ),
                            None,
                        )
                        if sub:
                            query = sub.queries[0]
                            fresh = await self.search(sub, query)
                            state.pending = {
                                "subtopic": sub.id,
                                "query": query,
                                "papers": [p.model_dump() for p in fresh],
                            }
                            sub.queries.pop(0)
                            sub.tried.append(query)
                            sub.retrieved += len(fresh)
                            state.seen_by_subtopic.setdefault(sub.id, []).extend(
                                p.arxiv_id for p in fresh
                            )
                            state.seen = list(
                                dict.fromkeys([*state.seen, *(p.arxiv_id for p in fresh)])
                            )
                            state.log(
                                "search",
                                f"{sub.name}: {len(fresh)} new candidates for this subtopic",
                                query=query,
                            )
                        else:
                            new_total = accepted_total = 0
                            for s in state.subtopics:
                                before = state.round_baseline.get(s.id, [0, 0])
                                new, accepted = (
                                    s.retrieved - before[0],
                                    s.accepted - before[1],
                                )
                                s.novelty.append(round(accepted / max(1, new), 3))
                                new_total += new
                                accepted_total += accepted
                                if not new and s.tried:
                                    s.sparse = True
                            novelty = accepted_total / max(1, new_total)
                            state.quiet_rounds = (
                                state.quiet_rounds + 1 if novelty < self.config.novelty_stop else 0
                            )
                            state.round_baseline = {}
                            state.log("round", f"round {state.round_number} complete")
                            state.phase = (
                                "synthesis"
                                if state.round_number >= self.config.max_rounds
                                or state.quiet_rounds >= 2
                                else "replan"
                            )
                else:
                    raise RuntimeError("Unknown checkpoint phase")
                self.save()
            if state.phase == "synthesis":
                await self.write_sections()
            state.report = self.report()
            state.phase, state.status = "done", "done"
            state.log("done", f"{len(state.cards)} papers in the review")
        except BudgetExceededError as error:
            # Not done: the report so far is shown, the phase is kept, and a resume with a larger
            # budget continues from here. The budget check runs before any request is sent.
            state.log("stop", str(error))
            state.active_step = None
            partial = await synthesizer.write_report(state, None, partial=True)
            existing = {s.subtopic_id: s for s in state.sections}
            partial.sections = [existing.get(s.subtopic_id, s) for s in partial.sections]
            partial.written_by = (
                "partial:model+extractive" if existing else "extractive_budget_stop"
            )
            state.report, state.status = partial, "partial"
            state.error = f"{error}; resume with a larger budget to finish the review"
        except NeedsSplitError as error:
            state.active_step = None  # the builder stopped before any external request
            state.status, state.error = "needs_split", str(error)
        except asyncio.CancelledError:
            state.status = "interrupted"
            state.error = "Worker interrupted; unfinished external request may repeat on resume."
            self.save()
            raise
        except Exception as error:
            state.status = "failed"
            state.error = (
                str(error)
                if isinstance(error, ProviderError)
                else f"{type(error).__name__}: workflow operation failed"
            )
        self.save()
        return state
