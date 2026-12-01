"""Checkpointed state machine; every workflow LLM call uses ContextBuilder."""

import asyncio
import re
from collections.abc import Awaitable, Callable
from typing import Any

from api.harness import carder, planner, scope, synthesizer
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
    provider_output_policy,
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
        "snippet": snippet,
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
        self.memory_revision = 0
        self.invalid_memory_ids: list[str] = []
        self.validated_papers: set[str] = set()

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
            result = await self.library.call(name, arguments)
            if (
                name == "read_paper"
                and self.state.memory_policy == "improved"
                and isinstance(result, str)
            ):
                self.register_entry(arguments["arxiv_id"], result, observe=True)
                self.validated_papers.add(arguments["arxiv_id"])
            return result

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
                bounded = self.state.output_policy == "bounded-v2"
                attempt_key = self.key(call_id)
                attempt_state = self.state.operation_attempts.get(attempt_key, {})
                if bounded and attempt_state.get("attempts", 0) >= 2:
                    raise ProviderError("Operation attempt budget exhausted across restarts")
                if self.state.budget.llm_calls >= self.config.max_llm_calls and not (
                    bounded and attempt_state.get("logical_reserved")
                ):
                    raise BudgetExceededError("LLM call budget exhausted")
                extra = {}
                if self.state.memory_policy == "improved":
                    await self.refresh_memory()
                    extra = {
                        "memory_revision": self.memory_revision,
                        "invalid_memory_ids": self.invalid_memory_ids,
                    }
                    if (
                        role in {"planner", "replanner"}
                        and not any(e.kind == "compaction_failure" for e in self.state.events)
                        and not (
                            role == "planner"
                            and self.state.research_policy in {"constrained-v1", "expansion-v1"}
                        )
                    ):
                        from api.memory_compaction import compact_history

                        try:
                            summary = compact_history(self.state, self.memories, self.storage)
                        except Exception as error:
                            self.state.log(
                                "compaction_failure",
                                "History preserved; using bounded current state "
                                "after summary failure.",
                                error_type=type(error).__name__,
                            )
                            summary = None
                        if summary:
                            extra.update(working_summary_id=summary[0], working_summary=summary[1])
                ref_list = refs or []
                task_prompt = prompt
                if role in {"relevance", "replanner", "synthesizer"} and self.state.plan_result:
                    task_prompt += (
                        "\nAdvisory plan interpretation (not user constraints):\n"
                        + canonical(
                            {
                                "aspects": self.state.plan_result.get("aspects", []),
                                "question_expansion": self.state.question_expansion,
                            }
                        )
                    )
                budget = min(
                    self.config.input_token_budget,
                    getattr(self.llm, "context_window", 32768)
                    - getattr(self.llm, "output_tokens", 4096)
                    - 1024,
                )
                if bounded:
                    budget -= 1536  # bounded validation feedback stays inside the input budget
                bundle = ContextBuilder(self.memories).build_context(
                    role,
                    self.state,
                    {
                        **extra,
                        "retrieval_query": " ".join(
                            s.name + " " + s.description
                            for s in self.state.subtopics
                            if not subtopic_id or s.id == subtopic_id
                        ),
                        "goal": role + ": " + operation,
                        "instructions": instructions,
                        "prompt": task_prompt,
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
                if bounded and attempt_state.get("context_id"):
                    saved_context = self.storage.artifact(attempt_state["context_id"])
                    if not saved_context:
                        raise ProviderError("Saved unfinished operation context is missing")
                    bundle = type(bundle).model_validate(saved_context)
                context_id = f"context:{self.state.run_id}:{digest(canonical(bundle.model_dump()))}"
                self.storage.put_artifact(context_id, bundle.model_dump(mode="json"))
                if self.state.memory_policy == "improved":
                    self.storage.record_selection(
                        self.state.project_id,
                        self.state.run_id,
                        call_id,
                        context_id,
                        bundle.model_dump(mode="json"),
                    )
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
                if not bounded or not attempt_state.get("logical_reserved"):
                    self.state.budget.llm_calls += 1
                if bounded:
                    attempt_state = self.state.operation_attempts.setdefault(attempt_key, {})
                    identity = digest(canonical([instructions, prompt, schema.model_json_schema()]))
                    if attempt_state.get("identity", identity) != identity:
                        raise ProviderError("Unfinished operation prompt/schema identity changed")
                    attempt_state.update(
                        identity=identity, logical_reserved=True, context_id=context_id
                    )
                self.save()

                def observe(event: dict) -> None:
                    if bounded:
                        if event["event"] == "started":
                            if attempt_state.get("attempts", 0) >= 2:
                                raise ProviderError(
                                    "Operation attempt budget exhausted across restarts"
                                )
                            attempt_state["attempts"] = attempt_state.get("attempts", 0) + 1
                        else:
                            attempt_state["last_status"] = event.get("status")
                            attempt_state["last_error"] = event.get("validation_error", "")
                    self.observe(event)

                def record_material(value: dict) -> None:
                    if (
                        value["kind"] == "request"
                        and sum(len(m["content"].encode("utf-8")) + 32 for m in value["messages"])
                        > budget + 1536
                    ):
                        raise NeedsSplitError("Repair request exceeds mandatory context budget")
                    artifact = (
                        f"{attempt_key}:attempt:{attempt_state.get('attempts', 0)}:{value['kind']}"
                    )
                    self.storage.put_artifact(artifact, value)
                    ids = attempt_state.setdefault("artifacts", [])
                    if artifact not in ids:
                        ids.append(artifact)
                    self.save()

                token = attempt_observer.set(observe)
                output_token = provider_output_policy.set(
                    {
                        "remaining": 2 - attempt_state.get("attempts", 0),
                        "last_error": attempt_state.get("last_error", ""),
                        "record": record_material,
                    }
                    if bounded
                    else None
                )
                try:
                    result = await self.llm.parse(
                        bundle.messages[0]["content"],
                        bundle.messages[1]["content"],
                        schema,
                    )
                    return result.model_dump(mode="json")
                finally:
                    provider_output_policy.reset(output_token)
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
        if self.state.memory_policy == "off":
            self.memories = []
            self.state.memory_ids = []
            self.save()
            return
        if self.state.memory_policy == "improved":
            await self.refresh_memory()
            return
        for m in self.storage.list_memories(self.state.project_id):
            if m.schema_version >= 2 or m.status != "active" or m.memory_type != "finding":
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
        self.memories = [
            m for m in self.storage.list_memories(self.state.project_id) if m.schema_version == 1
        ]
        self.state.memory_ids = [m.memory_id for m in self.memories if m.status == "active"]
        self.save()

    async def refresh_memory(self) -> None:
        """Refresh at call boundaries and validate actual source dependencies, not library size."""
        _, candidates = self.storage.memory_snapshot(self.state.project_id)
        unavailable = set()
        for memory in candidates:
            if memory.status != "active" or not (
                memory.memory_type == "finding" or memory.dependency_refs
            ):
                continue
            if memory.scope.get("question_hash") not in {None, digest(self.config.question)}:
                continue
            for ref in memory.dependency_refs or memory.evidence_refs:
                if ref.paper_id in self.validated_papers:
                    continue
                try:
                    self.state.budget.tool_calls += 1
                    entry = await self.library.call("read_paper", {"arxiv_id": ref.paper_id})
                    if not isinstance(entry, str) or not entry.strip():
                        raise ValueError("Evidence unavailable")
                    self.register_entry(ref.paper_id, entry, observe=True)
                    self.validated_papers.add(ref.paper_id)
                except Exception:
                    unavailable.add(ref.paper_id)
        self.memory_revision, self.memories = self.storage.memory_snapshot(self.state.project_id)
        self.invalid_memory_ids = [
            m.memory_id
            for m in self.memories
            if not self.storage.evidence_valid(m)
            or any(r.paper_id in unavailable for r in m.dependency_refs or m.evidence_refs)
        ]
        self.state.memory_ids = [
            m.memory_id
            for m in self.memories
            if m.status == "active"
            and m.verification_status != "unsupported"
            and m.memory_id not in self.invalid_memory_ids
        ]
        self.save()

    def register_entry(
        self, paper_id: str, entry: str, *, observe: bool | None = None
    ) -> list[EvidenceRef]:
        """Retain the original abstract and the mixed, derived library entry separately."""
        ref, text = evidence(paper_id, entry)
        self.storage.put_source(
            ref,
            text,
            observe=observe if observe is not None else self.state.memory_policy != "improved",
            owner=self.owner,
            run_id=self.state.run_id,
        )
        full = EvidenceRef(
            evidence_id=digest(paper_id + "library_entry" + digest(entry)),
            paper_id=paper_id,
            source_type="library_entry",
            content_hash=digest(entry),
            locator=f"library_entry:characters:0-{len(entry)}",
            source_kind="mixed",
        )
        self.storage.put_source(
            full,
            entry,
            observe=observe if observe is not None else self.state.memory_policy != "improved",
            owner=self.owner,
            run_id=self.state.run_id,
        )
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
        papers = []
        for r in results.values():
            # Search chunks locate papers; screening needs their complete original abstract.
            # Reuse the durable read for carding and subsequent queries. Never include the
            # generated card or citation sections as screening evidence.
            entry = await self.tool("read_paper", arxiv_id=r["arxiv_id"])
            fields = entry_fields(entry)
            snippet = fields["snippet"]
            if not re.search(r"^## Abstract\s*\n", entry, re.MULTILINE):
                snippet = r.get("snippet") or ""
            papers.append(
                Paper(
                    arxiv_id=r["arxiv_id"],
                    title=r.get("title") or "",
                    year=r.get("year"),
                    snippet=snippet,
                    similarity=float(r.get("similarity") or 0),
                    found_by=query,
                    retrieval_signals=r.get("signals") or r.get("found_by") or [],
                    matched_concepts=r.get("concepts") or [],
                    related_to=r.get("related_to") or [],
                    subtopic_id=subtopic.id,
                )
            )
        return papers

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
        if self.state.research_policy != "legacy" and open_topics:
            await scope.screen(self, [(paper, open_topics)])
            open_topics = []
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
            if state.memory_policy != "off":
                self.storage.write_memory(
                    Memory(
                        project_id=state.project_id,
                        origin_run_id=state.run_id,
                        origin_step_id=state.active_step or state.phase,
                        memory_type="decision",
                        schema_version=2 if state.memory_policy == "improved" else 1,
                        scope_kind="question" if state.memory_policy == "improved" else "legacy",
                        content=canonical({"paper_id": key, **decision}),
                        scope={
                            "question_hash": digest(self.config.question),
                            "paper_id": key,
                            "subtopic": topic.id,
                        },
                        source_kind="event",
                        source_version=state.source_version,
                        evidence_refs=[snippet],
                    ),
                    owner=self.owner,
                )
            if decision["include"] and (
                state.research_policy == "legacy"
                or (
                    scope.scope_passes(self, paper)
                    and decision.get("scope", {}).get("policy") == scope.pin_policy(state)["policy"]
                    and scope.evidence_matches(self, decision.get("evidence", ""), paper)
                )
            ):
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
        if self.state.research_policy != "legacy":
            include = (
                include
                and scope.scope_passes(self, paper)
                and any(t.id == sub.id for t in self.state.subtopics)
                and scope.evidence_matches(self, evidence, paper)
            )
            if not include:
                verdict = verdict.model_copy(update={"route": "reject"})
        self.state.decisions[canonical([sub.id, paper.arxiv_id])] = {
            "include": include,
            "reason": reason,
            "evidence": evidence if include else "",
            "question_hash": digest(self.config.question),
            "subtopic": sub.id,
            "verdict": verdict.model_dump(),
            "source_version": self.state.source_version,
            **(
                {"scope": dict(self.state.scope_results.get(paper.arxiv_id, {}))}
                if self.state.research_policy != "legacy"
                else {}
            ),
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
        state = self.state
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
        await self.screen_within_budget(items)

    async def screen_within_budget(self, items: list[tuple[Paper, list[Subtopic]]]) -> None:
        """Screen the items in one call, halving the window into whole papers until it fits.

        Complete abstracts can make a full window exceed the input budget. The oversized request
        never reaches the model, so a smaller window is safe, as synthesis splits a section; the
        papers left out are screened by the next window. A single paper that cannot fit, or an
        overflow after a model call of this window already ran, still stops for the user.
        """
        calls = self.state.budget.llm_calls
        try:
            await self.screen_items(items)
        except NeedsSplitError:
            if len(items) < 2 or self.state.budget.llm_calls != calls:
                raise
            kept = items[: len(items) // 2]
            self.state.log(
                "screen_split",
                "Screening window split into fewer whole papers; input budget unchanged.",
                papers=[paper.arxiv_id for paper, _ in items],
                kept=[paper.arxiv_id for paper, _ in kept],
            )
            self.save()
            await self.screen_within_budget(kept)

    async def screen_items(self, items: list[tuple[Paper, list[Subtopic]]]) -> None:
        """One screening call over the items, then one adjudication call for uncertain pairs."""
        state, question = self.state, self.config.question
        if state.research_policy != "legacy":
            await scope.screen(self, items)
            return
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
        if self.state.memory_policy == "off":
            return
        if self.state.memory_policy == "improved":
            self.record_paper_knowledge(card)
            return
        self.storage.write_memory(
            Memory(
                project_id=self.state.project_id,
                origin_run_id=self.state.run_id,
                origin_step_id=self.state.active_step or self.state.phase,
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

    def record_paper_knowledge(self, card: Card) -> None:
        """Extract original abstract sentences; never remove scope from old generated cards."""
        for ref in card.evidence_refs:
            if ref.source_type != "abstract" or ref.source_kind != "original":
                continue
            source = self.storage.source(ref.evidence_id)
            if not source:
                continue
            for sentence in re.split(r"(?<=[.!?])\s+", source["text"])[:4]:
                if not 20 <= len(sentence) <= 1500:
                    continue
                candidate = Memory(
                    project_id=self.state.project_id,
                    origin_run_id=self.state.run_id,
                    origin_step_id=self.state.active_step or self.state.phase,
                    memory_type="finding",
                    schema_version=2,
                    scope_kind="paper",
                    scope={"paper_id": card.arxiv_id, "title": card.title},
                    content=sentence,
                    quote=sentence,
                    evidence_refs=card.evidence_refs,
                    dependency_refs=[ref],
                    source_kind="original",
                    source_version=self.state.source_version,
                    claim_key=digest(canonical([card.arxiv_id, ref.content_hash, sentence])),
                    year=card.year,
                )
                entry = next(
                    (
                        self.storage.source(r.evidence_id)
                        for r in card.evidence_refs
                        if r.source_type == "library_entry"
                    ),
                    None,
                )
                if entry:
                    category = entry_fields(entry["text"]).get("primary_category")
                    candidate.categories = [category] if category else []
                self.storage.write_memory(candidate, owner=self.owner)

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
        sections = list(self.state.sections)
        if self.state.research_policy != "legacy" and not self.state.cards:
            sections.append(
                Section(
                    subtopic_id="scope-gap",
                    heading="Evidence gap",
                    text="No papers with both verified original-question scope "
                    "and supported topic membership were retained. "
                    "The original question remains unanswered by this run. "
                    "This is not evidence that relevant papers do not exist.",
                    citations=[],
                )
            )
        return Report(
            question=self.config.question,
            sections=sections,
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
                    if state.research_policy == "expansion-v1" and self.llm:
                        from api.harness.skills.registry import pin_skill

                        snapshot = pin_skill(state)
                        self.save((f"skill:{state.run_id}:{snapshot['content_hash']}", snapshot))
                    state.subtopics = await planner.plan_state(
                        state, self.ask_for("planner", "plan")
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
