---
description: Mandatory pre-commit audit checklist for code quality, portability, UI configurability, and docs
alwaysApply: true
trigger: always
---

# Pre-commit audit checklist

Before creating any commit or opening a pull request, run this checklist
automatically without waiting to be asked.

## 1. Automated checks (must pass with zero failures/warnings)

- **PII & secrets**: `python3 .githooks/test_repo_security.py --staged`
- **Backend tests** (when `backend/` changes):
  `cd backend && .venv/bin/python -m pytest tests/ -q`
- **Frontend tests, lint & build** (when `frontend/` changes):
  `cd frontend && npm test && npm run lint && npm run build`

Do not weaken tests or silence lint warnings to make checks pass.

## 2. Fresh-machine portability

- Any new environment variable must be documented in `.env.example` and
  forwarded in `docker-compose.yml`.
- Any new runtime data file must live under `DATA_DIR` (gitignored `./data/`),
  auto-create its parent directory (`mkdir(parents=True, exist_ok=True)`), and
  work on a fresh checkout with no pre-existing DB or Gmail connection.
- Keep `.env` loading before any module-level `os.environ` reads.
- Scripts invoking `pytest` must pass a temp `DATA_DIR`/`DATABASE_URL` and
  `GMAIL_TOKEN_FILE=""` (not merely unset them), since `backend/app/main.py`
  runs `load_dotenv()` with `override=False` and would otherwise reload live
  `.env` paths.
- Shell scripts loading `.env` must preserve caller-exported environment
  variables so `.env.example` blanks/defaults never overwrite exported
  credentials, ports, or proxy modes.

## 3. UI-only control after setup

- Any user-facing setting or integration option introduced in the backend must
  be configurable from the UI (typically **Settings** or **Profile**) without
  requiring code edits or container restarts, with pending + settled
  (success/error) feedback.
- Write-only secrets (API keys, OAuth client secrets) must never be returned in
  GET responses, and changing only a secret must still enable the Save button.

## 4. Code standards & documentation

- Keep React components focused (~150–250 lines for reusable components, ~300
  lines for views; split when a file mixes distinct responsibilities); no `any`.
- When adding or renaming routes, services, components, prompt templates, or
  setup steps, update `docs/CODE-MAP.md` and `README.md` (and
  `prompts/README.md` for prompts) in the same commit.
