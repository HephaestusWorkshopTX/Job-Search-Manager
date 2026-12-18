# Job Search Manager

Self-hosted job-search workspace combining an application tracker, career-site
job discovery, a unified Gmail inbox, past application materials, and
LLM-assisted analysis — skill match reports, tailored resumes with branded
`.docx`/`.pdf` exports, and voice-matched cover letters.

Rebuilt from scratch — the original Python CLI is preserved under
[`archive/legacy-cli/`](archive/legacy-cli/). See [PLAN.md](PLAN.md) for
architecture and roadmap.

- [Features](#features)
  - [Dashboard and Tracked Pipeline](#dashboard-and-tracked-pipeline)
  - [Job Discovery and Preliminary Scoring](#job-discovery-and-preliminary-scoring)
  - [Job Overview and Skill Match Reports](#job-overview-and-skill-match-reports)
  - [Tailored Resumes and Branded Exports](#tailored-resumes-and-branded-exports)
  - [Voice-Matched Cover Letters](#voice-matched-cover-letters)
  - [Unified Gmail Inbox and Auto-Linking](#unified-gmail-inbox-and-auto-linking)
  - [Profile, Master Resume, and Materials](#profile-master-resume-and-materials)
- [Stack](#stack)
- [Quickstart (Local Dev)](#quickstart-local-dev)
- [Docker Deploy](#docker-deploy)
- [Configuration (UI or `.env`)](#configuration-ui-or-env)
- [Tests and Lint](#tests-and-lint)
- [Layout](#layout)

## Features

### Dashboard and Tracked Pipeline

Start from a single **Dashboard** showing active pipeline counts, upcoming
interviews, recent inbound job emails, and one-click links into every stage.

![Dashboard view](docs/screenshots/01-dashboard.png)

Manage every opportunity on the **Tracked** board across `Saved`, `Applied`,
`Screen`, `Interview`, `Offer`, `Rejected`, and `Withdrawn` stages, with a
dedicated **Staffing** pipeline for third-party recruiting agencies and
automatic duplicate-application protection.

![Tracked pipeline view](docs/screenshots/02-pipeline.png)

### Job Discovery and Preliminary Scoring

Poll tracked employers automatically across Greenhouse, Lever, Workday, Ashby,
SmartRecruiters, ADP, Rippling, ClinchTalent, and UltiPro/UKG, or import
listings from Gmail job alerts and pasted URLs.

- **Blended preliminary match**: ranks new postings using role-domain fit,
  semantic resume embeddings, keyword coverage, seniority, salary extraction,
  and preference fit flags.
- **Automatic description cleaning**: strips scraped navigation bars, sign-in
  prompts, raw HTML tags, trailing social widgets, and EEO boilerplate so
  every listing reads cleanly across the UI and LLM prompts.

![Discover feed view](docs/screenshots/03-discover.png)

### Job Overview and Skill Match Reports

Opening any listing launches the unified detail modal starting on **Job
overview**, where completed workflow tabs turn green with a check mark and the
cleaned job description expands inline on demand.

![Job overview modal](docs/screenshots/04-job-overview.png)

Run an LLM-powered **Skill match report** to compare job requirements (`must
have` and `preferred`) against exact evidence from your resume, grouped into
`matched`, `partial`, and `missing` items. Flag any inaccurate match or
unclaimed requirement with one-click **`I have this`** / **`I don't have
this`** overrides that save directly to your Profile.

![Skill match report view](docs/screenshots/05-match-report.png)

### Tailored Resumes and Branded Exports

Generate role-specific resumes without losing formatting or inventing
experience:

- **Two-phase surgical planning**: review proposed bullet and summary changes
  before generating, edit notes per item, or mark overstated items with
  **`I didn't do this`** (synced to your Profile missing-skills list so future
  resumes and cover letters never repeat the claim).
- **Structural integrity checks**: deterministic validation verifies that your
  header contact details, employers, titles, dates, and locations stay intact
  and fit cleanly within your target page budget.
- **Show changes diff & inline editing**: toggle **Show changes** right on the
  Preview to inspect a word-level Full diff (or Changes only), switch to inline
  **Edit** mode, or inspect and copy from **Raw .md**.
- **Styled `.docx` & `.pdf` export**: inherits typography, accent colors,
  dividers, margins, and multi-column layout directly from your uploaded master
  `.docx` resume, then renders a matching PDF via LibreOffice.

![Tailored resume Show changes view](docs/screenshots/06-tailor-resume-diff.png)

### Voice-Matched Cover Letters

Draft authentic, one-page cover letters grounded in your actual background:

- **Writing-voice study**: analyzes your uploaded past cover letters in
  **Materials** to produce a reusable Voice Brief (tone, cadence, sentence
  length, opening style, and phrasing habits).
- **Full context grounding**: pulls from your tailored resume, preliminary
  match, Skill Match Report, Profile missing skills (**`I didn't do this`**),
  and **Standing style rules** (editable right next to the generation toolbar).
- **Non-destructive analysis & revision**: run **Analyze draft** for a
  100-point scorecard covering voice match, length/pacing, working points, and
  phrasing flags; click **Revise with AI** to apply targeted edits, review with
  **Show changes**, or revert across the last 3 saved drafts.
- **Matching letterhead export**: downloads `.docx` and `.pdf` cover letters
  styled to pair 1:1 with your master resume header and typography.

![Cover letter analysis view](docs/screenshots/07-cover-letter.png)

### Unified Gmail Inbox and Auto-Linking

Connect Gmail to keep application correspondence synchronized with your board:

- **Automated classification**: categorizes incoming messages into `outreach`,
  `update`, `research`, and review queues, with scam-risk scoring for
  suspicious recruiter outreach.
- **Smart thread linking & status progression**: matches threads to tracked
  applications by employer domain and role title (disambiguating multiple
  applications at the same organization), and automatically advances or marks
  applications as `Applied`, `Interview`, or `Rejected` when confirmation,
  scheduling, or polite/ATS rejection emails arrive.

### Profile, Master Resume, and Materials

Manage your search foundation from **Profile** and **Materials**:

- **Master resume editor & live previews**: upload a `.docx` master resume and
  switch between **Resume preview**, **Letter preview** (showing live
  letterhead pairing), and **Edit content**, with built-in formatting
  normalization and one-click backup/restore.
- **Persistent preferences**: store confirmed skills, missing skills
  (`I didn't do this`), standing cover-letter style rules, role/location
  preferences, and tracked company career pages.
- **Materials library**: upload and tag past resumes and cover letters
  (`Auto-detect`, `Resumes`, `Cover letters`) for voice study, historical
  reference matching, and saved tailored exports.

![Profile Letter preview view](docs/screenshots/08-profile-letter-preview.png)

## Stack

- **Backend** — FastAPI + SQLModel + SQLite (`backend/`), LibreOffice +
  `python-docx` for `.docx`/`.pdf` document generation
- **Frontend** — React 19 + Vite + Tailwind 4 (`frontend/`), built SPA served
  by the same container as the API
- **Deploy** — single container behind Caddy; `CADDY_STYLE=STANDALONE`
  (bundled Caddy) or `EXTERNAL` (shared reverse proxy on `media-network`)

## Quickstart (Local Dev)

```bash
# Optional — Gmail & LLM providers can also be configured in Settings
cp .env.example .env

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
overrides) lives in `./data/` by default — gitignored and created
automatically. Profile, resume, and skills work locally without connecting
Gmail.

## Docker Deploy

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

## Tests and Lint

```bash
cd backend && .venv/bin/python -m pytest tests/ -q
cd frontend && npm test
cd frontend && npm run lint
cd frontend && npm run build   # includes tsc typecheck
python3 .githooks/test_repo_security.py --scan-all
```

Enable the repo pre-commit PII/secrets hook on new clones:

```bash
git config core.hooksPath .githooks
```

## Layout

| Path | Purpose |
| --- | --- |
| `backend/app/` | FastAPI API, SQLModel models, scheduler, Gmail/ATS/AI/DOCX |
| `frontend/src/` | React SPA (Dashboard, Pipeline, Discover, Inbox, Profile) |
| `prompts/` | LLM prompt templates loaded by `backend/app/services/ai/` |
| `docs/screenshots/` | Synthetic demo screenshots embedded in this README |
| `caddy/` | Bundled-Caddy Caddyfile |
| `archive/legacy-cli/` | Original Python scraper CLI (reference only) |

---

Licensed under the [MIT License](LICENSE). © 2026 Hephaestus Workshop.
