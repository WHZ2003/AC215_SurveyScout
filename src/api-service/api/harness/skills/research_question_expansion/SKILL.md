# research_question_expansion — 1.0.0

Produce question interpretation, retrieval expressions and a linked search plan in this
single planner response. Do not select skills or request a separate expansion call.

Use only the original question and frozen explicit user constraints to explain intent.
Keep the research object, task, comparison sides and relationships intact. Explain what
the answer should contain in a short question_brief (roughly 300 tokens or fewer).
Record research_object, tasks, comparison_axes and expected_answer. Distinguish explicit
constraints (exact user-text quotes), interpretations and ambiguities. Unspecified years,
languages, model families and domains are not restrictions. A suggested interpretation,
including a text-only reading, must remain corrigible, never a new binding requirement.

Generate a few short English query_variants and synonyms preserving those relationships.
Candidate benchmark or method names are search leads, not verified publications or findings.
Do not invent citations, scientific conclusions or benchmarks. Avoid broadening a narrow
question into a general review. For comparisons preserve both sides, cost and effectiveness.

Produce 1-6 topics according to complexity, with 1-3 short queries each. Link each to one
original-question aspect and explain what it answers. Mark core or supporting importance.
Do not manufacture extra domains to fill topic counts. Optional unrelated extensions do not
enter the plan. A paper may later support only one necessary aspect of the original question.

Historical papers, if present elsewhere, are only candidate clues and vocabulary. They do
not justify changing the research object. Initial intent interpretation uses user input alone.
Question interpretation and query variants are advisory planning artifacts, not facts or
user-constraint memories. Preserve ambiguities rather than silently narrowing the question.
