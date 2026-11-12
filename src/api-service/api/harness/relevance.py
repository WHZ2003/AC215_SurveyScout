"""Relevance: is this paper part of the review? The TA's suggestion is Jev, a decision model.

Four deciders give a probability that a paper is relevant to the question:

    CloudRunDecider the SurveyScout relevance model deployed as a serverless API
    JevDecider      TypeSafe's Jev, a yes-or-no ("noul") question; calibrated, cheap, no text
    LLMDecider      an LLM asked for a probability; the baseline Jev is compared against
    OfflineDecider  the retrieval similarity itself; no key, for demos and tests

Jev and the LLM also judge one paper against every subtopic at once (topic_view): one Jev
request carries one noul question per subtopic, and one LLM call fills one judgement per
subtopic. Each paper is then placed in every subtopic it fits, whichever query found it, and a
review needs one relevance call per paper instead of one per (subtopic, paper) pair.

The router turns a probability into a route: accept above one threshold, reject below another,
and send the uncertain middle band to an LLM adjudicator, so the expensive model only sees the
hard cases (docs/architecture.md).
"""

import asyncio
import os
import re
from typing import Literal, Protocol

import httpx
from pydantic import BaseModel, Field

from api.harness.context import relevance_view
from api.harness.contracts import Paper, RunConfig, Subtopic, Verdict
from api.harness.llm import StructuredLLM

JEV_URL = "https://api.typesafe.ai/v1/systemone"
RELEVANCE_QUESTION = (
    "Would a careful researcher include this paper in a literature review that answers the "
    "research question?"
)


class RelevanceDecider(Protocol):
    """Anything that gives each paper a probability of being relevant."""

    name: str
    multi_topic: bool  # can judge one paper against every subtopic in one call

    async def probabilities(self, question: str, papers: list[Paper]) -> list[float]:
        """One probability per paper, in order."""
        ...


class OfflineDecider:
    """Use the retrieval similarity as the probability. Weak, but needs nothing."""

    name = "offline"
    multi_topic = False  # a similarity belongs to the query that found the paper, not to a topic

    async def probabilities(self, question: str, papers: list[Paper]) -> list[float]:
        """Clamp each similarity into [0, 1]."""
        return [min(1.0, max(0.0, p.similarity)) for p in papers]


class CloudRunDecider:
    """Call SurveyScout's versioned relevance service with bounded inference batches."""

    multi_topic = True

    def __init__(
        self,
        url: str,
        client: httpx.AsyncClient | None = None,
        timeout: float = 30,
    ) -> None:
        """Configure the serverless model endpoint."""
        self._url = url.rstrip("/")
        self._client = client
        self._timeout = timeout
        self.name = "trained:cloud-run"

    @staticmethod
    def _instance(question: str, paper: Paper, subtopic: str | None = None) -> dict[str, object]:
        """Translate the harness contract into the serving contract."""
        return {
            "question": question,
            "subtopic": subtopic,
            "paper": {
                "arxiv_id": paper.arxiv_id,
                "title": paper.title,
                "snippet": paper.snippet,
                "year": paper.year,
                "similarity": paper.similarity,
            },
        }

    async def _predict(self, instances: list[dict[str, object]]) -> list[float]:
        """Return ordered probabilities from one service call."""

        async def ask(client: httpx.AsyncClient) -> list[float]:
            probabilities = []
            for offset in range(0, len(instances), 64):
                batch = instances[offset : offset + 64]
                response = await client.post(f"{self._url}/predict", json={"instances": batch})
                response.raise_for_status()
                predictions = response.json()["predictions"]
                if len(predictions) != len(batch):
                    raise ValueError("Relevance service returned the wrong number of predictions")
                probabilities.extend(float(prediction["probability"]) for prediction in predictions)
            return probabilities

        if self._client is not None:
            return await ask(self._client)
        async with httpx.AsyncClient(timeout=self._timeout) as client:
            return await ask(client)

    async def probabilities(self, question: str, papers: list[Paper]) -> list[float]:
        """Judge a bounded batch of papers against the review question."""
        return await self._predict([self._instance(question, paper) for paper in papers])

    async def topic_probabilities(
        self, question: str, subtopics: list[Subtopic], paper: Paper
    ) -> list[float]:
        """Judge one paper independently against every supplied subtopic."""
        return await self._predict(
            [
                self._instance(question, paper, f"{subtopic.name}: {subtopic.description}")
                for subtopic in subtopics
            ]
        )


