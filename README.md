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

## Prerequisites

You only need the host runtimes for the mode you choose — all Python and
JavaScript packages install from `backend/requirements.txt` and
`frontend/package.json` (or inside the Docker build):

- **Docker deploy** (recommended for self-hosting): Docker Engine with
  [Docker Compose v2](https://docs.docker.com/compose/) (`docker compose`),
  plus Git.
- **Local development**: Python 3.12+ (with `venv`), Node.js 22+ (with `npm`),
  and Git.
- **Optional external accounts** (configured in the **Settings** UI after
  startup):
  - A Google Cloud project with the Gmail API enabled (only needed for Gmail
    inbox sync — profile, resume, discovery, and pipeline work without it).
  - An OpenAI-compatible LLM API endpoint/key (e.g. OpenAI, Gemini, Ollama,
    OpenRouter) for semantic scoring, match reports, and tailored resumes.

## Quickstart (local dev)

```bash
./deploy.sh --setup    # creates .env + data/, installs backend/.venv, frontend/node_modules, and git hooks

# Backend — http://localhost:8000 (API only until frontend is built)
cd backend && .venv/bin/uvicorn app.main:app --reload

# Frontend — http://localhost:5173 (proxies /api → :8000)
cd frontend && npm run dev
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
./deploy.sh            # creates .env from .env.example if missing, builds, starts, and verifies /api/health
./deploy.sh --test     # syncs local deps + runs pytest/vitest/lint/build before deploying
./deploy.sh ps         # any docker compose args pass through (logs -f, down, etc.)
```

- **STANDALONE** (default): bundled Caddy publishes `JOBSEARCH_PORT` (default 3020).
- **EXTERNAL**: set `CADDY_STYLE=EXTERNAL` in `.env` and route traffic to
  `jobsearch-manager:3020` from your external Caddy proxy on `media-network`.

## Configuration (UI or `.env`)

After startup, you can manage integrations directly from the **Settings** tab
without editing code or restarting the server:

- **Gmail integration**: enter your Google OAuth Client ID and Client Secret in
  **Settings → Gmail** (or set `GMAIL_CLIENT_ID` / `GMAIL_CLIENT_SECRET` in
  `.env`), then click **Connect Gmail**. Use **Disconnect** in Settings to
  revoke local tokens.
- **Background sync schedule**: enable/disable Gmail sync and career-site
  polling and adjust their intervals live in **Settings → Background sync**.
- **LLM providers**: configure OpenAI-compatible chat/embedding providers,
  rotate API keys, and reorder the failover chain in **Settings → LLM
  providers** (or seed defaults via `LLM_BASE_URL` / `LLM_API_KEY` /
  `LLM_MODEL` / `LLM_EMBED_MODEL` in `.env`).

### Google Cloud OAuth setup (for Gmail)

1. Open [Google Cloud Console](https://console.cloud.google.com/) and create
   (or select) a project.
2. Go to **APIs & Services → Library**, search for **Gmail API**, and click
   **Enable**.
3. Go to **Google Auth Platform → Audience** (or **APIs & Services → OAuth
   consent screen**):
   - Choose **External**, fill in an app name and support email, and save.
   - Under **Test users**, add the Gmail address you plan to connect (required
     while the app is in Testing mode).
4. Go to **Clients → Create Client** (or **Credentials → Create Credentials →
   OAuth client ID**):
   - Application type: **Web application**.
   - Under **Authorized redirect URIs**, add the callback URL for your setup:
     - Local dev: `http://localhost:8000/api/gmail/callback`
     - Docker standalone (local): `http://localhost:3020/api/gmail/callback`
     - Behind a reverse proxy: `https://<your-domain>/api/gmail/callback` (and
       set `PUBLIC_URL=https://<your-domain>` in `.env` or set the redirect URI
       override in **Settings → Gmail**).
5. Copy the **Client ID** and **Client Secret** into **Settings → Gmail** in
   Job Search Manager, save, and click **Connect Gmail**.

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
