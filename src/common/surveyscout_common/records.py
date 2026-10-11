"""Paper records, citation edges and paper cards: the data every service exchanges."""

import re
from datetime import date

from pydantic import BaseModel, Field, field_validator

_ARXIV_PREFIX = re.compile(r"^(?:arxiv:|https?://arxiv\.org/(?:abs|pdf)/)", re.IGNORECASE)
_VERSION_SUFFIX = re.compile(r"v\d+$")
_WHITESPACE = re.compile(r"\s+")


def normalize_arxiv_id(raw: str) -> str:
    """Strip prefixes, URLs, '.pdf' and the version suffix: 'arXiv:2401.01234v2' -> '2401.01234'."""
    value = _ARXIV_PREFIX.sub("", raw.strip())
    value = value.removesuffix(".pdf")
    return _VERSION_SUFFIX.sub("", value)


def paper_file_name(arxiv_id: str) -> str:
    """Name of a paper's library file. Old-style ids such as 'hep-th/9901001' contain a slash."""
    return normalize_arxiv_id(arxiv_id).replace("/", "_") + ".md"


def clean_text(value: str) -> str:
    """Collapse runs of whitespace and newlines into single spaces, as arXiv titles need."""
    return _WHITESPACE.sub(" ", value).strip()


class PaperRecord(BaseModel):
    """One paper's metadata and abstract, as collected from arXiv."""

    arxiv_id: str = Field(description="arXiv identifier without version, e.g. 2401.01234")
    title: str = Field(description="Title, whitespace collapsed")
    abstract: str = Field(description="Abstract, whitespace collapsed")
    authors: list[str] = Field(default_factory=list, description="Author names in order")
    categories: list[str] = Field(default_factory=list, description="arXiv categories, e.g. cs.CL")
    primary_category: str | None = Field(default=None, description="The first, primary category")
    published: date | None = Field(default=None, description="Date of the first version")
    updated: date | None = Field(default=None, description="Date of the latest version")
    doi: str | None = Field(default=None, description="DOI when the paper has one")
    journal_ref: str | None = Field(default=None, description="Journal reference when published")
    comment: str | None = Field(default=None, description="Author comment, such as page counts")
    source: str = Field(description="Where the record came from: arxiv-api or kaggle-snapshot")

    @field_validator("arxiv_id")
    @classmethod
    def _normalize_id(cls, value: str) -> str:
        """Store every id in one form, so records from two sources join on it."""
        return normalize_arxiv_id(value)

    @field_validator("title", "abstract")
    @classmethod
    def _clean(cls, value: str) -> str:
        """Collapse whitespace in free text."""
        return clean_text(value)

    @property
    def year(self) -> int | None:
        """Year of the first version, used for date filters and time-leakage control."""
        return self.published.year if self.published else None

    def text_for_embedding(self) -> str:
        """The text a chunker splits and an embedding model reads: title, then abstract."""
        return f"{self.title}\n\n{self.abstract}"


class CitationEdge(BaseModel):
    """One reference from a paper in the corpus to another paper, from Semantic Scholar."""

    citing_arxiv_id: str = Field(description="The paper that cites")
    cited_arxiv_id: str | None = Field(default=None, description="arXiv id of the cited paper")
    cited_s2_id: str | None = Field(default=None, description="Semantic Scholar id of the cited")
    cited_title: str | None = Field(default=None, description="Title of the cited paper")

    @field_validator("citing_arxiv_id", "cited_arxiv_id")
    @classmethod
    def _normalize_ids(cls, value: str | None) -> str | None:
        """Use the same id form as PaperRecord."""
        return normalize_arxiv_id(value) if value else value


class PaperCard(BaseModel):
    """A fixed-schema summary of one paper, written once into the library (agent system 1)."""

    arxiv_id: str = Field(description="The paper the card summarizes")
    contribution: str = Field(description="What the paper contributes, one sentence")
    method: str = Field(description="How it does it, one sentence")
    setting: str = Field(description="Data, task or domain it is evaluated on")
    key_result: str = Field(description="The main reported result")
    limitation: str = Field(description="A limitation the abstract states or implies")
    generated_by: str = Field(description="The model or heuristic that wrote the card")