MIN_QUOTE_WORDS = 4
_WORDS = re.compile(r"[a-z0-9]+")


def quotes(evidence: str, paper: Paper) -> bool:
    """Whether the evidence is the paper's own words: four or more words, found in its title or
    snippet (case, punctuation and spacing ignored). Code checks this, not the model."""
    quote = " ".join(_WORDS.findall(evidence.lower()))
    text = " ".join(_WORDS.findall(f"{paper.title} {paper.snippet}".lower()))
    return len(quote.split()) >= MIN_QUOTE_WORDS and f" {quote} " in f" {text} "


def topic_question(subtopic: Subtopic) -> str:
    """The yes-or-no question that places a paper in one subtopic."""
    return (
        "Does this paper directly address this part of the research question: "
        f"{subtopic.name}: {subtopic.description}?"
    )


def topic_view(question: str, subtopics: list[Subtopic], paper: Paper) -> str:
    """One paper and the subtopics it is judged against, as the multi-topic screen sees them."""
    lines = [relevance_view(question, paper), "", "Subtopics:"]
    lines += [f"- {s.id}: {s.name}: {s.description}" for s in subtopics]
    return "\n".join(lines)


class JevDecider:
    """Ask Jev one yes-or-no question per paper; requests run concurrently."""

    multi_topic = True

    def __init__(
        self,
        api_key: str | None = None,  # TYPESAFE_API_KEY
        model: str = "jev-latest",  # the model identifier Jev's quickstart uses
        url: str = JEV_URL,
        client: httpx.AsyncClient | None = None,  # injected in tests
        concurrency: int = 8,
    ) -> None:
        """Configure the client."""
        self._api_key = api_key or os.environ.get("TYPESAFE_API_KEY", "")
        self._model = model
        self._url = url
        self._client = client
        self._semaphore = asyncio.Semaphore(concurrency)
        self.name = f"jev:{model}"

    async def _one(self, client: httpx.AsyncClient, question: str, paper: Paper) -> float:
        """One request: the paper is the state, relevance is a noul question."""
        body = {
            "model": self._model,
            "state": relevance_view(question, paper),
            "questions": {"relevant": {"type": "noul", "instructions": RELEVANCE_QUESTION}},
        }
        async with self._semaphore:
            response = await client.post(
                self._url, json=body, headers={"Authorization": f"Bearer {self._api_key}"}
            )
        response.raise_for_status()
        return float(response.json()["answers"]["relevant"]["noul"])

    async def probabilities(self, question: str, papers: list[Paper]) -> list[float]:
        """All papers at once, with at most `concurrency` requests in flight."""
        if self._client is not None:
            return list(
                await asyncio.gather(*(self._one(self._client, question, p) for p in papers))
            )
        async with httpx.AsyncClient(timeout=30) as client:
            return list(await asyncio.gather(*(self._one(client, question, p) for p in papers)))

    async def topic_probabilities(
        self, question: str, subtopics: list[Subtopic], paper: Paper
    ) -> list[float]:  # one probability per subtopic, in order
        """One request, one noul question per subtopic: Jev answers them independently."""
        body = {
            "model": self._model,
            "state": relevance_view(question, paper),
            "questions": {
                f"topic_{i}": {"type": "noul", "instructions": topic_question(s)}
                for i, s in enumerate(subtopics)
            },
        }

        async def ask(client: httpx.AsyncClient) -> list[float]:
            async with self._semaphore:
                response = await client.post(
                    self._url, json=body, headers={"Authorization": f"Bearer {self._api_key}"}
                )
            response.raise_for_status()
            answers = response.json()["answers"]
            return [float(answers[f"topic_{i}"]["noul"]) for i in range(len(subtopics))]

        if self._client is not None:
            return await ask(self._client)
        async with httpx.AsyncClient(timeout=30) as client:
            return await ask(client)


