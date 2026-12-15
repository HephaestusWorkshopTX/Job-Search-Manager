"""Runtime settings endpoints (scheduler intervals & toggles)."""

from fastapi import APIRouter
from pydantic import BaseModel, Field

from app.scheduler import get_scheduler_settings, save_scheduler_settings

router = APIRouter(prefix="/settings", tags=["settings"])


class SchedulerSettingsUpdate(BaseModel):
    gmail_sync_enabled: bool | None = None
    gmail_sync_interval_minutes: int | None = Field(default=None, ge=1, le=1440)
    job_sources_enabled: bool | None = None
    job_sources_interval_hours: float | None = Field(default=None, ge=0.25, le=168.0)


@router.get("/scheduler")
def read_scheduler_settings() -> dict:
    return get_scheduler_settings()


@router.put("/scheduler")
def update_scheduler_settings(payload: SchedulerSettingsUpdate) -> dict:
    return save_scheduler_settings(payload.model_dump(exclude_unset=True))


@router.delete("/scheduler")
def reset_scheduler_settings() -> dict:
    return save_scheduler_settings(None)
