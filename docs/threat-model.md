# Threat model

Status: **stub.** To be completed before the first real client TB is processed.

## Assets

- Client trial balances and derived statements (confidential financial data).
- Approved per-client mappings.
- API keys and other secrets.

## Trust boundaries (initial list)

- TB files → ingest (untrusted content).
- Application → LLM provider (data leaves the machine).
- Reviewer → mapping store (who may approve).

## Threats to analyse

- Prompt injection via account names or other cell content.
- Leakage of client data via logs, exceptions, eval artifacts, commits or the LLM provider.
- Secret leakage (committed `.env`, logged keys).
- Tampering with approved mappings or taxonomy files.
- Supply-chain risk in dependencies and CI actions.

## Existing controls

- Pydantic validation at boundaries; immutable models; unknown fields rejected.
- `.env` and `data/private/` gitignored; spreadsheet/CSV files ignored outside `data/synthetic/`.
- gitleaks in pre-commit and CI (full history).
- Semgrep SAST in CI (`p/python`, `p/security-audit`, `p/github-actions`), failing on any finding.
- CI actions pinned by commit SHA; Dependabot for actions and dependencies;
  CodeQL (runs once the repo is public or Code Security is enabled).