class RelevanceJudgement(BaseModel):
    """What the LLM decider fills."""

    probability: float = Field(ge=0, le=1, description="Probability that the paper belongs")
    reason: str = Field(description="One sentence")
    evidence: str = Field(
        default="",
        description="5 to 25 consecutive words copied exactly from the title or snippet that "
        "show the paper addresses this; empty when it does not",
    )


RELEVANCE_INSTRUCTIONS = (
    "You screen papers for a literature review. Given the research question and one paper's "
    "title and snippet, give the probability that the paper belongs in the review. "
    "When a target subtopic is supplied, assess direct support for THAT subtopic as well as "
    "the research question. General relevance to the review is insufficient. Explain the "
    "specific topic fit using the available evidence. A paper can fit multiple subtopics; "
    "do not assume its retrieval query or an earlier topic decision establishes its category."
    "Ground every probability of 0.5 or more in the paper's own words: copy 5 to 25 "
    "consecutive words from its title or snippet as evidence. Without such words, give at "
    "most 0.3."
)


class TopicJudgement(BaseModel):
    """The multi-topic screen's judgement of one paper for one subtopic."""

    subtopic_id: str = Field(description="The id of the subtopic, as listed")
    probability: float = Field(ge=0, le=1, description="Probability that the paper belongs there")
    reason: str = Field(description="One sentence")
    evidence: str = Field(
        default="",
        description="5 to 25 consecutive words copied exactly from the title or snippet that "
        "show the paper addresses this; empty when it does not",
    )


class TopicJudgements(BaseModel):
    """What the LLM fills when it judges one paper against every subtopic."""

    judgements: list[TopicJudgement] = Field(description="One judgement per listed subtopic")


TOPIC_RELEVANCE_INSTRUCTIONS = (
    "You screen papers for a literature review. Given the research question, one paper's title "
    "and snippet, and the review's subtopics, give for EVERY listed subtopic the probability "
    "that the paper directly supports that subtopic. Judge each subtopic on its own: a paper can "
    "fit several subtopics or none, and general relevance to the review is not enough for any "
    "of them. Return one judgement per subtopic id, with a one-sentence reason."
    "Ground every probability of 0.5 or more in the paper's own words: copy 5 to 25 "
    "consecutive words from its title or snippet as evidence. Without such words, give at "
    "most 0.3."
)


class LLMDecider:
    """Ask an LLM for a probability: the baseline for comparing with Jev."""

    multi_topic = True

    def __init__(self, llm: StructuredLLM) -> None:
        """Wrap a structured LLM."""
        self._llm = llm
        self.name = f"llm:{llm.name}"

    async def probabilities(self, question: str, papers: list[Paper]) -> list[float]:
        """One call per paper, concurrently."""
        judgements = await asyncio.gather(
            *(
                self._llm.parse(
                    RELEVANCE_INSTRUCTIONS, relevance_view(question, p), RelevanceJudgement
                )
                for p in papers
            )
        )
        return [j.probability for j in judgements]


def route(probability: float, config: RunConfig) -> Literal["accept", "reject", "adjudicate"]:
    """Accept, reject, or send the uncertain middle band to the adjudicator."""
    if probability >= config.accept_threshold:
        return "accept"
    if probability <= config.reject_threshold:
        return "reject"
    return "adjudicate"


def verdicts(
    papers: list[Paper], probabilities: list[float], config: RunConfig, decided_by: str
) -> list[Verdict]:
    """Pair papers with their probabilities and routes."""
    return [
        Verdict(
            arxiv_id=p.arxiv_id,
            probability=round(prob, 4),
            route=route(prob, config),
            decided_by=decided_by,
        )
        for p, prob in zip(papers, probabilities, strict=True)
    ]


class Adjudication(BaseModel):
    """What the adjudicator fills for an uncertain paper."""

    include: bool = Field(description="Whether the paper belongs in the review")
    reason: str = Field(description="One sentence")
    evidence: str = Field(
        default="",
        description="5 to 25 consecutive words copied exactly from the title or snippet that "
        "show the paper addresses this; empty when it does not",
    )


