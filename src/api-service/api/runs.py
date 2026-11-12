"""Persistent review lifecycle with fenced leases and explicit resume."""

import asyncio
import logging
import uuid
from collections.abc import Callable

from api.harness.contracts import RunConfig, RunState
from api.harness.llm import DeepSeekLLM, GeminiLLM, OpenAILLM, StructuredLLM
from api.harness.loop import Harness
from api.harness.relevance import (
    CloudRunDecider,
    JevDecider,
    LLMDecider,
    OfflineDecider,
    RelevanceDecider,
)
from api.library_client import LibraryClient
from api.memory import Memory
from api.settings import Settings
from api.storage import Storage


def make_llm(settings: Settings) -> StructuredLLM | None:
    """An explicit cloud provider never silently falls back."""
    if settings.llm_provider == "deepseek":
        return DeepSeekLLM(settings.deepseek_model)
    if settings.llm_provider == "gemini":
        return GeminiLLM(settings.gemini_model)
    if settings.llm_provider == "openai":
        return OpenAILLM(settings.openai_model)
    if settings.llm_provider != "offline":
        raise ValueError("Unknown LLM_PROVIDER")
    return None


def make_decider(settings: Settings, llm: StructuredLLM | None) -> RelevanceDecider:
    """Select relevance without changing the generation provider."""
    if settings.relevance_provider == "trained":
        if not settings.relevance_model_url:
            raise ValueError("RELEVANCE_MODEL_URL is required for RELEVANCE_PROVIDER=trained")
        return CloudRunDecider(settings.relevance_model_url)
    if settings.relevance_provider == "jev":
        return JevDecider(model=settings.jev_model)
    if settings.relevance_provider == "llm" and llm is not None:
        return LLMDecider(llm)
    if settings.relevance_provider == "offline":
        return OfflineDecider()
    raise ValueError("Unknown RELEVANCE_PROVIDER")


class RunStore:
    """Persistent records and this process's tasks (not its source of truth)."""

    def __init__(self, url: str = "sqlite://") -> None:
        """Open the existing storage and recover only expired leases."""
        self.storage = Storage(url)
        self.storage.recover_expired()
        self._tasks: set[asyncio.Task] = set()

    def get(self, run_id: str) -> RunState | None:
        """Read the last committed boundary."""
        self.storage.recover_expired()
        return self.storage.get(run_id)

    def all(self) -> list[RunState]:
        """Read history, including interrupted workers."""
        self.storage.recover_expired()
        return self.storage.all()

    def start(
        self,
        config: RunConfig,
        providers: dict[str, str],
        library_factory: Callable[[], LibraryClient],
        llm: StructuredLLM | None,
        decider: RelevanceDecider,
    ) -> RunState:
        """Create an isolated run or explicitly join a project; freeze effective constraints."""
        run_id = uuid.uuid4().hex[:12]
        project = config.project_id or f"run:{run_id}"
        explicit = dict(config.constraints)
        inherited = {
            m.scope["key"]: m.content
            for m in self.storage.list_memories(project)
            if m.memory_type == "constraint" and m.status == "active" and m.scope.get("key")
        }
        config = config.model_copy(update={"constraints": {**inherited, **explicit}})
        state = RunState(
            run_id=run_id,
            memory_policy=config.memory_mode,
            config_version="memory-v2" if config.memory_mode == "improved" else "memory-v1",
            coverage_version=2,
            research_policy="constrained-v1"
            if config.planning_mode == "minimal"
            else "expansion-v1",
            planning_revision="v2.1"
            if config.planning_mode == "minimal"
            else "compact-v2.1"
            if config.planning_mode == "compact"
            else "v1",
            output_policy="bounded-v2",
            scope_revision="v1.3",
            project_id=project,
            config=config,
            providers={
                **providers,
                "llm_provider": llm.provider if llm else "offline",
            },
        )
        self.storage.create(state)
        for key, value in explicit.items():
            self.storage.write_memory(
                Memory(
                    project_id=project,
                    origin_run_id=run_id,
                    memory_type="constraint",
                    content=value,
                    scope={"key": key},
                    source_kind="user",
                )
            )
        self._launch(state, library_factory, llm, decider)
        return state

    def resume(
        self,
        run_id: str,
        library_factory: Callable[[], LibraryClient],
        llm: StructuredLLM | None,
        decider: RelevanceDecider,
        input_token_budget: int | None = None,
        max_llm_calls: int | None = None,
        max_api_attempts: int | None = None,
    ) -> RunState:
        """Resume the same run; a new question must use start instead."""
        state = self.get(run_id)
        if state is None:
            raise KeyError(run_id)
        if state.status not in {"failed", "interrupted", "needs_split", "partial"}:
            raise ValueError("Run is active or already complete")
        for name, value, top in [
            ("max_llm_calls", max_llm_calls, 400),
            ("max_api_attempts", max_api_attempts, 1200),
        ]:
            if value is not None:  # a budget may only grow: what was spent stays spent
                if not getattr(state.config, name) <= value <= top:
                    raise ValueError(f"Resume can only increase {name}, up to {top}")
                setattr(state.config, name, value)
        if state.providers.get("llm") != (llm.name if llm else "offline"):
            raise ValueError(
                "Resume requires the original model; create a new run to change models"
            )
        if state.providers.get("relevance") != decider.name:
            raise ValueError("Resume requires the original relevance provider")
        if input_token_budget is not None:
            if not state.config.input_token_budget <= input_token_budget <= 100000:
                raise ValueError("Resume can only increase input budget up to 100000")
            state.config.input_token_budget = input_token_budget
        self._launch(state, library_factory, llm, decider)
        return state

    def _launch(
        self,
        state: RunState,
        library_factory: Callable[[], LibraryClient],
        llm: StructuredLLM | None,
        decider: RelevanceDecider,
    ) -> None:
        owner = uuid.uuid4().hex
        if not self.storage.acquire(state.run_id, owner, state.state_version):
            raise ValueError("Run is leased by another worker")
        state.status, state.error = "running", None
        self.storage.save(state, owner)

        async def execute() -> None:
            async def heartbeat() -> None:
                while True:
                    await asyncio.sleep(15)
                    if not self.storage.heartbeat(state.run_id, owner):
                        return

            pulse = asyncio.create_task(heartbeat())
            try:
                async with library_factory() as library:
                    await Harness(state, library, llm, decider, self.storage, owner).run()
                if (
                    state.status == "done"
                    and state.memory_policy == "improved"
                    and state.config.distillation_enabled
                ):
                    from api.memory_maintenance import maintain

                    try:
                        await maintain(state, self.storage, llm)
                    except Exception:
                        logging.getLogger(__name__).exception(
                            "Post-run memory maintenance failed"
                        )  # Maintenance never downgrades a completed report.
            except asyncio.CancelledError:
                if state.status != "done":
                    state.status = "interrupted"
                    state.error = (
                        "Service shutdown; unfinished external calls may repeat on resume."
                    )
                    self.storage.save(state, owner)
            except Exception as error:
                state.status = "failed"
                state.error = f"{type(error).__name__}: library or storage unavailable"
                self.storage.save(state, owner)
            finally:
                pulse.cancel()
                await asyncio.gather(pulse, return_exceptions=True)
                self.storage.release(state.run_id, owner)

        task = asyncio.create_task(execute())
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def close(self) -> None:
        """Graceful shutdown checkpoints tasks before releasing their leases."""
        tasks = list(self._tasks)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self.storage.engine.dispose()
