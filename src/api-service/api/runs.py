"""Review runs: created by POST /reviews, executed in the background, read by GET /reviews/{id}.

Runs live in this process's memory, which is enough for one server; MS3 moves them to a store.
"""

import asyncio
import uuid
from collections.abc import Callable

from api.harness.contracts import RunConfig, RunState
from api.harness.llm import DeepSeekLLM, OpenAILLM, StructuredLLM
from api.harness.loop import Harness
from api.harness.relevance import JevDecider, LLMDecider, OfflineDecider, RelevanceDecider
from api.library_client import LibraryClient
from api.settings import Settings


def make_llm(settings: Settings) -> StructuredLLM | None:
    """The model for the LLM steps, or None to run the offline fallbacks."""
    if settings.llm_provider == "openai":
        return OpenAILLM(settings.openai_model)
    if settings.llm_provider == "deepseek":
        return DeepSeekLLM(settings.deepseek_model, base_url=settings.deepseek_base_url)
    return None


def make_decider(settings: Settings, llm: StructuredLLM | None) -> RelevanceDecider:
    """The relevance decider for the configured provider."""
    if settings.relevance_provider == "jev":
        return JevDecider(model=settings.jev_model)
    if settings.relevance_provider == "llm" and llm is not None:
        return LLMDecider(llm)
    return OfflineDecider()


class RunStore:
    """The runs of this process, and their background tasks."""

    def __init__(self) -> None:
        """Start empty."""
        self._runs: dict[str, RunState] = {}
        self._tasks: set[asyncio.Task] = set()

    def get(self, run_id: str) -> RunState | None:
        """One run, or None."""
        return self._runs.get(run_id)

    def all(self) -> list[RunState]:
        """Every run, newest first."""
        return list(reversed(self._runs.values()))

    def start(
        self,
        config: RunConfig,
        providers: dict[str, str],
        library_factory: Callable[[], LibraryClient],
        llm: StructuredLLM | None,
        decider: RelevanceDecider,
    ) -> RunState:
        """Create a run and execute it in the background."""
        state = RunState(run_id=uuid.uuid4().hex[:12], config=config, providers=providers)
        self._runs[state.run_id] = state

        async def execute() -> None:
            """Open a library session for the whole run, then run the harness."""
            try:
                async with library_factory() as library:
                    await Harness(state, library, llm, decider).run()
            except Exception as error:  # the library itself was unreachable
                state.status = "failed"
                state.error = f"{type(error).__name__}: {error}"

        task = asyncio.create_task(execute())
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return state
