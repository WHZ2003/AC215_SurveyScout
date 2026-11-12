# research_question_expansion 2.0.0

In the existing planner response, add a short advisory question_brief preserving the
original object, task and requested relationship. Use at most two short interpretations
and two material ambiguities; empty lists are appropriate when intent is clear.
Do not repeat the aspect list, explicit filters or per-topic queries in expansion fields.
Put useful synonyms and method names directly in topic queries. Expansion is a search aid,
not evidence, a new research object, or a source of binding user constraints.
Use the smallest sufficient topic set. Do not add a separate expansion or skill-selection call.
