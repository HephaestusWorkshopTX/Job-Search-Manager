# PAUL UNIFY Scorecard — scaffold rebuild (2026-12-10)

- [Scaffold rebuild](#paul-unify-scorecard--scaffold-rebuild-2026-12-10)
- [Gmail OAuth + sync](#scorecard--gmail-oauth--sync-2026-12-10)
- [Priority recruiter outreach](#scorecard--priority-recruiter-outreach-surfacing-2026-12-23)

## 1. Code Modularity & Health

- Cyclomatic complexity ≤10 — **Pass**: routers are thin CRUD; views are
  presentational.
- Component coupling — **Pass**: `api.ts`/`hooks/` boundary; views receive
  props only.
- File/function size — **Ask**: `PipelineView.tsx` is ~142 lines, over the
  100-line soft cap. This is acceptable for the scaffold; split stage columns
  and cards into components when it grows.
- Duplication — **Pass**: shared badges, single fetch wrapper, single data
  hook.

## 2. UI Simplicity & Cohesiveness

- Action path depth — **Pass**: track application in one click plus form;
  change stage in one select.
- Element density — **Pass**: functional-only scaffold views.
- UI consistency — **Pass**: loading, error, and pending states on async
  controls; hover, focus, and disabled styles present.
- Streamlined UX — **Pass**: tab navigation with no duplicated information.

## 3. Technical Validation

- [x] **Tests:** `pytest tests/ -q` → 4 passed; `npm run build` (tsc + vite)
  clean; smoke test confirmed SPA + `/api` served from one origin.
- [x] **Documentation:** README, AGENTS.md, CODE-MAP.md, PLAN.md written;
  prompts/ indexed.
- [x] **Diagnostics:** API returns FastAPI default errors; tests assert status
  codes; stage filter covered.

**Final Recommendation:** Proceed — scaffold verified; next PLAN is Gmail
OAuth sync (PLAN.md build order step 2).

---

## Scorecard — Gmail OAuth + sync (2026-12-10)

## 1. Code Modularity & Health — Gmail sync

- Cyclomatic complexity ≤10 — **Pass**: `sync.py` is split into collection,
  thread upsert, and message upsert helpers; rules/linking are pure functions.
- Component coupling — **Pass**: `services/gmail/` modules depend inward only;
  `run_sync` accepts an injected client for tests.
- File/function size — **Pass**: InboxView split into `GmailBar` and
  `ThreadRow`; all files were under ~200 lines at the time.
- Duplication — **Pass**: message parsing is shared via `parse_message`; no
  copy-paste heuristics.

## 2. UI Simplicity & Cohesiveness — Gmail sync

- Action path depth — **Pass**: connect in one click through Google; sync in
  one click.
- Element density — **Pass**: status pill and sync button inline in the Inbox
  header.
- UI consistency — **Pass**: pending, success, and error states cover async
  paths.
- Streamlined UX — **Pass**: link dropdown replaces manual ID entry.

## 3. Technical Validation — Gmail sync

- [x] **Tests:** 17 passed — rules table cases, linking ambiguity, sync
  bootstrap/dedup/link with fake client; `npm run build` clean.
- [x] **Documentation:** CODE-MAP, README (Gmail section), .env.example
  updated; plan-gmail-sync.md linked.
- [x] **Diagnostics:** sync returns per-stage stats + error list;
  HistoryExpired falls back to bootstrap with warning log; OAuth state is
  single-use.

**Final Recommendation:** Proceed — pending live verification: real OAuth
consent + first mailbox sync (requires user action in browser).

---

## Scorecard — priority recruiter outreach surfacing (2026-12-23)

### Modularity and health

- Coupling — **Pass**: attention scoring stays in pure Gmail rules; sync owns
  persistence and starring.
- UI integration — **Pass**: shared `GmailStatus` and `AttentionBadges`
  types/components are used by Inbox, Dashboard, and Settings.
- File size — **Ask**: `InboxView.tsx` remains a large pre-existing view. New
  sorting/badging logic is isolated, but a future view split is warranted.
- Duplication — **Pass**: head/tail attention scanning, hard-filter checks,
  and badge rendering are shared rather than copied.

### UX and integration

- Action path depth — **Pass**: priority mail is visible on Dashboard and
  opens the recruiter lane without extra filtering.
- Async feedback — **Pass**: reconnect and sync controls expose settled states;
  sync notices report starred/deferred counts.
- Ground-truth check — **Pass**: seeded local SPA showed the Dashboard
  priority section, outreach-first lane, priority/star badges, and reconnect
  prompt.
- User-control boundary — **Pass**: high-attention evidence cannot promote
  user-blocked senders out of review.

### Validation results

- [x] Backend: `pytest tests/ -q` → **560 passed**, exit 0; stderr contained
  only the existing Starlette/TestClient deprecation warning.
- [x] Frontend: `vitest` → **60 passed**, `oxlint` → zero warnings,
  `npm run build` → exit 0 with empty stderr.
- [x] Security/PII scan of all 32 changed/untracked files → zero findings;
  full tracked-file scan also exit 0.
- [x] Markdown: `README.md` and `docs/plan-gmail-sync.md` lint clean.
  `docs/CODE-MAP.md` retains its pre-existing wide-table MD013 style.
- [x] Regression coverage added for long-message closing calls-to-action,
  transport-context repair, user-blocked backfill, Gmail star defer/failure,
  priority ordering, Dashboard surfacing, and reconnect prompts.

**Final Recommendation:** Proceed — the user explicitly approved commit. Live
Gmail starring still requires one user action: reconnect Gmail after
`gmail.modify` is present on the Google OAuth consent screen; old read-only
grants intentionally defer stars instead of failing sync.