ADJUDICATION_INSTRUCTIONS = (
    "A first screen was unsure whether this paper belongs in a literature review on the research "
    "question. Decide: include it or not. Prefer precision: include only clearly relevant papers. "
    "When a target subtopic is provided, include only if the evidence directly supports that "
    "subtopic, not merely another part of the review."
    "Include only with evidence: 5 to 25 consecutive words copied exactly from the title or "
    "snippet that show the paper addresses the subtopic itself."
)


# Batched screening: several papers, every open subtopic, one call. With an LLM as the decider,
# most candidates of a large library are clearly off-topic, and judging them one call each used
# a review's whole call budget in its first round.
# Complete original abstracts are mandatory task material. ContextBuilder enforces
# the input budget explicitly instead of dropping evidence at an arbitrary offset.


class PaperScreen(BaseModel):
    """The batch screen's judgement of one paper against the listed subtopics."""

    paper_id: str = Field(description="The paper's id, as listed")
    probabilities: dict[str, float] = Field(
        description="For every listed subtopic id, the probability in [0, 1] that the paper "
        "directly supports that subtopic"
    )
    reason: str = Field(description="At most 20 words: which subtopics it supports, and why")
    evidence: dict[str, str] = Field(
        default_factory=dict,
        description="For every subtopic id given 0.5 or more: 5 to 25 consecutive words copied "
        "exactly from the paper's title or snippet that show it addresses that subtopic",
    )


class BatchScreen(BaseModel):
    """What the LLM fills when it screens several papers at once."""

    papers: list[PaperScreen] = Field(description="One entry per listed paper")


BATCH_RELEVANCE_INSTRUCTIONS = (
    "You screen papers for a literature review. Given the research question, its subtopics, and "
    "several papers (title and snippet), give for EVERY paper and EVERY listed subtopic id the "
    "probability that the paper directly supports that subtopic. Judge each pair on its own: a "
    "paper can fit several subtopics or none, and general relevance to the review is not enough. "
    "Most retrieved papers are off-topic; say so with low probabilities. Keep each reason short."
    "Ground every probability of 0.5 or more in the paper's own words: copy 5 to 25 "
    "consecutive words from its title or snippet as evidence. Without such words, give at "
    "most 0.3."
)


def batch_view(question: str, subtopics: list[Subtopic], papers: list[Paper]) -> str:
    """The subtopics, then each paper with its id, title, year and snippet."""
    lines = [f"Research question: {question}", "", "Subtopics:"]
    lines += [f"- {s.id}: {s.name}: {s.description}" for s in subtopics]
    lines += ["", "Papers:"]
    for paper in papers:
        lines += [
            f"[{paper.arxiv_id}] {paper.title} ({paper.year or 'unknown'})",
            paper.snippet,
            "",
        ]
    return "\n".join(lines).rstrip()


class PairDecision(BaseModel):
    """The adjudicator's decision on one uncertain (paper, subtopic) pair."""

    paper_id: str
    subtopic_id: str
    include: bool = Field(description="Whether the paper directly supports the subtopic")
    reason: str = Field(description="At most 20 words")
    evidence: str = Field(
        default="",
        description="5 to 25 consecutive words copied exactly from the title or snippet that "
        "show the paper addresses this; empty when it does not",
    )


class BatchAdjudication(BaseModel):
    """What the adjudicator fills for several uncertain pairs at once."""

    decisions: list[PairDecision] = Field(description="One entry per listed pair")


BATCH_ADJUDICATION_INSTRUCTIONS = (
    "A first screen was unsure whether these papers directly support these subtopics of a "
    "literature review. Decide each listed (paper, subtopic) pair: include it or not. Prefer "
    "precision: include only when the evidence directly supports that subtopic."
    "Include only with evidence: 5 to 25 consecutive words copied exactly from the title or "
    "snippet that show the paper addresses the subtopic itself."
)


def adjudication_view(question: str, pairs: list[tuple[Subtopic, Paper]]) -> str:
    """Each uncertain pair: the subtopic, then the paper."""
    lines = [f"Research question: {question}", "", "Pairs to decide:"]
    for subtopic, paper in pairs:
        lines += [
            f"- paper [{paper.arxiv_id}] for subtopic {subtopic.id}: {subtopic.name}: "
            f"{subtopic.description}",
            f"  {paper.title} ({paper.year or 'unknown'}): {paper.snippet}",
        ]
    return "\n".join(lines)
