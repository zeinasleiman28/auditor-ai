"""Evaluation of the mapping agent on the synthetic set (roadmap step 7).

* ``metrics``: accuracy (overall and on rare lines), review rate (and the
  share reviewed for a cause other than first sight), undetected errors,
  calibration per confidence bucket.
* ``clients``: the oracle (ground truth, zero cost), prices per model, a timing
  wrapper, and a one-release alias of the production ``LocalClient``.
* ``runner``: one command, ``auditor-ai-eval``, that runs every fixture and
  writes a JSON report with everything needed to reproduce it.

Like ``auditor_ai.synthetic``, this package is for tests and evaluations only;
production code never imports it.
"""

from auditor_ai.evals.clients import OpenAICompatibleClient, OracleClient, cost_usd
from auditor_ai.evals.metrics import FixtureScore, Totals, rare_lines, score_fixture, totals
from auditor_ai.evals.runner import EvalReport, FixtureRun, run_evals

__all__ = [
    "EvalReport",
    "FixtureRun",
    "FixtureScore",
    "OpenAICompatibleClient",
    "OracleClient",
    "Totals",
    "cost_usd",
    "rare_lines",
    "run_evals",
    "score_fixture",
    "totals",
]
