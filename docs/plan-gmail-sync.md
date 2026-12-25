# PLAN — Gmail OAuth + sync (build order step 2)

- [Objective](#objective)
- [Acceptance criteria](#acceptance-criteria)
- [Boundaries (NOT this step)](#boundaries-not-this-step)
- [Google Cloud prerequisites (user action)](#google-cloud-prerequisites-user-action)
- [Backend design](#backend-design)
- [Frontend changes](#frontend-changes)
- [Testing](#testing)
- [Risks / honest notes](#risks--honest-notes)

## Objective

Ingest Gmail threads relevant to the job search into `threads`/`messages`,
auto-link them to `applications`, and surface them in the existing Inbox view —
with incremental sync so it stays current without re-reading the mailbox.

## Acceptance criteria

- [ ] OAuth flow completes from the UI; connection status visible.
- [ ] Manual "Sync now" ingests matching threads; re-runs dedupe cleanly.
- [ ] Incremental sync via `history.list` resumes from a persisted cursor;
      falls back to bounded thread-query discovery on first run / cursor expiry.
- [ ] Job-mail classification maps known senders to `MailSource`
      (gmail / indeed-alert / linkedin-alert / other); unknown job-ish mail
      lands as `other` or stays unclassified per rules below.
- [ ] Auto-link sets `application_id` only above a confidence threshold;
      everything else stays unlinked (visible via existing `unlinked_only` filter).
- [ ] Manual link/unlink via `PATCH /api/threads/{id}`.
- [ ] Unit tests for rules + linking + sync (HTTP mocked); integration smoke
      against a real mailbox is manual.
- [ ] Recruiter outreach with concrete role logistics and an explicit response
      request is classified as high attention, pinned in the UI, and starred
      in Gmail when the OAuth grant permits `messages.modify`.

## Boundaries (NOT this step)

- No compose/send/reply feature. The OAuth grant now needs `gmail.modify`
  for starring, which is technically capable of compose/send, but the app
  does not call those endpoints.
- No LinkedIn/Indeed scraping; board alert *emails* only.
- No AI features; no scheduler polish beyond a working interval.

## Google Cloud prerequisites (user action)

1. Create/select a Google Cloud project → enable **Gmail API**.
2. OAuth consent screen → External → app name "Job Search Manager".
3. **Publish the app** (leave unverified). Do NOT leave it in "Testing" mode:
   testing-mode refresh tokens expire every 7 days → weekly re-auth. Published
   but unverified shows a one-time "Google hasn't verified this app" warning
   (Advanced → Go to app) and refresh tokens persist. Restricted-scope
   verification is only needed for public multi-user apps — not us.
4. OAuth client: **Web application**; authorized redirect URI
   `http://localhost:3020/api/gmail/callback` (adjust for EXTERNAL deploy host).
5. Add `GMAIL_CLIENT_ID` / `GMAIL_CLIENT_SECRET` to `.env`.

Scopes: the original read-only ingest used **`gmail.readonly`**. Priority
outreach starring later required `users.messages.modify`, whose narrowest
user-OAuth scope for the REST endpoint is **`gmail.modify`**. Add that scope
to the consent screen; existing read-only connections must reconnect once.
The app still does not compose, send, delete, or otherwise mutate mail beyond
adding `STARRED` to high-priority outreach.

## Backend design

New package `backend/app/services/gmail/`:

- `client.py` — thin httpx wrapper over Gmail REST (`users.watch`-free):
  `list_history`, `get_thread`, `get_message`, token refresh. No
  `google-api-python-client` — fewer deps, easy to mock.
- `rules.py` — `classify_thread(thread) -> MailSource` and
  `is_job_related(thread) -> bool`; `assess_outreach_attention` rates
  actionable recruiter leads. Sender-domain/subject heuristics cover known
  board/ATS providers plus subject patterns ("application", "interview",
  "offer", "reject"). Thresholds are named constants. Attention scans bounded
  head+tail windows so long messages retain closing response requests and
  recruiter signatures.
- `linking.py` — `suggest_application(thread, applications)` returns an
  application id or `None`. Normalizes company names (strip Inc/LLC/corp,
  lowercase); matches sender domain + subject tokens; requires a unique
  confident match.
- `sync.py` — orchestrator: load cursor → `history.list` (or bounded
  bootstrap queries) → fetch threads → classify → upsert `Thread`/`Message`
  → link → star fresh high-attention outreach when permitted → save cursor.
  Idempotent via `provider_thread_id` + message `external_id`.
- `tokens.py` — OAuth token lifecycle: build auth URL (with `state`),
  exchange code, refresh access token, persist to `data/gmail_token.json`
  (gitignored `data/` volume). File-based, mode 0600 — simpler than a DB
  table for a single user.

API (`backend/app/api/gmail.py`):

- `GET /api/gmail/auth-url` → returns OAuth URL (UI opens it)
- `GET /api/gmail/callback` → exchanges code, stores token, redirects to `/`
- `GET /api/gmail/status` → `{connected, email, last_sync_at, can_star}`
- `POST /api/gmail/sync` → run sync now, return counts for threads,
  messages, links, and Gmail stars/deferred stars

DB changes (`models.py`):

- `Message.external_id: Optional[str]` — Gmail message id, unique index, for
  dedup. **Schema note:** no production data yet — add the column now and let
  `init_db` recreate dev DBs; introduce Alembic-style migrations before real
  data matters.
- New `SyncState` table: `source` (pk-ish), `cursor`, `updated_at`.
- `Thread`: add `gmail_history_id` not needed — `provider_thread_id` already
  stores the Gmail thread id. Attention metadata (`attention_level`,
  `attention_reasons`, `gmail_starred_at`) is additive and backfilled by
  `recompute_stored_attention` at startup.
- `Message.is_bulk` retains whether the inbound transport looked bulk/automated
  so attention backfill applies the same stricter template rules as ingest
  without storing raw headers. Refetched threads repair this flag on rows
  written before transport persistence.

Scheduler: `backend/app/scheduler.py` — APScheduler interval job (default
15 min, `GMAIL_SYNC_INTERVAL_MINUTES` env) calling `sync.py`; disabled when
`GMAIL_SYNC_ENABLED=false` or not connected. Start in lifespan.

## Frontend changes

- Inbox header: Gmail status pill (connected email / "Connect Gmail" button →
  opens auth URL) + "Sync now" button with pending/success/error states.
- Recruiter lane: high-attention threads sort first and show priority/star
  badges; the lane opens by default when priority outreach is present.
- Dashboard: priority count plus a dedicated priority-outreach section.
- Thread rows: "Link to application" affordance when `application_id` is null
  (dropdown of active applications → `PATCH /api/threads/{id}`).
- Settings and Inbox both show a reconnect prompt when the stored grant is
  read-only and cannot star messages.

## Testing

- `rules.py`: table-driven tests over sender/subject fixtures representing
  pattern *classes* (board ATS domains, recruiter gmail, unrelated mail) —
  not brand-specific strings beyond documented domains.
- `linking.py`: company-name normalization cases ("Acme Inc" vs "acme.io",
  ambiguous two-match → None).
- `sync.py`: mocked httpx responses — bootstrap path, history path, dedup on
  re-run, cursor expiry fallback.
- Manual: real mailbox smoke via UI sync button.

## Risks / honest notes

- **Bootstrap volume:** first sync uses bounded queries only: job-related
  subject/domain clauses plus a separate recent-`recruiter` candidate query
  (role-title-only recruiter mail often lacks subject keywords). Never use
  `messages.list` unfiltered.
- **History cursor expiry** (Gmail returns 404 on stale historyId) → fallback
  to bootstrap query, log it.
- **Auto-link precision over recall:** wrong links are worse than unlinked;
  threshold biased conservative, UI makes linking one click.
- **Attention override boundary:** strong full-body recruiter evidence may
  compensate for a missing subject keyword, but never overrides user blocks,
  known consumer-noise senders, or lifecycle/marketing subjects.
- **Token file** in `data/` is plaintext — acceptable on a self-hosted
  single-user box behind Tailscale; note in README.
