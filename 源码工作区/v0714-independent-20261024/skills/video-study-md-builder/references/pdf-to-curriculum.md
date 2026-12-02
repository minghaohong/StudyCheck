# PDF to curriculum extraction

Before generating MD, turn the guide into a reviewed curriculum decision record:

1. Required outcome and direction.
2. Required courses in exact order.
3. Episode ranges and exclusions.
4. Alternative tracks such as “choose one of three”.
5. Optional/reference-only links.
6. Prerequisites and progress-recognition rule.
7. Homework, defense, timing, and submission constraints.
8. Ambiguities requiring a human choice.

Extract text first, then render and inspect pages containing tables, track diagrams, footnotes, or selections. Text extraction can scramble columns and make optional courses appear mandatory. Produce a reviewed `curriculum.json`, not an unfiltered URL dump.
