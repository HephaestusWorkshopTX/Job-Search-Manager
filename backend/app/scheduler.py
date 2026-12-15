"""Background scheduler for periodic sync jobs.

- Gmail sync on an interval when enabled and connected.
- Job-source polling (watched orgs' career sites) on a longer interval.

Settings default to environment variables and can be overridden at runtime via
`DATA_DIR/scheduler.json` (managed through `/api/settings/scheduler`).
"""

import json
import logging
import os
from pathlib import Path

from apscheduler.schedulers.background import BackgroundScheduler
from sqlmodel import Session

from app.db import DATA_DIR, engine
from app.services.gmail import sync as gmail_sync
from app.services.gmail import tokens
from app.services.jobsources.poller import poll_all

log = logging.getLogger(__name__)

_scheduler: BackgroundScheduler | None = None


def _settings_path() -> Path:
    return Path(os.environ.get("DATA_DIR") or DATA_DIR) / "scheduler.json"


def _env_defaults() -> dict:
    return {
        "gmail_sync_enabled": os.environ.get("GMAIL_SYNC_ENABLED", "true").lower()
        not in {"0", "false", "no"},
        "gmail_sync_interval_minutes": max(
            1, int(os.environ.get("GMAIL_SYNC_INTERVAL_MINUTES", "15"))
        ),
        "job_sources_enabled": os.environ.get("JOB_SOURCES_ENABLED", "true").lower()
        not in {"0", "false", "no"},
        "job_sources_interval_hours": max(
            0.25, float(os.environ.get("JOB_SOURCES_INTERVAL_HOURS", "6"))
        ),
    }


def get_scheduler_settings() -> dict:
    defaults = _env_defaults()
    path = _settings_path()
    if path.exists():
        try:
            saved = json.loads(path.read_text())
            if isinstance(saved, dict):
                return {**defaults, **saved, "source": "custom"}
        except (json.JSONDecodeError, OSError):
            pass
    return {**defaults, "source": "env"}


def save_scheduler_settings(patch: dict | None) -> dict:
    path = _settings_path()
    if patch is None:
        path.unlink(missing_ok=True)
    else:
        current = get_scheduler_settings()
        merged = {
            "gmail_sync_enabled": bool(
                patch.get("gmail_sync_enabled", current["gmail_sync_enabled"])
            ),
            "gmail_sync_interval_minutes": max(
                1,
                min(
                    1440,
                    int(
                        patch.get(
                            "gmail_sync_interval_minutes",
                            current["gmail_sync_interval_minutes"],
                        )
                    ),
                ),
            ),
            "job_sources_enabled": bool(
                patch.get("job_sources_enabled", current["job_sources_enabled"])
            ),
            "job_sources_interval_hours": max(
                0.25,
                min(
                    168.0,
                    float(
                        patch.get(
                            "job_sources_interval_hours",
                            current["job_sources_interval_hours"],
                        )
                    ),
                ),
            ),
        }
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(merged, indent=2))
    reschedule()
    return get_scheduler_settings()


def _run_gmail_sync() -> None:
    if not tokens.is_connected():
        return
    try:
        with Session(engine) as session:
            stats = gmail_sync.run_sync(session)
        log.info("scheduled gmail sync: %s", stats.as_dict())
    except Exception:
        log.exception("scheduled gmail sync failed")


def _run_job_source_poll() -> None:
    try:
        with Session(engine) as session:
            stats = poll_all(session)
        log.info("scheduled job-source poll: %s", stats.as_dict())
    except Exception:
        log.exception("scheduled job-source poll failed")


def _apply_jobs(sched: BackgroundScheduler) -> tuple[bool, bool, dict]:
    cfg = get_scheduler_settings()
    gmail_on = cfg["gmail_sync_enabled"] and tokens.is_configured()
    jobs_on = cfg["job_sources_enabled"]

    if gmail_on:
        sched.add_job(
            _run_gmail_sync,
            "interval",
            minutes=cfg["gmail_sync_interval_minutes"],
            id="gmail-sync",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
        )
    elif sched.get_job("gmail-sync"):
        sched.remove_job("gmail-sync")

    if jobs_on:
        sched.add_job(
            _run_job_source_poll,
            "interval",
            hours=cfg["job_sources_interval_hours"],
            id="job-source-poll",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
        )
    elif sched.get_job("job-source-poll"):
        sched.remove_job("job-source-poll")

    return gmail_on, jobs_on, cfg


def start_scheduler() -> None:
    global _scheduler
    cfg = get_scheduler_settings()
    gmail_on = cfg["gmail_sync_enabled"] and tokens.is_configured()
    jobs_on = cfg["job_sources_enabled"]
    if not gmail_on and not jobs_on:
        log.info("scheduler disabled: gmail=%s job-sources=%s", gmail_on, jobs_on)
        return
    _scheduler = BackgroundScheduler(timezone="UTC")
    _apply_jobs(_scheduler)
    _scheduler.start()
    log.info(
        "scheduler started: gmail=%s (every %sm) job-sources=%s (every %sh)",
        gmail_on,
        cfg["gmail_sync_interval_minutes"],
        jobs_on,
        cfg["job_sources_interval_hours"],
    )


def reschedule() -> None:
    global _scheduler
    if _scheduler is None:
        start_scheduler()
        return
    gmail_on, jobs_on, cfg = _apply_jobs(_scheduler)
    log.info(
        "scheduler updated: gmail=%s (every %sm) job-sources=%s (every %sh)",
        gmail_on,
        cfg["gmail_sync_interval_minutes"],
        jobs_on,
        cfg["job_sources_interval_hours"],
    )


def stop_scheduler() -> None:
    global _scheduler
    if _scheduler is not None:
        _scheduler.shutdown(wait=False)
        _scheduler = None
