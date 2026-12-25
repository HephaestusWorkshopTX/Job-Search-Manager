import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from sqlmodel import Session
from starlette.datastructures import MutableHeaders

# Load repo-root .env before importing app modules so DATABASE_URL, DATA_DIR,
# WEB_DIR, and scheduler env vars are populated in local dev (Docker gets env
# vars from compose instead).
for _env_candidate in (Path.cwd() / ".env", Path(__file__).resolve().parents[2] / ".env"):
    if _env_candidate.is_file():
        load_dotenv(_env_candidate)
        break

from app.api import applications, blocked, gmail, listings, materials, profile, settings, threads, tracked_orgs  # noqa: E402
from app.db import engine, init_db  # noqa: E402
from app.scheduler import start_scheduler, stop_scheduler  # noqa: E402
from app.services.gmail.sync import recompute_stored_attention  # noqa: E402
from app.services.recovery import recover_interrupted_jobs  # noqa: E402

WEB_DIR = Path(os.environ.get("WEB_DIR", Path(__file__).resolve().parent.parent.parent / "frontend" / "dist"))
log = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    with Session(engine) as session:
        attention_updates = recompute_stored_attention(session)
    if attention_updates:
        log.info("backfilled priority attention on %s email threads", attention_updates)
    recover_interrupted_jobs()
    start_scheduler()
    yield
    stop_scheduler()


app = FastAPI(title="Job Search Manager", lifespan=lifespan)

_cors_origins = [o.strip() for o in os.environ.get("CORS_ORIGINS", "").split(",") if o.strip()]
if _cors_origins:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=_cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )


class _CacheControlMiddleware:
    """Vite fingerprints /assets/* — cache those forever; everything else
    (index.html especially) must revalidate or deploys serve stale bundles."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path = scope.get("path", "")

        async def send_with_cache(message):
            if message["type"] == "http.response.start":
                headers = MutableHeaders(raw=message.setdefault("headers", []))
                if path.startswith("/assets/"):
                    headers["Cache-Control"] = "public, max-age=31536000, immutable"
                else:
                    headers["Cache-Control"] = "no-cache"
            await send(message)

        await self.app(scope, receive, send_with_cache)


app.add_middleware(_CacheControlMiddleware)

app.include_router(applications.router, prefix="/api")
app.include_router(threads.router, prefix="/api")
app.include_router(gmail.router, prefix="/api")
app.include_router(tracked_orgs.router, prefix="/api")
app.include_router(listings.router, prefix="/api")
app.include_router(profile.router, prefix="/api")
app.include_router(materials.router, prefix="/api")
app.include_router(blocked.router, prefix="/api")
app.include_router(settings.router, prefix="/api")


@app.get("/api/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


if WEB_DIR.is_dir():
    app.mount("/", StaticFiles(directory=WEB_DIR, html=True), name="web")
