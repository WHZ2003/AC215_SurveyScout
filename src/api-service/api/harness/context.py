"""Context engineering (L07): what each step is allowed to see, written down as functions.

    planner, re-planner   the question and the coverage table; never a paper's text
    relevance (Jev, LLM)  the question and one paper's title and snippet
    carder                the question, one subtopic, one paper's library entry
    synthesizer           the question and the cards, grouped by subtopic; never an abstract

Keeping each view small keeps calls cheap and stops one paper's text from steering another
step. Tests check, for example, that the planner's view contains no abstract.
"""

from api.harness.contracts import Card, Paper, RunState, Subtopic


def planner_view(state: RunState) -> str:
    """The question and a table of how each subtopic is covered."""
    rows = ["id | subtopic | queries tried | new papers | accepted | novelty last round | sparse"]
    for s in state.subtopics:
        novelty = f"{s.novelty[-1]:.2f}" if s.novelty else "-"
        tried = "; ".join(s.tried) or "-"
        rows.append(
            f"{s.id} | {s.name} | {tried} | {s.retrieved} | {s.accepted} | {novelty} | {s.sparse}"
        )
    return f"Research question: {state.config.question}\n\nCoverage table:\n" + "\n".join(rows)


def relevance_view(question: str, paper: Paper) -> str:
    """One paper, as the relevance decider sees it."""
    year = paper.year or "unknown"
    return f"Research question: {question}\n\nPaper ({year}): {paper.title}\n\n{paper.snippet}"


def carder_view(question: str, subtopic: Subtopic, entry: str) -> str:
    """One paper's library entry, with the subtopic it was found for."""
    return f"Research question: {question}\nSubtopic: {subtopic.name}\n\nLibrary entry:\n{entry}"


def synthesizer_view(question: str, subtopic: Subtopic, cards: list[Card]) -> str:
    """The cards of one subtopic: the only material the report may cite."""
    lines = [f"Research question: {question}", f"Subtopic: {subtopic.name}", "", "Cards:"]
    for card in cards:
        lines.append(
            f"[{card.arxiv_id}] {card.title} ({card.year or 'n.d.'}). "
            f"Contribution: {card.contribution} Method: {card.method} "
            f"Result: {card.key_result} Limitation: {card.limitation}"
        )
    return "\n".join(lines)
