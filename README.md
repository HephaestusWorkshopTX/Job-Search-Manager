# Job Search Manager

Self-hosted job-search tracker: a web UI for managing applications, a unified
inbox (Gmail + board alerts), career-site job discovery, past application
materials, and LLM-assisted matching — resume-vs-requirements analysis,
tailored resume generation, and role/location filtering of discovered postings.

Rebuilt from scratch — the original Python CLI is preserved under
[`archive/legacy-cli/`](archive/legacy-cli/). See [PLAN.md](PLAN.md) for
architecture and roadmap.

## Stack

- **Backend** — FastAPI + SQLModel + SQLite (`backend/`)
- **Frontend** — React 19 + Vite + Tailwind 4 (`frontend/`), built SPA served by
  the same container as the API
- **Deploy** — single container behind Caddy; `CADDY_STYLE=STANDALONE`
  (bundled Caddy) or `EXTERNAL` (shared reverse proxy on `media-network`)

## Quickstart (local dev)

```bash
cp .env.example .env   # optional — Gmail & LLM providers can also be configured in Settings

# Backend — http://localhost:8000 (API only until frontend is built)
cd backend
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/uvicorn app.main:app --reload

# Frontend — http://localhost:5173 (proxies /api → :8000)
cd frontend
npm install
npm run dev
```

Or build the SPA and let FastAPI serve everything from `:8000`:

```bash
cd frontend && npm run build
cd ../backend && WEB_DIR=../frontend/dist .venv/bin/uvicorn app.main:app
```

Data (SQLite DB, uploaded resumes, Gmail OAuth token/credentials, scheduler
overrides) lives in `./data/` by default — gitignored and created automatically.
Profile, resume, and skills work locally without connecting Gmail.

## Docker deploy

```bash
cp .env.example .env   # set CADDY_STYLE, JOBSEARCH_PORT, etc.
./deploy.sh            # build + up (STANDALONE by default)
./deploy.sh ps         # any docker compose args pass through
```

- **STANDALONE**: bundled Caddy publishes `JOBSEARCH_PORT` (default 3020).
- **EXTERNAL**: set `CADDY_STYLE=EXTERNAL` and route traffic to
  `jobsearch-manager:3020` from your external Caddy proxy on `media-network`.

## Configuration (UI or `.env`)

After startup, you can manage integrations directly from the **Settings** tab
without editing code or restarting the server:

- **Gmail integration**: enter your Google OAuth Client ID and Client Secret in
  **Settings → Gmail** (or set `GMAIL_CLIENT_ID` / `GMAIL_CLIENT_SECRET` in
  `.env`), then click **Connect Gmail**. Add
  `http://localhost:8000/api/gmail/callback` (local dev) or
  `https://<your-host>/api/gmail/callback` (Docker) as an authorized redirect
  URI in Google Cloud Console. Use **Disconnect** in Settings to revoke local
  tokens.
- **Background sync schedule**: enable/disable Gmail sync and career-site
  polling and adjust their intervals live in **Settings → Background sync**.
- **LLM providers**: configure OpenAI-compatible chat/embedding providers,
  rotate API keys, and reorder the failover chain in **Settings → LLM
  providers** (or seed defaults via `LLM_BASE_URL` / `LLM_API_KEY` /
  `LLM_MODEL` / `LLM_EMBED_MODEL` in `.env`).

## Tests & lint

```bash
cd backend && .venv/bin/python -m pytest tests/ -q
cd frontend && npm test
cd frontend && npm run lint
cd frontend && npm run build   # includes tsc typecheck
python3 .githooks/check-pii.py --all
```

Enable the repo pre-commit PII/secrets hook on new clones:

```bash
git config core.hooksPath .githooks
```

## Layout

| Path | Purpose |
| --- | --- |
| `backend/app/` | FastAPI routers, SQLModel domain models, DB, scheduler, Gmail/ATS/AI services |
| `frontend/src/` | React SPA (Dashboard, Tracked, Staffing, Discover, Inbox, Materials, Profile, Settings) |
| `prompts/` | LLM prompt templates loaded by `backend/app/services/ai/` |
| `caddy/` | Bundled-Caddy Caddyfile |
| `archive/legacy-cli/` | Original Python scraper CLI (reference only) |

---

Licensed under the [MIT License](LICENSE). © 2026 Hephaestus Workshop.
