# ADR 0011: Questions about the figures are answered from deterministic lookups

**Status:** Accepted (22 Nov 2026)

## Context

Until now the only agent was the mapping agent: it proposes a statement line per account and
never sees an amount (ADR 0001). The accountant's next questions are about the figures
themselves: what moved since the last signed period, which balances deserve a look, which
check is still open. Answering them needs amounts, and a language model that is handed amounts
can restate them wrongly, invent one, or be steered by text inside an account name.

The course also asks for more than one agent: specialised roles, tool use, routing or
handoffs, bounded memory, approval boundaries, an action log and reproducible evaluation.

## Decision

1. **Lookups compute, the model words.** `src/auditor_ai/assistant/tools.py` holds five
   read-only lookups (`compare_periods`, `line_accounts`, `checks`, `unusual_balances`,
   `account_mapping`). Each returns `Decimal` figures as text, computed by the same code that
   builds the statements. The model chooses a lookup and writes sentences about the result.
2. **Every figure in an answer is checked** (`assistant/grounding.py`). A number with three or
   more digits, a decimal point or a percent sign must equal a value a lookup of the same
   question returned, as written or rounded the way the sentence rounds it. Otherwise the
   wording is withheld and the figures are shown alone. The words "fraud", "audit opinion" and
   "true and fair" withhold it too. This keeps ADR 0001 true: the model still produces no
   number that reaches the page.
3. **Three specialists, least privilege.** Trial balance, audit analysis and financial
   analysis each have their own instructions and their own list of lookups
   (`assistant/coordinator.py`). A lookup outside the list is refused and logged.
4. **Deterministic routing first, the model second.** When the words of the question point
   to exactly one specialist no model request is made; otherwise the model chooses. A
   specialist may hand the question over once.
5. **Nothing writes.** There is no lookup that changes, approves, acknowledges or signs.
   Those names are listed (`ACCOUNTANT_ONLY`) so a request for one is recorded as blocked.
6. **Without the model the figures still arrive.** Backend `none`, a timeout, a refused
   connection or an unusable reply end in the specialist's own lookup and a sentence saying
   the AI did not answer. Accounting work never waits on a model.
7. **Amounts go to a cloud model only on a second switch.** The assistant uses the local
   backend. The cloud adapter also needs `AUDITOR_AI_ASSISTANT_CLOUD_ALLOWED=true`, for
   synthetic data only. There is no fall back from local to cloud.
8. **Bounded memory.** The coordinator keeps the last three answered questions of the open
   review. Figures in a remembered answer are not accepted for a new question: they must be
   looked up again.
9. **An action log per review.** Every model request, lookup and handoff is recorded with
   the specialist, the input, the result, the status, the time and the error. It holds
   account data, so it stays with the open review and is never written to the JSON log
   (ADR 0008).

## Consequences

- The model now sees amounts of the open engagement. That is why point 7 exists.
- Claims made in words ("doubled", "fell sharply") are not checked. The page labels every
  answer as a suggestion to check against the figures shown with it.
- Only trial balance level tests exist. The lookups say so in their result, and the
  instructions forbid claiming that a journal entry was tested.
- `poe eval-assistant` runs ten scenarios on written-out model replies. That proves the guard
  rails; it measures no real model. `--live` runs the same checks against the configured one.
- No live run has been recorded yet (22 Nov 2026): the figures in `docs/eval-results.md` are
  still those of the mapping agent only.
