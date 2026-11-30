## Engineering playbook (read first, since 30 Nov 2026)

Auditor AI is Zeina's startup, not only a course project. Security, privacy, reliability,
financial accuracy and usability are non-negotiable.

- Before any coding work, read `ENGINEERING_PLAYBOOK.md` at the repository root, in full,
  then `CLAUDE.md` (the project's rules, which apply to every agent, not only Claude).
- Work only on the first stage of the playbook's ledger (section 3) that has no accepted
  PASS. Never skip a gate, and never mark a stage PASS yourself: a separate reviewer
  verifies it and Zeina accepts it.
- Follow its security rules (section 2), its budget and API policy, and each stage's
  acceptance criteria. Evidence goes in `docs/engineering/evidence/`, sanitized.
- Where `CLAUDE.md` or `docs/plan.md` disagrees with the playbook, follow the stricter rule
  and tell Zeina; do not settle the conflict yourself.
- Only Zeina changes the playbook's gates or its ledger.

## graphify

This project has a knowledge graph at graphify-out/ with god nodes, community structure, and cross-file relationships.

When the user types `/graphify`, use the installed graphify skill or instructions before doing anything else.

Rules:
- When graphify-out/graph.json exists, run `graphify query "<question>"` before your first grep, search or source-file read for a codebase question, and put this rule in every subagent prompt that explores code. Read raw files only for lines the graph or an earlier read already located. Use `graphify path "<A>" "<B>"` for relationships and `graphify explain "<concept>"` for focused concepts. When the answer is under a Markdown heading, `graphify section "<heading>"` prints that section's text, so the .md need not be opened. These return a scoped subgraph, usually much smaller than GRAPH_REPORT.md or raw grep output.
- Dirty graphify-out/ files are expected after hooks or incremental updates; dirty graph files are not a reason to skip graphify. Only skip graphify if the task is about stale or incorrect graph output, or the user explicitly says not to use it.
- If graphify-out/wiki/index.md exists, use it for broad navigation instead of raw source browsing.
- Read graphify-out/GRAPH_REPORT.md only for broad architecture review or when query/path/explain do not surface enough context.
- After modifying code, run `graphify update .` to keep the graph current (AST-only, no API cost).
- A committed graphify-out/graph.json is rewritten whole on every build, so a large diff to it in a pull request is expected. Do not flag it as churn or suggest skipping the graph rebuild or its hooks.
