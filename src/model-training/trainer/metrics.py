"""How good is a card? Five measures, computed per paper and averaged over the test split.

    valid        the answer parsed as a card with the five fields
    rouge_l      word overlap with the teacher's card (ROUGE-L F1, mean over the five fields)
    abstain      agreement with the teacher on which fields the abstract does not support
    support      share of the card's words that occur in the title or abstract
    invented     numbers in the card that do not occur in the title or abstract (lower is better)

words, the card's length, is reported next to them to read the others by.

rouge_l and abstain measure how well the student imitates the teacher. support and invented do
not use the teacher at all: they check the card against the paper, so they also catch a student
that copies a teacher's mistake or makes one of its own.
"""

import re
from statistics import fmean

from surveyscout_common.cards import CARD_FIELDS, NOT_STATED, CardDraft
from surveyscout_common.records import PaperRecord

_WORD = re.compile(r"[a-z0-9]+(?:\.[0-9]+)?")
METRICS = ("valid", "rouge_l", "abstain", "support", "invented", "words")


def words(text: str) -> list[str]:
    """Lowercase words and numbers; '93.5%' becomes '93.5'."""
    return _WORD.findall(text.lower())


def rouge_l(candidate: str, reference: str) -> float:
    """ROUGE-L F1: the longest common subsequence of words, as precision and recall."""
    a, b = words(candidate), words(reference)
    if not a or not b:
        return 0.0
    row = [0] * (len(b) + 1)
    for word in a:
        previous = 0
        for j, other in enumerate(b, start=1):
            current = row[j]
            row[j] = previous + 1 if word == other else max(row[j], row[j - 1])
            previous = current
    lcs = row[-1]
    if lcs == 0:
        return 0.0
    precision, recall = lcs / len(a), lcs / len(b)
    return 2 * precision * recall / (precision + recall)


def _stated(card: CardDraft) -> str:
    """The card's text without the fields that only say the abstract is silent."""
    values = (getattr(card, field) for field in CARD_FIELDS)
    return " ".join(value for value in values if value.strip() != NOT_STATED)


def score_card(card: CardDraft | None, teacher: CardDraft, record: PaperRecord) -> dict[str, float]:
    """Score one card against the teacher's card and the paper; an invalid card scores zero."""
    if card is None:
        return {"valid": 0.0, "rouge_l": 0.0, "abstain": 0.0, "support": 0.0, "invented": 0.0,
                "words": 0.0}  # fmt: skip
    pairs = [(getattr(card, field), getattr(teacher, field)) for field in CARD_FIELDS]
    source = set(words(f"{record.title} {record.abstract}"))
    stated = words(_stated(card))
    numbers = {word for word in stated if word[0].isdigit()}
    return {
        "valid": 1.0,
        "rouge_l": fmean(rouge_l(mine, theirs) for mine, theirs in pairs),
        "abstain": fmean(
            float((mine.strip() == NOT_STATED) == (theirs.strip() == NOT_STATED))
            for mine, theirs in pairs
        ),
        "support": sum(word in source for word in stated) / len(stated) if stated else 1.0,
        "invented": float(len(numbers - source)),
        "words": float(len(stated)),
    }


def average(scores: list[dict[str, float]]) -> dict[str, float]:
    """The mean of every measure over the scored papers."""
    return {name: fmean(score[name] for score in scores) for name in METRICS} if scores else {}
