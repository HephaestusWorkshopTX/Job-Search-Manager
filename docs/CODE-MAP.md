# Code map — feature → files

## Backend (`backend/app/`)

| Concern | Path | Symbols |
| --- | --- | --- |
| App entry / SPA mount | `main.py` | `.env` loader, `app`, `lifespan`, `health`, `WEB_DIR` |
| DB engine/session | `db.py` | `DATA_DIR`, `engine`, `init_db`, `get_session`, `DATABASE_URL` |
| Domain models | `models.py` | `Application`, `JobListing`, `Thread`, `Message`, `SyncState`, `TrackedOrg`, `BlockedSender`, `UserProfile`, `ApplicationMaterial`, enums, schemas |
| Applications API | `api/applications.py` | `list_applications`, `create_application`, `get_application`, `update_application`, `delete_application` |
| Blocked senders API | `api/blocked.py` | `list_blocked_senders`, `create_blocked_sender`, `delete_blocked_sender` |
| Threads API | `api/threads.py` | `list_threads`, `get_thread`, `update_thread` (link/unlink/review), `list_messages` |
| Gmail API | `api/gmail.py` | `gmail_auth_url`, `gmail_callback`, `gmail_status`, `gmail_disconnect`, `get/update_gmail_credentials`, `gmail_sync_now` |
| Settings API | `api/settings.py` | `read_scheduler_settings`, `update_scheduler_settings`, `reset_scheduler_settings` |
| Tracked orgs API | `api/tracked_orgs.py` | `list_tracked_orgs`, `create_tracked_org`, `update_tracked_org`, `delete_tracked_org`, `discover_careers` |
| Listings API | `api/listings.py` | `list_listings`, `poll_now`, `score_listings`, `enrich_listings`, `analyze_listing`, `save/unsave/restore/dismiss`, `tailor_listing_resume`, `update_listing_resume`, `listing_resume_pdf/docx` |
| Materials API | `api/materials.py` | `list_materials`, `create_material`, `upload_materials`, `get/update/delete_material` |
| Profile API | `api/profile.py` | `get/upsert_profile`, `add/remove_missing_skill`, `add/remove_confirmed_skill`, `upload_resume`, `get/download/edit/format_resume`, `extract/refresh/add/update/delete_profile_link`, `get/save_llm_settings` |
| AI / LLM services | `services/ai/` | `client.py` (failover chain + provider config), `prompts.py`, `embeddings.py`, `analysis.py`, `tailor.py` |
| Career-platform adapters | `services/jobsources/` | `registry.detect_adapter`, adapters: `workday`, `greenhouse`, `lever`, `ashby`, `smartrecruiters`, `adp`, `rippling`, `clinchtalent`; `poller.py`, `scoring.py`, `location.py`, `role.py`, `salary.py`, `seniority.py`, `requirements.py`, `discover.py` |
| Resume & material tools | `services/` | `resume.py`, `resume_links.py`, `recovery.py`, `resume_docx.py`, `resume_format.py`, `resume_style.py`, `resume_pdf.py`, `resume_integrity.py`, `cover_letter_docx.py`, `material_refs.py`, `text.py` |
| Scheduler | `scheduler.py` | `start_scheduler`, `stop_scheduler`, `reschedule`, `get/save_scheduler_settings` (live Gmail sync + career-site polling) |
| Gmail services | `services/gmail/` | `tokens.py` (OAuth tokens/scopes + UI credentials + disconnect), `client.py` (`star_message`), `rules.py` (`assess_outreach_attention`), `linking.py`, `sync.py` (`recompute_stored_attention`, star sync) |
| Tests | `tests/` | `conftest.py` (fresh SQLite per test), `test_properties.py` (Hypothesis), `test_applications.py`, `test_gmail_*.py`, `test_listing_actions.py`, `test_settings.py`, `test_resume*.py`, `test_tailor.py`, `test_materials.py`, etc. |

## Frontend (`frontend/src/`)

| Concern | Path | Symbols |
| --- | --- | --- |
| API client | `api.ts` | `api.*` (applications, threads, gmail, credentials, scheduler, trackedOrgs, listings, materials, profile, resume, llm, blockedSenders) |
| Shared types | `types.ts` | `Application`, `JobListing`, `Thread`, `Message`, `GmailStatus`, `TrackedOrg`, `UserProfile`, `ApplicationMaterial`, `LLMSettings`, `GmailCredentialsSummary`, `SchedulerSettings`, etc. |
| Data hooks | `hooks/` | `useApplications.ts`, `useResumeFingerprint.ts` |
| Badges & card helpers | `components/` | `badges.tsx` (`AttentionBadges`, source/stage badges), `badge-constants.ts`, `jobcard.tsx`, `jobcard-utils.ts`, `Logo.tsx` |
| Gmail & Settings UI | `components/` | `GmailBar.tsx`, `GmailSettingsCard.tsx`, `SchedulerSettings.tsx`, `LlmProviders.tsx`, `BlockedSenders.tsx` |
| Profile & Resume UI | `components/` | `ProfileCard.tsx`, `profile-fields.tsx`, `location-targets.tsx`, `location-targets-model.ts`, `TrackedOrgs.tsx`, `ResumeCard.tsx`, `ResumeLinksCard.tsx`, `ResumeDocxPanel.tsx`, `ResumeFormatPanel.tsx` |
| Listing detail & match | `components/` | `ListingDetail.tsx`, `JobOverviewPanel.tsx`, `MatchReport.tsx`, `ResumeDiff.tsx`, `resume-diff.ts`, `CoverLetterPanel.tsx`, `CoverLetterReviewCard.tsx`, `CoverLetterHistoryBar.tsx`, `CoverLetterStyleRules.tsx`, `CoverLetterDisclaimers.tsx` |
| Views | `views/` | `DashboardView`, `PipelineView` (Tracked & Staffing), `InboxView`, `JobsView` (Discover), `MaterialsView`, `ProfileView`, `SettingsView` |
| App shell | `App.tsx` | tab nav + view switching |
| Tests | `src/**/*.test.{ts,tsx}` | `api.test.ts`, `skillMatch.test.ts`, `badges.test.tsx`, `jobcard.test.ts`, `location-targets.test.tsx`, `ProfileCard.test.tsx`, `ResumeLinksCard.test.tsx`, `ListingDetail.test.tsx`, `CoverLetterPanel.test.tsx`, `TrackedOrgs.test.tsx` |

## Deploy / ops

| Concern | Path |
| --- | --- |
| Multi-stage image | `Dockerfile` (node build → python:3.12-slim, serves SPA + API on :3020) |
| Compose (app only) | `docker-compose.yml` — external `media-network`, `./data:/data` |
| Compose (bundled Caddy) | `docker-compose.standalone.yml` |
| Caddy route | `caddy/Caddyfile` — `:3020 → jobsearch-manager:3020` |
| Deploy dispatch | `deploy.sh` — `CADDY_STYLE` is `STANDALONE` or `EXTERNAL` |
| Env template | `.env.example` |
| PII/secrets & audit guards | `.githooks/pre-commit`, `.githooks/test_repo_security.py`, `.github/workflows/security-check.yml`, `.github/workflows/ci.yml`, `.agents/rules/no-personal-info.md`, `.agents/rules/pre-commit-audit.md` |
| LLM prompt library | `prompts/*.md` |

## Data flow

```text
React SPA ──/api──▶ FastAPI routers ──▶ SQLModel ──▶ SQLite (./data/jobsearch.db)
                     │
                     └─ StaticFiles mount serves frontend/dist at /
```
