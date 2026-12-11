from contextlib import asynccontextmanager
from pathlib import Path
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from backend.database import engine, Base, add_missing_columns
from backend.routers import (
    meetings, recordings, transcripts, analysis, export, imports, live, assistant, ai, jobs, worktrack,
)
from backend.config import STORAGE_DIR, MEETINGS_STORAGE_DIR, CORS_ORIGINS, SMARTMOM_TOKEN, SMARTMOM_MODE, FULL_MODE
from backend.services import live_service, job_service
from backend import auth

# Create database tables
Base.metadata.create_all(bind=engine)
add_missing_columns()

@asynccontextmanager
async def lifespan(_app):
    # Finish recordings whose browser crashed or was closed mid-meeting.
    live_service.start_recovery_sweeper()
    # Jobs that were running when the server stopped won't finish; say so.
    job_service.mark_interrupted()
    meetings.start_trash_sweeper()
    _backfill_due_dates()
    _rematch_voices()
    print(f"ℹ️ SmartMOM edition: {SMARTMOM_MODE}")
    if not SMARTMOM_TOKEN:
        print("ℹ️ SMARTMOM_TOKEN is not set: anyone who can reach this server can use it.")
    yield


def _rematch_voices():
    """Re-check automatic speaker names with the current matching rules (names
    you gave are kept). Cheap: compares stored voiceprints, no audio."""
    if not FULL_MODE:
        return
    from backend.database import SessionLocal
    from backend.services import voice_service
    db = SessionLocal()
    try:
        voice_service.rematch_all(db)
    except Exception as e:
        print(f"⚠️ Could not re-check speaker names: {e}")
    finally:
        db.close()


def _backfill_due_dates():
    """Resolve due dates of action items saved before they were resolved."""
    from backend import models
    from backend.database import SessionLocal
    from backend.services.dates import meeting_ref_date, resolve_due
    db = SessionLocal()
    try:
        rows = db.query(models.ActionItem, models.Meeting)\
                 .join(models.Meeting, models.Meeting.id == models.ActionItem.meeting_id)\
                 .filter(models.ActionItem.due_on.is_(None), models.ActionItem.due_date != "").all()
        for item, meeting in rows:
            item.due_on = resolve_due(item.due_date, meeting_ref_date(meeting.meeting_date, meeting.created_at))
        db.commit()
    finally:
        db.close()


app = FastAPI(
    lifespan=lifespan,
    title="AI Meeting Intelligence (SmartMOM) API",
    description="Privacy-first meeting recording, whisper transcription, and local Ollama MOM generator.",
    version="1.0.0"
)

# The app is served through the Vite proxy on the same origin, so CORS only
# matters for other pages; allow just the configured ones (SMARTMOM_ORIGINS).
app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["X-Total-Count"],
)
# Added last so it runs first: nothing is served without the token when one is set.
app.add_middleware(auth.TokenAuthMiddleware)

# Mount static storage and archive_meetings directories
app.mount("/storage", StaticFiles(directory=str(STORAGE_DIR)), name="storage")
app.mount("/archive_meetings", StaticFiles(directory=str(MEETINGS_STORAGE_DIR)), name="archive_meetings")

# Include Routers
app.include_router(imports.router)
app.include_router(auth.router)
app.include_router(meetings.router)
app.include_router(meetings.trash_router)
app.include_router(meetings.people_router)
app.include_router(jobs.router)
app.include_router(recordings.router)
app.include_router(transcripts.router)
app.include_router(analysis.router)
app.include_router(export.router)
app.include_router(live.router)
app.include_router(assistant.router)
app.include_router(ai.router)
app.include_router(worktrack.router)
# Voices, Rio and Jira need packages and models that the transcript-only
# install leaves out, so their endpoints only exist in the full edition.
if FULL_MODE:
    from backend.routers import voices, rio, jira
    app.include_router(voices.router)
    app.include_router(rio.router)
    app.include_router(jira.router)


@app.get("/api/features")
def features():
    """What this install offers; the page hides everything else."""
    return {
        "mode": SMARTMOM_MODE,
        "ai": FULL_MODE,       # minutes, actions, chat, search, insights, clean-up, screens
        "voices": FULL_MODE,
        "rio": FULL_MODE,
    }

# The built page (npm run build -> dist/). When it is there the backend serves
# the whole app on one address, so ./start.sh needs no Vite server.
_DIST = Path(__file__).resolve().parent.parent / "dist"

if (_DIST / "index.html").is_file():
    app.mount("/assets", StaticFiles(directory=str(_DIST / "assets")), name="assets")

    @app.get("/", include_in_schema=False)
    def root():
        return FileResponse(_DIST / "index.html", headers={"Cache-Control": "no-cache"})
else:
    @app.get("/")
    def root():
        return {
            "status": "online",
            "app": "AI Meeting Intelligence (SmartMOM)",
            "version": "1.0.0",
            "docs": "/docs"
        }

if __name__ == "__main__":
    import uvicorn
    # Localhost only: the Vite dev server proxies the app to it.
    uvicorn.run("backend.main:app", host="127.0.0.1", port=3200, reload=True)
