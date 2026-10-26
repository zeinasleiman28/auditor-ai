# Threat model

Status: **stub.** To be completed before the first real client TB is processed.

## Assets

- Client trial balances and derived statements (confidential financial data).
- Approved per-client mappings.
- API keys and other secrets.

## Trust boundaries (initial list)

- TB files → ingest (untrusted content).
- Application → LLM provider (data leaves the machine).
- Reviewer → mapping store and release store (who may approve and sign). Today
  the reviewer is a name typed on the command line; every decision and the
  sign-off carry it, but nothing authenticates it. Authentication is open.

## Threats to analyse

- Prompt injection via account names or other cell content.
- Leakage of client data via logs, exceptions, eval artifacts, commits or the LLM provider.
- Secret leakage (committed `.env`, logged keys).
- Tampering with approved mappings or taxonomy files.
- Supply-chain risk in dependencies and CI actions.

## The LLM boundary (roadmap step 6)

- **What leaves the machine:** per account, the code, the name, the side of
  the net balance and the currency; never amounts, never the entity name, and
  nothing at all while `AUDITOR_AI_CLOUD_LLM_ENABLED` is false (the default).
- **Prompt injection:** names travel inside a JSON payload in the user
  message; the system prompt is frozen and says names are data. The answer is
  constrained by a JSON schema of taxonomy leaf ids and re-checked. The model
  has no tools and no way to approve: every proposal is `PROPOSED` with a
  first-sight flag, and a human decides.
- **Leakage through errors and logs:** `LLMError` carries a kind, a count and
  a detail that names fields and error kinds in our own wording, never the
  request, the response, or a key the model wrote; a refusal category is
  passed on only when it is a plain identifier; the API key is a `SecretStr`;
  the adapter and the agent log nothing. Everything the model writes that a
  human will read (a rationale, an abstention reason) is a `Rationale`,
  which rejects control characters and bidirectional overrides.
- **Open:** whether the firm accepts any cloud model for client data, or only
  a local one (step 7 measures both); provider data retention; the heuristic
  flag for instruction-like names (failure matrix row 4).

## Existing controls

- Pydantic validation at boundaries; immutable models; unknown fields rejected.
- `.env` and `data/private/` gitignored; spreadsheet/CSV files ignored outside `data/synthetic/`.
- gitleaks in pre-commit and CI (full history).
- Semgrep SAST in CI (`p/python`, `p/security-audit`, `p/github-actions`), failing on any finding.
- CI actions pinned by commit SHA; Dependabot for actions and dependencies;
  CodeQL (runs once the repo is public or Code Security is enabled).
