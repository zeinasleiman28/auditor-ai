# Increment 6 log: a web UI an accountant can use without a terminal

Branch `feat/increment-6-accountant-ui`, from `main` at `73e3d60` (12 Nov 2026). One entry per
step: what changed, why, and the evidence. Synthetic fixtures only; nothing under
`data/private/` is opened, listed or run.

## Baseline

`main` was up to date with `origin/main` and had no tracked change (`git status --short`
listed only the untracked audit files and `Claude outputs/`, which were there before this
run and are never committed). `uv run poe check` on `main`:

```
All checks passed!
156 files already formatted
Success: no issues found in 58 source files
TOTAL                                         4435      0    968      0   100%
Required test coverage of 95.0% reached. Total coverage: 100.00%
==================== 1294 passed, 11 deselected in 58.01s =====================
```

Test count before the increment: 1294 passed, 11 deselected (the browser tests); coverage 100%.

## Step 1: the UI rules are in CLAUDE.md

The section "UI rules: the user is an accountant, not an AI or software person" was inserted
word for word, as a `##` section like every other one. Nothing already in the file was
reworded, moved or removed. It sits after "Zeina's machine" and before "Renaming the project":
that is the end of the block of rule sections (Conventions, Working rules, Git workflow,
Zeina's machine) and directly in front of the next piece of reference material.

Why: every later step changes what an accountant reads on screen, and these rules are the
bar each of those changes is judged against, so they have to be in the file every session
reads first.

Two existing lines sit awkwardly beside the new rules. Both are kept; see QUESTIONS FOR ZEINA.

## QUESTIONS FOR ZEINA

1. **`serve FILE` and UI rule 6.** The Commands section says "`auditor-ai serve FILE ...
   --reviewer NAME` starts the browser review queue", and UI rule 6 says the trial balance is
   "never passed in a terminal". Both lines are kept: the decision for this increment is that
   `serve <file>` keeps working for the demo and the tests, and the firm uses the upload.
   Should the Commands line say so once the upload exists?
2. **Section order in CLAUDE.md.** The file mixes rule sections and reference sections
   (Commands and Layout come before Conventions; "Rules before you write code" comes after
   "Renaming the project"), so no position is after every rule section and before every
   reference section. The new section went at the end of the main rule block. Say if you
   want it elsewhere.
