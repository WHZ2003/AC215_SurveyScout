"""The review harness: the loop, state, limits and checks around the model calls (L07).

Who decides what (the action boundary of L07, slide 22):

    LLM      which subtopics, which queries, what a card says, how the report reads
    Jev      whether a paper is relevant: a calibrated probability, no text generated
    harness  the loop, the budget, when to stop, what each call sees, which citations survive

The model proposes; this code executes tool calls, keeps the ledger and enforces the limits.
"""
